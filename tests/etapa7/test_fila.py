"""Fila de abordagem: agenda primeiros contatos em lote no ritmo da política (janela, limite/dia, intervalo aleatório)."""

from __future__ import annotations

import copy
from datetime import timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select

from api.persistence.whatsapp_models import WhatsappJob
from db.models import LeadScore
from etapa7_whatsapp import fila, servico
from etapa7_whatsapp.politica import politica_ativa, publicar_politica
from tests.etapa7.test_copiloto import copiloto  # noqa: F401
from tests.etapa7.test_whatsapp import SAB, SEG, LlmFalso, _pergunta, rodar_job, sf  # noqa: F401

SP = ZoneInfo("America/Sao_Paulo")
MEIO = lambda: 0.5  # noqa: E731  (acréscimo aleatório fixo nos testes: meio intervalo)


def _lead(fab, db, n, score=None, fonte="csv", tel=None):
    e = fab.empresa(f"Clinica {n}", tel1=tel or f"4199123{n:04d}", validacao=False)
    e.fonte = fonte
    if score is not None:
        db.add(LeadScore(empresa_id=e.id, score=score, modelo_usado="csv", prompt_versao="csv-v1"))
    db.commit()
    return e


def _limite_por_dia(db, n):
    cfg = copy.deepcopy(politica_ativa(db).config)
    cfg["limites"]["novos_contatos_dia"] = n
    publicar_politica(db, cfg, "teste")
    db.commit()


def test_agenda_em_ordem_com_intervalo_minimo_mais_acrescimo_aleatorio(db, copiloto, fab):
    leads = [_lead(fab, db, n) for n in range(3)]
    r = fila.agendar(db, [e.id for e in leads], "operador", SEG, aleatorio=MEIO)
    db.commit()
    quando = [x["quando"] for x in r]
    assert quando[0] == SEG  # dentro da janela: o primeiro pode rodar já
    assert [b - a for a, b in zip(quando, quando[1:])] == [timedelta(seconds=270)] * 2  # 180 s + metade de 180 s
    jobs = db.execute(select(WhatsappJob).where(WhatsappJob.tipo == "primeiro_contato").order_by(WhatsappJob.proxima_execucao_em)).scalars().all()
    assert [j.proxima_execucao_em for j in jobs] == quando


def test_respeita_limite_por_dia_e_passa_para_o_proximo_dia_util(db, copiloto, fab):
    _limite_por_dia(db, 2)
    leads = [_lead(fab, db, n) for n in range(3)]
    r = fila.agendar(db, [e.id for e in leads], "operador", SEG, aleatorio=MEIO)
    terceiro = r[2]["quando"].astimezone(SP)
    assert terceiro.date() == SEG.astimezone(SP).date() + timedelta(days=1)
    assert (terceiro.hour, terceiro.minute) == (9, 0)


def test_fora_do_horario_agenda_para_a_abertura_da_janela(db, copiloto, fab):
    e = _lead(fab, db, 1)
    r = fila.agendar(db, [e.id], "operador", SAB, aleatorio=MEIO)
    local = r[0]["quando"].astimezone(SP)
    assert local.weekday() == 0 and (local.hour, local.minute) == (9, 0)  # sábado -> segunda 09:00


def test_um_lead_com_problema_nao_impede_os_outros(db, copiloto, fab):
    bom = _lead(fab, db, 1)
    fixo = _lead(fab, db, 2, tel="4133334444")  # telefone fixo: não serve para WhatsApp
    r = fila.agendar(db, [fixo.id, bom.id], "operador", SEG, aleatorio=MEIO)
    assert r[0] == {"empresa_id": fixo.id, "erro": "sem_celular_apto"}
    assert "quando" in r[1]
    r2 = fila.agendar(db, [bom.id], "operador", SEG, aleatorio=MEIO)  # de novo: já autorizado
    assert r2[0]["erro"] == "ja_autorizado"


def test_nada_roda_antes_da_hora_marcada(db, copiloto, fab, sf):
    leads = [_lead(fab, db, n) for n in range(2)]
    fila.agendar(db, [e.id for e in leads], "operador", SEG, aleatorio=MEIO)
    db.commit()
    assert rodar_job(sf, LlmFalso(_pergunta()), SEG) == "sugestao_perguntar"  # o 1º, já
    assert rodar_job(sf, LlmFalso(_pergunta()), SEG) is None                 # o 2º só daqui a 270 s
    assert rodar_job(sf, LlmFalso(_pergunta()), SEG + timedelta(seconds=270)) == "sugestao_perguntar"


def test_candidatos_csv_por_score_sem_autorizados_nem_suprimidos(db, copiloto, fab):
    baixo, alto, ja = _lead(fab, db, 1, score=40), _lead(fab, db, 2, score=90), _lead(fab, db, 3, score=99)
    receita = _lead(fab, db, 4, score=100, fonte=None)
    suprimido = _lead(fab, db, 5, score=95)
    servico.autorizar_lead(db, ja.id, ja.telefone1, "operador", SEG)
    conta = servico.obter_conta(db)
    contato = servico._contato_por_telefone(db, servico.normalizar_telefone_e164(suprimido.telefone1))
    servico.suprimir(db, conta.id, contato.id, "descadastro", "teste")
    db.commit()
    assert [c["empresa_id"] for c in fila.candidatos(db)] == [alto.id, baixo.id]
    assert receita.id in [c["empresa_id"] for c in fila.candidatos(db, fonte=None)]


def test_api_exige_confirmacao_e_mostra_os_agendados(client, db, copiloto, fab):
    leads = [_lead(fab, db, n, score=80 - n) for n in range(2)]
    ids = [e.id for e in leads]
    assert client.post("/api/v1/whatsapp/fila", json={"empresa_ids": ids}).status_code == 422
    r = client.post("/api/v1/whatsapp/fila", json={"empresa_ids": ids, "confirmar": True})
    assert r.status_code == 201 and all("quando" in x for x in r.json()["resultados"])
    j = client.get("/api/v1/whatsapp/fila").json()
    assert [a["empresa_id"] for a in j["agendados"]] == ids
    assert j["candidatos"] == [] and j["ritmo"]["novos_contatos_dia"] == 10


def test_intervalo_sorteado_entre_minimo_e_maximo_da_politica(db, copiloto, fab):
    cfg = copy.deepcopy(politica_ativa(db).config)
    cfg["limites"]["intervalo_primeiros_contatos_seg"] = 240
    cfg["limites"]["intervalo_primeiros_contatos_max_seg"] = 420
    publicar_politica(db, cfg, "teste")
    db.commit()
    leads = [_lead(fab, db, n) for n in range(4)]
    sorteios = iter([0.0, 1.0, 0.5, 0.0])  # um sorteio depois de cada lead agendado
    r = fila.agendar(db, [e.id for e in leads], "operador", SEG, aleatorio=lambda: next(sorteios))
    q = [x["quando"] for x in r]
    assert [b - a for a, b in zip(q, q[1:])] == [timedelta(seconds=240), timedelta(seconds=420), timedelta(seconds=330)]


def test_politica_recusa_maximo_menor_que_o_minimo(db, copiloto):
    import pytest as _pytest

    cfg = copy.deepcopy(politica_ativa(db).config)
    cfg["limites"]["intervalo_primeiros_contatos_max_seg"] = 60
    with _pytest.raises(ValueError, match="intervalo_primeiros_contatos_max_seg"):
        publicar_politica(db, cfg, "teste")


# ------------------------------------------------------------------ não recontatar: o que vale é o NÚMERO, não a empresa

def _mensagem(db, conversa, direcao, estado="entregue"):
    from api.persistence.whatsapp_models import WhatsappMensagem
    db.add(WhatsappMensagem(conta_id=conversa.conta_id, conversa_id=conversa.id, contato_id=conversa.contato_id, direcao=direcao,
                            autoria="cliente" if direcao == "entrada" else "ia", texto="oi", estado_transporte=estado, origem="tempo_real"))
    db.commit()


def _ja_abordado(db, empresa, tel, estado="entregue"):
    aut, conversa, _ = servico.autorizar_lead(db, empresa.id, tel, "operador", SEG)
    _mensagem(db, conversa, "saida", estado)
    servico.revogar_autorizacao(db, aut.id, "operador")  # conversa encerrada: não há mais autorização ativa
    db.commit()
    return conversa


def test_mesmo_numero_em_outra_empresa_nao_e_abordado_de_novo(db, copiloto, fab):
    antiga = _lead(fab, db, 1, score=50, fonte="receita", tel="41991230001")
    _ja_abordado(db, antiga, "41991230001")
    nova = _lead(fab, db, 2, score=90, tel="41991230001")  # mesmo celular, outra ficha (ex.: novo CSV de leads)
    candidatos, ocultos = fila.selecionar(db)
    assert nova.id not in [c["empresa_id"] for c in candidatos]
    assert [(o["empresa_id"], o["motivo"]) for o in ocultos] == [(nova.id, "ja_contatado")]
    r = fila.agendar(db, [nova.id], "operador", SEG)
    assert r == [{"empresa_id": nova.id, "erro": "numero_ja_contatado", "motivo": "ja_contatado"}]


def test_quem_ja_conversou_com_voce_nao_entra_na_fila(db, copiloto, fab):
    from etapa7_whatsapp.servico import _contato_por_telefone, obter_conta
    from api.persistence.whatsapp_models import WhatsappConversa
    conta = obter_conta(db)
    contato = _contato_por_telefone(db, "+5541991230003")
    conversa = WhatsappConversa(conta_id=conta.id, contato_id=contato.id, controle="fora_escopo")
    db.add(conversa)
    db.commit()
    _mensagem(db, conversa, "entrada")  # conversa pessoal no seu WhatsApp
    lead = _lead(fab, db, 3, score=80, tel="41991230003")
    _, ocultos = fila.selecionar(db)
    assert [(o["empresa_id"], o["motivo"]) for o in ocultos] == [(lead.id, "ja_conversou")]


def test_numero_repetido_na_lista_so_aparece_uma_vez_e_o_lote_nao_agenda_duas_vezes(db, copiloto, fab):
    melhor = _lead(fab, db, 4, score=90, tel="41991230004")
    copia = _lead(fab, db, 5, score=70, tel="41991230004")
    candidatos, ocultos = fila.selecionar(db)
    assert [c["empresa_id"] for c in candidatos] == [melhor.id]
    assert ocultos[0]["empresa_id"] == copia.id and ocultos[0]["motivo"] == "numero_repetido" and ocultos[0]["mesmo_numero_de"] == "Clinica 4"
    r = fila.agendar(db, [melhor.id, copia.id], "operador", SEG, aleatorio=MEIO)
    assert "quando" in r[0] and r[1] == {"empresa_id": copia.id, "erro": "numero_repetido"}


def test_mensagem_que_nunca_saiu_nao_conta_como_contato(db, copiloto, fab):
    antiga = _lead(fab, db, 6, score=50, fonte="receita", tel="41991230006")
    _ja_abordado(db, antiga, "41991230006", estado="cancelado")  # foi gerada mas cancelada antes do envio
    nova = _lead(fab, db, 7, score=90, tel="41991230006")
    candidatos, ocultos = fila.selecionar(db)
    assert nova.id in [c["empresa_id"] for c in candidatos] and ocultos == []


def test_api_da_fila_traz_os_ocultos_com_o_motivo(client, db, copiloto, fab):
    antiga = _lead(fab, db, 8, score=50, fonte="receita", tel="41991230008")
    _ja_abordado(db, antiga, "41991230008")
    nova = _lead(fab, db, 9, score=90, tel="41991230008")
    corpo = client.get("/api/v1/whatsapp/fila").json()
    assert [o["empresa_id"] for o in corpo["ocultos"]] == [nova.id] and corpo["ocultos"][0]["motivo"] == "ja_contatado"


def test_lote_acima_do_limite_tem_mensagem_clara_e_o_limite_vai_na_api(client, db, copiloto, fab):
    assert client.get("/api/v1/whatsapp/fila").json()["max_por_vez"] == fila.MAX_POR_VEZ == 300
    r = client.post("/api/v1/whatsapp/fila", json={"empresa_ids": list(range(1, fila.MAX_POR_VEZ + 2)), "confirmar": True})
    assert r.status_code >= 400 and r.json()["erro"]["codigo"] == "lote_grande_demais"
    assert "No máximo 300 leads por vez" in r.json()["erro"]["mensagem"]


def test_lote_de_101_leads_agenda_normalmente(db, copiloto, fab):
    leads = [_lead(fab, db, 100 + n, score=50) for n in range(101)]
    r = fila.agendar(db, [e.id for e in leads], "operador", SEG, aleatorio=MEIO)
    assert len(r) == 101 and all("quando" in x for x in r)
