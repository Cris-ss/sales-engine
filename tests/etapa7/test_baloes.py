"""Respostas em balões: cada balão vira uma mensagem (automático: uma linha na outbox; copiloto: uma sugestão)."""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select

from api.persistence.whatsapp_models import WhatsappMensagem
from etapa7_whatsapp import servico
from etapa7_whatsapp.baloes import MAX_BALOES, dividir_em_baloes
from etapa7_whatsapp.guards import avaliar_outbox
from tests.etapa7.test_copiloto import _sug, copiloto  # noqa: F401
from tests.etapa7.test_whatsapp import (  # noqa: F401
    JID, SEG, LlmFalso, _pergunta, autorizar, cenario, evento, ingerir, rodar_job, saidas, sf,
)

TRES = "Oi, boa tarde! Tudo certo?\n\nSou da equipe WebExemplo, a gente cria sites pra clínicas.\n\nVocês atendem quais especialidades aí?"


def test_divide_por_linha_em_branco_e_junta_o_excesso_no_ultimo():
    assert dividir_em_baloes("a\n\nb\n  \nc") == ["a", "b", "c"]
    assert dividir_em_baloes("uma linha\ncontinua no mesmo balão") == ["uma linha\ncontinua no mesmo balão"]
    muitos = dividir_em_baloes("\n\n".join("abcdefghi"))
    assert MAX_BALOES == 7 and len(muitos) == 7 and muitos[-1] == "g\n\nh\n\ni"
    assert dividir_em_baloes("") == [""]


# ------------------------------------------------------------------ modo automático

def test_automatico_grava_um_envio_por_balao_em_ordem_e_so_o_1o_e_primeiro_contato(db, cenario, sf):
    empresa, _ = cenario
    autorizar(db, empresa)
    assert rodar_job(sf, LlmFalso(_pergunta(TRES))) == "outbox_perguntar"
    outs = saidas(db)
    assert [o.texto for o in outs] == dividir_em_baloes(TRES)
    assert [o.parte for o in outs] == [1, 2, 3] and {o.grupo for o in outs} == {outs[0].id}
    assert [o.primeiro_contato for o in outs] == [True, False, False]
    msgs = db.execute(select(WhatsappMensagem).where(WhatsappMensagem.direcao == "saida").order_by(WhatsappMensagem.id)).scalars().all()
    assert [m.texto for m in msgs] == dividir_em_baloes(TRES)  # o histórico mostra os balões como mensagens separadas


def test_automatico_balao_nao_sai_antes_do_anterior_nem_depois_de_ele_falhar(db, cenario, sf):
    empresa, _ = cenario
    autorizar(db, empresa)
    rodar_job(sf, LlmFalso(_pergunta(TRES)))
    b1, b2, _b3 = saidas(db)
    assert avaliar_outbox(db, b2, SEG).acao == "adiar"  # o 1º ainda não saiu
    b1.status, b1.enviado_em = "aceita", SEG
    db.commit()
    assert avaliar_outbox(db, b2, SEG).acao == "enviar"
    b1.status = "falhou"
    db.commit()
    v = avaliar_outbox(db, b2, SEG)
    assert (v.acao, v.motivo) == ("cancelar", "balao_anterior_nao_saiu")


def test_limite_de_respostas_por_hora_conta_a_resposta_uma_vez(db, cenario, sf):
    empresa, conta = cenario
    autorizar(db, empresa)
    rodar_job(sf, LlmFalso(_pergunta(TRES)))
    for o in saidas(db):  # os 3 balões do primeiro contato saíram
        o.status, o.enviado_em = "aceita", SEG
    db.commit()
    evento(db, conta, "Oi, sim", msg_id="IN1")
    ingerir(sf)
    assert rodar_job(sf, LlmFalso({"acao": "responder", "texto": "Entendi, vou te explicar.\n\nA gente cria sites pra clínicas."}), SEG + timedelta(minutes=2)) == "outbox_responder"
    resposta = [o for o in saidas(db) if o.status == "aguardando_envio"]
    assert len(resposta) == 2
    # 3 balões já enviados = 1 resposta; com limite 2 por hora a nova resposta ainda passa
    from etapa7_whatsapp.politica import politica_ativa
    pol = politica_ativa(db)
    cfg = {**pol.config, "limites": {**pol.config["limites"], "respostas_por_conversa_hora": 2}}
    from etapa7_whatsapp.politica import publicar_politica
    publicar_politica(db, cfg, "teste")
    db.commit()
    resposta[0].versao_politica = politica_ativa(db).versao
    db.commit()
    assert avaliar_outbox(db, resposta[0], SEG + timedelta(minutes=3)).acao == "enviar"


# ------------------------------------------------------------------ modo copiloto

def test_copiloto_uma_sugestao_por_balao_com_efeitos_so_no_ultimo(db, copiloto, sf):
    empresa, _ = copiloto
    autorizar(db, empresa)
    assert rodar_job(sf, LlmFalso(_pergunta(TRES))) == "sugestao_perguntar"
    sugs = _sug(db)
    assert [s.texto for s in sugs] == dividir_em_baloes(TRES)
    assert [s.meta["balao"]["parte"] for s in sugs] == [1, 2, 3] and {s.meta["balao"]["total"] for s in sugs} == {3}
    assert [s.meta["sugestao"]["pergunta"] for s in sugs] == [False, False, True]
    assert [s.meta["sugestao"]["primeiro_contato"] for s in sugs] == [True, False, False]
    assert saidas(db) == []  # copiloto: nada na outbox


def test_copiloto_cada_balao_enviado_pelo_celular_reconcilia_sozinho(db, copiloto, sf):
    empresa, conta = copiloto
    autorizar(db, empresa)
    rodar_job(sf, LlmFalso(_pergunta(TRES)))
    for k, balao in enumerate(dividir_em_baloes(TRES)):
        evento(db, conta, balao, msg_id=f"ECO{k}", from_me=True)
        ingerir(sf)
    assert _sug(db) == []  # todos confirmados, nenhum ficou desatualizado
    enviados = _sug(db, "enviada_manual")
    assert [m.texto for m in enviados] == dividir_em_baloes(TRES)
    conversa = db.get(servico.WhatsappConversa, enviados[0].conversa_id)
    assert conversa.estado_comercial["primeira_pergunta_msg_id"] == enviados[-1].id  # a pergunta é o último balão


def test_api_informa_o_balao_de_cada_sugestao(client, db, copiloto, sf):
    empresa, _ = copiloto
    _, conversa, _ = autorizar(db, empresa)
    rodar_job(sf, LlmFalso(_pergunta(TRES)))
    sugs = client.get(f"/api/v1/whatsapp/conversas/{conversa.id}").json()["sugestoes"]
    assert [(s["parte"], s["total"]) for s in sugs] == [(1, 3), (2, 3), (3, 3)]
    assert client.get("/api/v1/whatsapp/status").json()["sugestoes_pendentes"] == 1  # uma conversa aguardando, não 3
