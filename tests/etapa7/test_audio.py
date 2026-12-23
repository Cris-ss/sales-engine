"""Áudio recebido: com transcrição (feita pelo gateway) a IA lê como texto; sem transcrição, vai para o operador."""

from __future__ import annotations

import json
from datetime import timedelta

from etapa7_whatsapp import servico
from tests.etapa7.test_whatsapp import (  # noqa: F401
    SEG, LlmFalso, _pergunta, autorizar, cenario, evento, ingerir, rodar_job, saidas, sf,
)


def _apos_primeiro_contato(db, sf, empresa):
    autorizar(db, empresa)
    rodar_job(sf, LlmFalso(_pergunta()))
    for o in saidas(db):
        o.status, o.enviado_em = "aceita", SEG
    db.commit()


def test_audio_transcrito_e_lido_pela_ia_marcado_como_audio(db, cenario, sf):
    empresa, conta = cenario
    _apos_primeiro_contato(db, sf, empresa)
    evento(db, conta, "Sim, a gente faz ortodontia e implante", msg_id="AUD1", tipo_msg="audio")
    ingerir(sf)
    llm = LlmFalso({"acao": "responder", "texto": "Perfeito, obrigado por contar."})
    assert rodar_job(sf, llm, SEG + timedelta(minutes=2)) == "outbox_responder"
    contexto = json.loads(llm.ultimas[1]["content"])
    assert contexto["novas_mensagens_do_cliente"] == ["[áudio transcrito] Sim, a gente faz ortodontia e implante"]


def test_audio_sem_transcricao_pede_por_escrito_sem_largar_a_conversa(db, cenario, sf):
    empresa, conta = cenario
    _apos_primeiro_contato(db, sf, empresa)
    evento(db, conta, None, msg_id="AUD2", tipo_msg="audio")
    ingerir(sf)
    llm = LlmFalso({"acao": "responder", "texto": "não deve ser chamado"})
    assert rodar_job(sf, llm, SEG + timedelta(minutes=2)) == "pediu_texto_da_midia"
    assert llm.chamadas == 0
    db.expire_all()
    conversa = db.query(servico.WhatsappConversa).one()
    assert conversa.controle == "automatizada"
    ultima = db.query(servico.WhatsappOutbox).order_by(servico.WhatsappOutbox.id.desc()).first()
    assert "por escrito" in ultima.texto and "áudio" in ultima.texto


def test_imagem_sozinha_espera_o_texto_que_vem_depois(db, cenario, sf):
    """Print e, segundos depois, a explicação em texto."""
    empresa, conta = cenario
    _apos_primeiro_contato(db, sf, empresa)
    evento(db, conta, None, msg_id="IMG9", tipo_msg="imagem")
    ingerir(sf, SEG + timedelta(minutes=1))  # rodar_job processa em agora + 1 min
    llm = LlmFalso({"acao": "responder", "texto": "Entendi, então vocês aparecem no Google mas não têm site."})
    assert rodar_job(sf, llm, SEG + timedelta(seconds=10)) == "aguardando_texto_da_midia"
    evento(db, conta, "Ainda sem site, só o perfil do mapa", msg_id="TXT9")
    ingerir(sf, SEG + timedelta(minutes=1, seconds=12))
    assert rodar_job(sf, llm, SEG + timedelta(seconds=40)) == "outbox_responder"
    contexto = json.loads(llm.ultimas[1]["content"])
    assert contexto["novas_mensagens_do_cliente"] == [
        "[o cliente mandou uma imagem que você não consegue abrir]", "Ainda sem site, só o perfil do mapa"]


def test_imagem_com_legenda_de_comprovante_ainda_vai_para_o_operador(db, cenario, sf):
    empresa, conta = cenario
    _apos_primeiro_contato(db, sf, empresa)
    evento(db, conta, "segue o comprovante", msg_id="IMG1", tipo_msg="imagem")
    ingerir(sf)
    assert rodar_job(sf, LlmFalso(), SEG + timedelta(minutes=2)) == "escalado_comprovante"
