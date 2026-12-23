"""MODO COPILOTO: a IA sugere, o operador envia fora do sistema. Nada passa pelo Baileys para enviar."""

from __future__ import annotations

import copy
import json
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import func, select

from api.persistence.whatsapp_models import (
    AceiteComercial, PropostaComercial, WhatsappConversa, WhatsappJob, WhatsappMensagem, WhatsappNotificacaoOperador,
)
from etapa7_whatsapp import servico
from etapa7_whatsapp.politica import DEFAULT_CONFIG, politica_ativa, publicar_politica
from tests.etapa7.test_whatsapp import (  # noqa: F401  (fixtures e helpers compartilhados)
    DOM, FONE, SAB, SEG, LlmFalso, _bloqueios, _pergunta, autorizar, evento, ingerir, rodar_job, saidas, sf,
)




@pytest.fixture()
def copiloto(db, fab, sf):
    """Como o `cenario`, mas com modo_envio = manual (o padrão do sistema)."""
    empresa = fab.empresa("Alfa Contabil", tel1=FONE)
    db.commit()
    conta = servico.obter_conta(db)
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    cfg["vendas_ativas"] = True
    assert cfg["modo_envio"] == "manual"
    politica_ativa(db)
    publicar_politica(db, cfg, "teste")
    conta.automacao_habilitada = True
    db.commit()
    return empresa, conta


def _sug(db, estado="sugerida"):
    db.expire_all()
    return db.execute(select(WhatsappMensagem).where(WhatsappMensagem.estado_transporte == estado).order_by(WhatsappMensagem.id)).scalars().all()


def _primeiro_contato_confirmado(db, sf, empresa, texto=None):
    autorizar(db, empresa)
    assert rodar_job(sf, LlmFalso(_pergunta())) == "sugestao_perguntar"
    sug = _sug(db)[0]
    servico.confirmar_sugestao(db, sug.id, "operador", texto, agora=SEG)
    db.commit()
    return sug


def test_copiloto_e_o_padrao_e_o_primeiro_contato_vira_sugestao_sem_nada_na_outbox(db, copiloto, sf):
    assert DEFAULT_CONFIG["modo_envio"] == "manual"
    empresa, conta = copiloto
    autorizar(db, empresa)
    llm = LlmFalso(_pergunta("Olá! Aqui é a equipe WebExemplo. Vocês já têm site?"))
    assert rodar_job(sf, llm, DOM) == "sugestao_perguntar"  # domingo: o horário não bloqueia a geração no copiloto
    assert saidas(db) == []  # NADA foi enfileirado para o gateway
    sug = _sug(db)
    assert len(sug) == 1 and sug[0].autoria == "ia" and sug[0].origem == "sugestao" and sug[0].meta["sugestao"]["primeiro_contato"] is True
    assert db.execute(select(WhatsappJob.status)).scalar_one() == "concluido"


def test_confirmar_enviei_grava_no_historico_e_conta_a_pergunta_de_descoberta(db, copiloto, sf):
    empresa, conta = copiloto
    sug = _primeiro_contato_confirmado(db, sf, empresa)
    db.expire_all()
    m = db.get(WhatsappMensagem, sug.id)
    assert m.estado_transporte == "enviada_manual" and m.meta["manual"]["editada"] is False
    conv = db.execute(select(WhatsappConversa)).scalar_one()
    assert conv.estado_comercial["perguntas_descoberta"] == 1 and conv.estado_comercial["primeira_pergunta_msg_id"] == sug.id
    assert conv.ultima_enviada_em is not None
    with pytest.raises(servico.ServicoErro) as exc:  # confirmar duas vezes é recusado
        servico.confirmar_sugestao(db, sug.id, "operador")
    assert exc.value.codigo == "sugestao_indisponivel"


def test_enviei_outra_versao_guarda_o_que_foi_realmente_enviado_e_a_ia_ve_isso_no_contexto(db, copiloto, sf):
    empresa, conta = copiloto
    _primeiro_contato_confirmado(db, sf, empresa, texto="Oi! Sou da WebExemplo. Vocês já têm um site?")
    m = _sug(db, "enviada_manual")[0]
    assert m.texto == "Oi! Sou da WebExemplo. Vocês já têm um site?"
    assert m.meta["manual"]["editada"] is True and m.meta["manual"]["texto_sugerido"].startswith("Vocês já têm site?")
    evento(db, conta, "Não temos site", msg_id="C1")
    ingerir(sf)
    llm = LlmFalso({"acao": "responder", "texto": "Entendi, posso te explicar como funciona."})
    assert rodar_job(sf, llm, SEG + timedelta(minutes=5)) == "sugestao_responder"
    prompt = json.dumps(llm.ultimas, ensure_ascii=False)
    assert "Oi! Sou da WebExemplo. Vocês já têm um site?" in prompt  # o que foi de fato enviado
    assert "Vocês já têm site? Como estão atendendo" not in prompt  # e não a versão sugerida


def test_sugestao_nao_confirmada_nao_entra_no_historico_nem_conta_como_resposta(db, copiloto, sf):
    empresa, conta = copiloto
    _primeiro_contato_confirmado(db, sf, empresa)
    evento(db, conta, "Não temos site", msg_id="C1")
    ingerir(sf)
    rodar_job(sf, LlmFalso({"acao": "responder", "texto": "SUGESTAO-ANTIGA-NAO-ENVIADA"}), SEG + timedelta(minutes=5))
    evento(db, conta, "E como funciona?", msg_id="C2")  # o cliente escreve de novo antes de o operador enviar
    ingerir(sf)
    assert [m.texto for m in _sug(db, "obsoleta")] == ["SUGESTAO-ANTIGA-NAO-ENVIADA"] and _sug(db) == []
    llm = LlmFalso({"acao": "responder", "texto": "Funciona assim..."})
    assert rodar_job(sf, llm, SEG + timedelta(minutes=10)) == "sugestao_responder"
    prompt = json.dumps(llm.ultimas, ensure_ascii=False)
    assert "SUGESTAO-ANTIGA-NAO-ENVIADA" not in prompt
    assert "Não temos site" in prompt and "E como funciona?" in prompt  # as duas mensagens continuam sem resposta


def test_descartar_marca_descartada_e_a_tela_avisa_que_nao_ha_tarefa(db, copiloto, sf):
    empresa, conta = copiloto
    _, conversa, _ = autorizar(db, empresa)
    rodar_job(sf, LlmFalso(_pergunta()))
    sug = _sug(db)[0]
    servico.descartar_sugestao(db, sug.id, "operador")
    db.commit()
    assert _sug(db, "descartada")[0].id == sug.id
    assert set(_bloqueios(db, conversa)) == {"sem_tarefa_nada_enviado"}  # nada enviado e nada pendente: alerta; "Retomar IA" recria
    assert servico.mudar_controle(db, conversa.id, "automatizada", "operador").tarefa_recriada == "primeiro_contato"


def _ate_a_proposta(db, sf, empresa, conta):
    _primeiro_contato_confirmado(db, sf, empresa)
    evento(db, conta, "Não temos site. Quanto custa?", msg_id="C1")  # pediu valor: preço liberado
    ingerir(sf)
    proposta = {"acao": "propor", "pacote": "site", "extras": [], "texto": "O site institucional sai por R$ 3.000."}
    assert rodar_job(sf, LlmFalso(proposta), SEG + timedelta(minutes=5)) == "sugestao_propor"


def test_proposta_so_vira_enviada_quando_o_operador_confirma(db, copiloto, sf):
    empresa, conta = copiloto
    _ate_a_proposta(db, sf, empresa, conta)
    assert db.execute(select(PropostaComercial.status)).scalar_one() == "sugerida"  # ainda não foi enviada ao cliente
    servico.confirmar_sugestao(db, _sug(db)[0].id, "operador", agora=SEG)
    db.commit()
    db.expire_all()
    assert db.execute(select(PropostaComercial.status)).scalar_one() == "enviada"
    assert db.execute(select(WhatsappConversa.estagio)).scalar_one() == "proposta"


def test_proposta_descartada_fica_descartada(db, copiloto, sf):
    empresa, conta = copiloto
    _ate_a_proposta(db, sf, empresa, conta)
    servico.descartar_sugestao(db, _sug(db)[0].id, "operador")
    db.commit()
    db.expire_all()
    assert db.execute(select(PropostaComercial.status)).scalar_one() == "descartada"


def test_aceite_do_cliente_e_registrado_mas_nada_e_enviado_ao_operador_pelo_whatsapp(db, copiloto, sf):
    empresa, conta = copiloto
    _ate_a_proposta(db, sf, empresa, conta)
    servico.confirmar_sugestao(db, _sug(db)[0].id, "operador", agora=SEG)
    db.commit()
    evento(db, conta, "Pode fechar", msg_id="C2")
    ingerir(sf)
    llm = LlmFalso({"acao": "registrar_aceite", "texto": "Perfeito! Vou passar para a equipe."})
    assert rodar_job(sf, llm, SEG + timedelta(minutes=10)) == "sugestao_registrar_aceite"
    db.expire_all()
    assert db.execute(select(func.count()).select_from(AceiteComercial)).scalar_one() == 1  # ato do cliente: registrado na hora
    assert db.execute(select(func.count()).select_from(WhatsappNotificacaoOperador)).scalar_one() == 0  # nada via Baileys
    assert saidas(db) == []


def test_mensagem_do_aparelho_igual_a_sugestao_reconcilia_sozinha_sem_pausar_a_ia(db, copiloto, sf):
    empresa, conta = copiloto
    _, conversa, _ = autorizar(db, empresa)
    rodar_job(sf, LlmFalso(_pergunta("Olá! Vocês já têm site?")))
    sug = _sug(db)[0]
    evento(db, conta, "Olá!  Vocês já têm   site?", msg_id="OWN1", from_me=True, origem="dispositivo_proprio")  # mesmo texto, espaços diferentes
    ingerir(sf)
    db.expire_all()
    m = db.get(WhatsappMensagem, sug.id)
    assert m.estado_transporte == "enviada_manual" and m.provider_msg_id == "OWN1"
    assert db.execute(select(func.count()).select_from(WhatsappMensagem).where(WhatsappMensagem.direcao == "saida")).scalar_one() == 1
    assert db.get(WhatsappConversa, conversa.id).controle == "automatizada"


def test_mensagem_diferente_enviada_pelo_aparelho_nao_pausa_a_ia_e_invalida_a_sugestao(db, copiloto, sf):
    empresa, conta = copiloto
    _, conversa, _ = autorizar(db, empresa)
    rodar_job(sf, LlmFalso(_pergunta()))
    evento(db, conta, "Oi, tudo bem? Falo do escritório...", msg_id="OWN2", from_me=True, origem="dispositivo_proprio")
    ingerir(sf)
    db.expire_all()
    assert db.get(WhatsappConversa, conversa.id).controle == "automatizada"  # no copiloto TODA saída é do operador
    assert _sug(db) == [] and len(_sug(db, "obsoleta")) == 1
    assert any(m.autoria == "operador" and m.origem == "dispositivo_proprio" for m in db.execute(select(WhatsappMensagem)).scalars())


def test_envio_manual_pelo_gateway_e_bloqueado_e_registrar_envio_grava_no_historico(db, copiloto, sf):
    empresa, conta = copiloto
    _, conversa, _ = autorizar(db, empresa)
    with pytest.raises(servico.ServicoErro) as exc:
        servico.enviar_manual(db, conversa.id, "oi", "operador")
    assert exc.value.codigo == "modo_envio_manual" and saidas(db) == []
    rodar_job(sf, LlmFalso(_pergunta()))
    m = servico.registrar_envio_manual(db, conversa.id, "Mandei por conta própria", "operador")
    db.commit()
    db.expire_all()
    assert db.get(WhatsappMensagem, m.id).estado_transporte == "enviada_manual" and db.get(WhatsappMensagem, m.id).autoria == "operador"
    assert _sug(db) == []  # a sugestão pendente ficou desatualizada


def test_bloqueios_no_copiloto_mostram_a_sugestao_e_nao_falam_de_horario(db, copiloto, sf):
    empresa, conta = copiloto
    _, conversa, _ = autorizar(db, empresa)
    rodar_job(sf, LlmFalso(_pergunta()))
    assert set(_bloqueios(db, conversa, DOM)) == {"sugestao_aguardando_envio"}


def test_nenhum_caminho_do_copiloto_cria_outbox_nem_o_texto_de_encaminhamento(db, copiloto, sf):
    empresa, conta = copiloto
    _primeiro_contato_confirmado(db, sf, empresa)
    evento(db, conta, "Quero falar com uma pessoa", msg_id="C1")
    ingerir(sf)
    assert rodar_job(sf, LlmFalso(_pergunta()), SEG + timedelta(minutes=5)) == "escalado_pedido_humano"
    assert saidas(db) == []
    assert any("especialista" in (m.texto or "") for m in _sug(db))  # vira sugestão, não envio


# ------------------------------------------------------------------ qualificação enxuta (wa-v4)

def test_prompt_leva_identificacao_contexto_e_catalogo():
    from etapa7_whatsapp.llm import montar_mensagens

    sistema = montar_mensagens(DEFAULT_CONFIG, {"nicho": "Academias"}, {"turno_da_qualificacao": 1}, None, None, [], ["oi"], False)[0]["content"]
    for trecho in ("VARIE O FRASEADO", "CONTEXTO DO OPERADOR", "CATÁLOGO E POLÍTICA", DEFAULT_CONFIG["empresa_nome"], "R$ 3.000"):
        assert trecho in sistema, trecho


def test_turno_da_qualificacao_conta_rodadas_de_resposta_do_cliente(db, copiloto, sf):
    import json as _json

    empresa, conta = copiloto
    autorizar(db, empresa)
    llm0 = LlmFalso(_pergunta())
    rodar_job(sf, llm0)
    assert _json.loads(llm0.ultimas[1]["content"])["estado_comercial"]["turno_da_qualificacao"] == 0  # primeiro contato
    servico.confirmar_sugestao(db, _sug(db)[0].id, "operador", agora=SEG)
    db.commit()
    # o cliente manda DUAS mensagens seguidas: conta como UMA rodada
    evento(db, conta, "temos sim", msg_id="T1")
    evento(db, conta, "mas o pessoal chama no zap", msg_id="T2")
    ingerir(sf)
    llm1 = LlmFalso(_pergunta("E o que mais pesa hoje?"))
    assert rodar_job(sf, llm1, SEG + timedelta(minutes=5)) == "sugestao_perguntar"
    assert _json.loads(llm1.ultimas[1]["content"])["estado_comercial"]["turno_da_qualificacao"] == 1
    servico.confirmar_sugestao(db, _sug(db)[0].id, "operador", agora=SEG)
    db.commit()
    evento(db, conta, "perdemos gente por demora", msg_id="T3")
    ingerir(sf)
    llm2 = LlmFalso({"acao": "propor", "pacote": "sdr", "extras": [], "texto": "Isso o agente resolve: R$ 10.000 mais R$ 1.600 por mês."})
    assert rodar_job(sf, llm2, SEG + timedelta(minutes=10)) == "sugestao_propor"
    assert _json.loads(llm2.ultimas[1]["content"])["estado_comercial"]["turno_da_qualificacao"] == 2


def test_proposta_continua_barrada_sem_descoberta_mesmo_com_prompt_enxuto(db, copiloto, sf):
    empresa, conta = copiloto
    autorizar(db, empresa)
    # 1º contato: o modelo tenta propor direto (o prompt manda perguntar, mas o CÓDIGO também barra)
    llm = LlmFalso({"acao": "propor", "pacote": "sdr", "extras": [], "texto": "O agente sai por R$ 10.000 mais R$ 1.600 por mês."})
    assert rodar_job(sf, llm) == "escalado_falha_geracao"
    assert _sug(db) == [] or all("R$ 10.000" not in (m.texto or "") for m in _sug(db))
