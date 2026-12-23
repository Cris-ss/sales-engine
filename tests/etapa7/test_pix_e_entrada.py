"""Pix depois do aceite (template fixo), comprovante vira aviso (nunca pagamento) e atendimento a quem te procurou."""

from __future__ import annotations

import copy
import json
from datetime import timedelta

import pytest
from sqlalchemy import select

from api.persistence.whatsapp_models import (
    WhatsappConversa, WhatsappJob, WhatsappNotificacaoOperador, WhatsappOutbox,
)
from etapa7_whatsapp import servico
from etapa7_whatsapp.decisao import Decisao, DecisaoInvalida, validar_decisao
from etapa7_whatsapp.politica import DEFAULT_CONFIG, politica_ativa, publicar_politica
from tests.etapa7.test_copiloto import copiloto  # noqa: F401
from tests.etapa7.test_whatsapp import (  # noqa: F401
    JID, SEG, LlmFalso, _fluxo_ate_o_aceite, cenario, evento, ingerir, rodar_job, saidas, sf,
)

PIX = {"chave": "12.345.678/0001-90", "tipo": "CNPJ", "titular": "WebExemplo"}


def _com_pix(db):
    cfg = copy.deepcopy(politica_ativa(db).config)
    cfg["pix"] = PIX
    publicar_politica(db, cfg, "teste")
    db.commit()


def test_aceite_com_pix_configurado_manda_a_chave_sozinha_num_balao(db, cenario, sf):
    empresa, conta = cenario
    _com_pix(db)
    assert _fluxo_ate_o_aceite(db, sf, empresa, conta) == "outbox_registrar_aceite"
    textos = [o.texto for o in saidas(db, "aguardando_envio")]
    assert textos[0] == "Perfeito! Vou passar para a equipe seguir com os próximos passos."
    assert "R$ 3.350" in textos[1] and "WebExemplo" in textos[1] and "(CNPJ)" in textos[1]
    assert textos[2] == PIX["chave"]  # sozinha: fácil de copiar
    assert "comprovante" in textos[3]


def test_sem_chave_pix_na_politica_nada_de_pix(db, cenario, sf):
    empresa, conta = cenario
    _fluxo_ate_o_aceite(db, sf, empresa, conta)
    assert [o.texto for o in saidas(db, "aguardando_envio")] == ["Perfeito! Vou passar para a equipe seguir com os próximos passos."]


@pytest.mark.parametrize("texto", [
    "Fechado! Segue a chave Pix: 123.456.789-00",
    "Pode pagar no Pix: contato@exemplo.com.br",
    "Te mando o boleto agora.",
    "Agência 0001, conta corrente 12345-6.",
])
def test_ia_nunca_escreve_dados_de_pagamento(texto):
    with pytest.raises(DecisaoInvalida, match="dados_de_pagamento|texto_com_link"):  # chave em e-mail também é barrada como link
        validar_decisao(Decisao(acao="responder", texto=texto), DEFAULT_CONFIG, descoberta_ok=True, proposta_vigente=True)


@pytest.mark.parametrize("texto", ["Aceitamos Pix, sim. Já te mando os dados.", "Somos uma agência de sites para clínicas."])
def test_ia_pode_falar_de_pix_ou_agencia_sem_dados(texto):
    d, _ = validar_decisao(Decisao(acao="responder", texto=texto), DEFAULT_CONFIG, True, True)
    assert d.acao == "responder"


def test_arquivo_depois_do_aceite_e_possivel_comprovante_e_nunca_pagamento(db, cenario, sf):
    empresa, conta = cenario
    _fluxo_ate_o_aceite(db, sf, empresa, conta)
    with sf() as s:
        s.query(WhatsappOutbox).update({"status": "aceita", "enviado_em": SEG + timedelta(minutes=10)})
        s.commit()
    evento(db, conta, None, msg_id="COMP1", tipo_msg="imagem")
    ingerir(sf)
    llm = LlmFalso()
    assert rodar_job(sf, llm, SEG + timedelta(minutes=20)) == "escalado_comprovante"
    assert llm.chamadas == 0
    db.expire_all()
    c = db.execute(select(WhatsappConversa)).scalar_one()
    assert (c.controle, c.motivo_escalada, c.estagio) == ("humano", "possivel_comprovante", "aceita")
    aviso = db.execute(select(WhatsappNotificacaoOperador).where(WhatsappNotificacaoOperador.tipo == "escalada")).scalar_one()
    assert "POSSÍVEL COMPROVANTE" in aviso.texto and "nada foi marcado como pago" in aviso.texto


# ------------------------------------------------------------------ quem te procurou

def _quem_chamou(db, sf, conta, texto="Oi, vi o anúncio de vocês. Quanto custa um site?"):
    evento(db, conta, texto, msg_id="ENT1", jid="5541988887777@s.whatsapp.net")
    ingerir(sf)
    db.expire_all()
    return db.execute(select(WhatsappConversa).where(WhatsappConversa.controle == "fora_escopo")).scalar_one()


def test_quem_chamou_fica_fora_do_escopo_sem_ia_ate_voce_aprovar(db, cenario, sf):
    _, conta = cenario
    _quem_chamou(db, sf, conta)
    assert db.execute(select(WhatsappJob)).first() is None  # nada vai para a IA sozinho


def test_atender_com_ia_responde_ao_que_a_pessoa_escreveu_em_modo_consultivo(db, cenario, fab, sf):
    _, conta = cenario
    conversa = _quem_chamou(db, sf, conta)
    servico.atender_entrada(db, conversa.id, "Clínica Nova", fab.nicho_c.id, "operador", SEG)
    db.commit()
    db.expire_all()
    c = db.get(WhatsappConversa, conversa.id)
    assert c.controle == "automatizada" and c.estado_comercial["origem"] == "entrada"
    jobs = db.execute(select(WhatsappJob).where(WhatsappJob.status == "pendente")).scalars().all()
    assert [j.tipo for j in jobs] == ["processar_entrada"]  # resposta, não abordagem fria
    llm = LlmFalso({"acao": "perguntar", "texto": "Oi! Que bom que chamou. O site institucional sai por R$ 3.000. Você já tem algum site hoje?"})
    assert rodar_job(sf, llm, SEG + timedelta(minutes=1)) == "outbox_perguntar"
    contexto = json.loads(llm.ultimas[1]["content"])
    assert contexto["novas_mensagens_do_cliente"] == ["Oi, vi o anúncio de vocês. Quanto custa um site?"]
    assert contexto["estado_comercial"]["origem"] == "entrada"


def test_atender_so_vale_para_fora_do_escopo_e_exige_confirmacao_na_api(client, db, cenario, fab, sf):
    _, conta = cenario
    conversa = _quem_chamou(db, sf, conta)
    url = f"/api/v1/whatsapp/conversas/{conversa.id}/atender"
    assert client.post(url, json={"nome": "Clínica Nova", "nicho_id": fab.nicho_c.id}).status_code == 422
    assert client.post(url, json={"nome": "Clínica Nova", "nicho_id": fab.nicho_c.id, "confirmar": True}).status_code == 201
    r = client.post(url, json={"nome": "Clínica Nova", "nicho_id": fab.nicho_c.id, "confirmar": True})
    assert r.status_code == 409  # já está sendo atendida
