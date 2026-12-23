"""A PRIMEIRA proposta traz só o pacote base; extras só depois (cliente pergunta ou necessidade específica)."""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import select

from api.persistence.whatsapp_models import PropostaComercial, WhatsappConversa
from etapa7_whatsapp import servico
from etapa7_whatsapp.decisao import Decisao, DecisaoInvalida, validar_decisao
from etapa7_whatsapp.llm import montar_mensagens
from etapa7_whatsapp.politica import DEFAULT_CONFIG
from tests.etapa7.test_copiloto import _sug, copiloto  # noqa: F401
from tests.etapa7.test_whatsapp import SEG, LlmFalso, autorizar, evento, ingerir, rodar_job, sf  # noqa: F401

BASE_SDR = "O Agente SDR + CRM fica em R$ 10.000 de setup (pagamento único) e R$ 1.600 por mês."


def _propor(texto, extras=(), pacote="sdr", desconto=0):
    return Decisao(acao="propor", pacote=pacote, extras=list(extras), desconto_pct=desconto, texto=texto)


def test_primeira_proposta_so_com_pacote_base_passa():
    d, orc = validar_decisao(_propor(BASE_SDR), DEFAULT_CONFIG, descoberta_ok=True, proposta_vigente=False, primeira_proposta=True)
    assert orc.setup_centavos == 1_000_000 and orc.mensalidade_centavos == 160_000
    # o site institucional (preço único, sem mensalidade) também
    d2, orc2 = validar_decisao(_propor("O site institucional sai por R$ 3.000.", pacote="site"), DEFAULT_CONFIG, True, False, primeira_proposta=True)
    assert orc2.setup_centavos == 300_000


@pytest.mark.parametrize("decisao", [
    _propor(BASE_SDR, extras=["canal adicional"]),                                         # extra escolhido
    _propor(BASE_SDR + " Cada item extra sai R$ 1.000."),                                    # preço de extra no texto
    _propor(BASE_SDR + " Se quiser, já incluo um fluxo de agendamento automático."),       # sugere extra sem preço
    _propor("O site sai por R$ 3.000. Podemos incluir formulário de contato por R$ 500.", pacote="site"),
    _propor("O site sai por R$ 3.000, e há extras opcionais.", pacote="site"),
])
def test_primeira_proposta_rejeita_extra_escolhido_preco_de_extra_ou_sugestao_de_extra(decisao):
    with pytest.raises(DecisaoInvalida) as exc:
        validar_decisao(decisao, DEFAULT_CONFIG, descoberta_ok=True, proposta_vigente=False, primeira_proposta=True)
    assert str(exc.value).startswith("primeira_proposta_so_pacote_base")


def test_depois_da_primeira_proposta_extras_sao_permitidos_e_o_desconto_sobre_a_base_continua_valendo():
    d, orc = validar_decisao(_propor("Com o canal do Instagram fica R$ 11.000 de setup, mais R$ 1.600 por mês.", extras=["canal Instagram"]),
                             DEFAULT_CONFIG, descoberta_ok=True, proposta_vigente=True, primeira_proposta=False)
    assert orc.setup_centavos == 1_100_000 and [i["nome"] for i in orc.itens] == ["canal Instagram"]
    # a primeira proposta com desconto aplicado também só cita valores da base
    d3, orc3 = validar_decisao(_propor("Fica R$ 9.500 de setup e R$ 1.600 por mês.", desconto=5), DEFAULT_CONFIG, True, False, primeira_proposta=True)
    assert orc3.setup_centavos == 950_000


def _ate_a_descoberta(db, sf, empresa, conta):
    autorizar(db, empresa)
    assert rodar_job(sf, LlmFalso({"acao": "perguntar", "texto": "Vocês já têm site ou o contato é mais pelo WhatsApp?"})) == "sugestao_perguntar"
    servico.confirmar_sugestao(db, _sug(db)[0].id, "operador", agora=SEG)
    db.commit()
    evento(db, conta, "É tudo pelo WhatsApp e a gente perde gente por demora. Qual o valor?", msg_id="C1")  # pediu valor
    ingerir(sf)


def test_no_worker_a_primeira_proposta_com_extra_e_rejeitada_e_a_segunda_tentativa_so_com_a_base_vale(db, copiloto, sf):
    empresa, conta = copiloto
    _ate_a_descoberta(db, sf, empresa, conta)
    com_extra = {"acao": "propor", "pacote": "sdr", "extras": ["fluxo de agendamento"], "texto": BASE_SDR + " Se quiser, incluo agendamento por R$ 1.000."}
    so_base = {"acao": "propor", "pacote": "sdr", "extras": [], "texto": BASE_SDR}
    llm = LlmFalso(com_extra, so_base)
    assert rodar_job(sf, llm, SEG + timedelta(minutes=5)) == "sugestao_propor"
    assert llm.chamadas == 2  # a 1ª foi rejeitada pelo validador
    p = db.execute(select(PropostaComercial)).scalar_one()
    assert p.itens == [] and p.setup_centavos == 1_000_000 and p.mensalidade_centavos == 160_000
    assert "extra" not in _sug(db)[0].texto.lower()


def test_no_worker_se_o_modelo_insiste_em_extra_na_primeira_proposta_escala_em_vez_de_enviar(db, copiloto, sf):
    empresa, conta = copiloto
    _ate_a_descoberta(db, sf, empresa, conta)
    teimoso = LlmFalso({"acao": "propor", "pacote": "sdr", "extras": ["canal Instagram"], "texto": BASE_SDR})
    assert rodar_job(sf, teimoso, SEG + timedelta(minutes=5)) == "escalado_falha_geracao"
    assert db.execute(select(PropostaComercial)).first() is None


def test_no_worker_depois_da_primeira_proposta_enviada_um_extra_pedido_pelo_cliente_e_aceito(db, copiloto, sf):
    empresa, conta = copiloto
    _ate_a_descoberta(db, sf, empresa, conta)
    assert rodar_job(sf, LlmFalso({"acao": "propor", "pacote": "sdr", "extras": [], "texto": BASE_SDR}), SEG + timedelta(minutes=5)) == "sugestao_propor"
    servico.confirmar_sugestao(db, _sug(db)[0].id, "operador", agora=SEG)  # o operador confirma que ENVIOU a 1ª proposta
    db.commit()
    evento(db, conta, "E dá para atender também pelo Instagram?", msg_id="C2")  # situação (a)/(b): o cliente pede
    ingerir(sf)
    com_extra = {"acao": "propor", "pacote": "sdr", "extras": ["canal adicional: Instagram"],
                 "texto": "Dá sim: com o canal do Instagram fica R$ 11.000 de setup e R$ 1.600 por mês."}
    assert rodar_job(sf, LlmFalso(com_extra), SEG + timedelta(minutes=10)) == "sugestao_propor"
    propostas = db.execute(select(PropostaComercial).order_by(PropostaComercial.id)).scalars().all()
    assert [p.setup_centavos for p in propostas] == [1_000_000, 1_100_000]


def test_proposta_sugerida_e_descartada_nao_conta_como_primeira_enviada(db, copiloto, sf):
    """Se a 1ª sugestão foi descartada, o cliente nunca viu proposta: a próxima ainda é a 'primeira' (só base)."""
    empresa, conta = copiloto
    _ate_a_descoberta(db, sf, empresa, conta)
    rodar_job(sf, LlmFalso({"acao": "propor", "pacote": "sdr", "extras": [], "texto": BASE_SDR}), SEG + timedelta(minutes=5))
    servico.descartar_sugestao(db, _sug(db)[0].id, "operador")
    db.commit()
    conv_id = db.execute(select(WhatsappConversa.id)).scalar_one()
    servico.mudar_controle(db, conv_id, "automatizada", "operador")  # recria a tarefa de resposta
    db.commit()
    com_extra = LlmFalso({"acao": "propor", "pacote": "sdr", "extras": ["canal Instagram"], "texto": BASE_SDR})
    assert rodar_job(sf, com_extra, SEG + timedelta(minutes=10)) == "escalado_falha_geracao"  # extra ainda proibido
