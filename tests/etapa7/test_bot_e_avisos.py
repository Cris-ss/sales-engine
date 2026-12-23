"""#bot (devolve a conversa à IA) e aviso com resumo ao operador em toda escalada."""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select

from api.persistence.whatsapp_models import (
    WhatsappAuditoria, WhatsappConversa, WhatsappJob, WhatsappMensagem, WhatsappNotificacaoOperador,
)
from etapa7_whatsapp import servico
from tests.etapa7.test_copiloto import copiloto  # noqa: F401
from tests.etapa7.test_whatsapp import (  # noqa: F401
    SEG, LlmFalso, _pergunta, autorizar, cenario, evento, ingerir, rodar_job, saidas, sf,
)


def _assumida_pelo_operador(db, sf, empresa, conta):
    _, conversa, _ = autorizar(db, empresa)
    rodar_job(sf, LlmFalso(_pergunta()))  # primeiro contato
    evento(db, conta, "deixa comigo", msg_id="OWN1", from_me=True, origem="dispositivo_proprio")
    ingerir(sf)
    db.expire_all()
    assert db.get(WhatsappConversa, conversa.id).controle == "humano"
    return conversa


def test_bot_devolve_a_conversa_a_ia_sem_entrar_no_historico(db, cenario, sf):
    empresa, conta = cenario
    conversa = _assumida_pelo_operador(db, sf, empresa, conta)
    evento(db, conta, "  #BOT ", msg_id="CMD1", from_me=True, origem="dispositivo_proprio")
    ingerir(sf)
    db.expire_all()
    c = db.get(WhatsappConversa, conversa.id)
    assert (c.controle, c.motivo_escalada) == ("automatizada", None)
    assert db.execute(select(WhatsappMensagem).where(WhatsappMensagem.texto.ilike("%#bot%"))).first() is None


def test_bot_responde_o_cliente_que_ficou_sem_resposta(db, cenario, sf):
    empresa, conta = cenario
    conversa = _assumida_pelo_operador(db, sf, empresa, conta)
    for o in saidas(db):
        o.status, o.enviado_em = "aceita", SEG
    db.commit()
    evento(db, conta, "e quanto fica?", msg_id="IN1")  # cliente escreve enquanto você estava no controle
    ingerir(sf)
    evento(db, conta, "#bot", msg_id="CMD2", from_me=True, origem="dispositivo_proprio")
    ingerir(sf)
    db.expire_all()
    jobs = db.execute(select(WhatsappJob).where(WhatsappJob.conversa_id == conversa.id, WhatsappJob.status == "pendente")).scalars().all()
    assert [j.tipo for j in jobs] == ["processar_entrada"]


def test_bot_sem_autorizacao_ativa_nao_reativa_e_fica_auditado(db, cenario, sf):
    empresa, conta = cenario
    conversa = _assumida_pelo_operador(db, sf, empresa, conta)
    aut = servico.autorizacao_ativa(db, conta.id, conversa.contato_id, SEG)
    servico.revogar_autorizacao(db, aut.id, "operador")
    db.commit()
    evento(db, conta, "#bot", msg_id="CMD3", from_me=True, origem="dispositivo_proprio")
    ingerir(sf)
    db.expire_all()
    assert db.get(WhatsappConversa, conversa.id).controle != "automatizada"
    acoes = db.execute(select(WhatsappAuditoria.acao)).scalars().all()
    assert "comando_bot_recusado" in acoes


def test_bot_no_copiloto_nao_muda_nada(db, copiloto, sf):
    empresa, conta = copiloto
    _, conversa, _ = autorizar(db, empresa)
    db.get(WhatsappConversa, conversa.id).controle = "humano"
    db.commit()
    evento(db, conta, "#bot", msg_id="CMD4", from_me=True, origem="dispositivo_proprio")
    ingerir(sf)
    db.expire_all()
    assert db.get(WhatsappConversa, conversa.id).controle == "humano"


def test_escalada_avisa_o_operador_com_motivo_e_ultimas_mensagens(db, cenario, sf):
    empresa, conta = cenario
    _, conversa, _ = autorizar(db, empresa)
    rodar_job(sf, LlmFalso(_pergunta("Vocês já têm site?")))
    for o in saidas(db):  # o gateway marca a outbox E a mensagem como enviadas
        o.status, o.enviado_em = "aceita", SEG
        db.get(WhatsappMensagem, o.mensagem_id).estado_transporte = "aceita"
    db.commit()
    evento(db, conta, "Quero falar com uma pessoa, por favor", msg_id="H1")
    ingerir(sf)
    assert rodar_job(sf, LlmFalso(), SEG + timedelta(minutes=2)) == "escalado_pedido_humano"
    avisos = db.execute(select(WhatsappNotificacaoOperador)).scalars().all()
    assert len(avisos) == 1 and avisos[0].tipo == "escalada" and avisos[0].conversa_id == conversa.id
    texto = avisos[0].texto
    assert "Precisa de você: Alfa Contabil" in texto
    assert "o cliente pediu para falar com uma pessoa" in texto
    assert "- Nós: Vocês já têm site?" in texto and "- Cliente: Quero falar com uma pessoa, por favor" in texto
    assert "#bot" in texto


def test_escalada_no_copiloto_nao_gera_aviso_pelo_whatsapp(db, copiloto, sf):
    empresa, conta = copiloto
    autorizar(db, empresa)
    rodar_job(sf, LlmFalso({"acao": "escalar", "motivo_escalada": "escalada_pelo_modelo", "texto": "Vou chamar alguém da equipe."}))
    assert db.execute(select(WhatsappNotificacaoOperador)).first() is None


def test_motivos_legiveis():
    assert servico.motivo_legivel("desconto_acima_do_limite:30") == "o cliente pediu desconto acima do limite da política"
    assert servico.motivo_legivel("falha_repetida_de_geracao:x") == "a IA não conseguiu gerar uma resposta válida"
    assert servico.motivo_legivel("algo_novo") == "algo novo"
