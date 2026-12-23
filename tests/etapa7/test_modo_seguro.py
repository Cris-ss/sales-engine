"""Modo seguro: o WhatsApp pede para desacelerar, o número espera e, no 3º aviso seguido, para de abordar até você liberar."""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select

from api.persistence.whatsapp_models import WhatsappAuditoria, WhatsappConversa, WhatsappJob
from etapa7_whatsapp import fila, modo_seguro
from etapa7_whatsapp.bloqueios import bloqueios_da_conversa
from etapa7_whatsapp.guards import agora_utc, avaliar_outbox
from tests.etapa7.test_varios_numeros import _segundo_numero
from tests.etapa7.test_whatsapp import SEG, LlmFalso, _pergunta, autorizar, cenario, rodar_job, saidas, sf  # noqa: F401


def _aviso(db, conta, quando, restrito=False):
    db.add(WhatsappAuditoria(conta_id=conta.id, ator="gateway", acao=modo_seguro.AVISO, detalhes={"restrito": restrito}, criado_em=quando))
    db.commit()


def test_um_aviso_segura_a_abordagem_por_15_minutos(db, cenario, sf):
    empresa, conta = cenario
    autorizar(db, empresa)
    _aviso(db, conta, SEG - timedelta(minutes=5))
    assert rodar_job(sf, LlmFalso(_pergunta()), SEG) == "adiado_modo_seguro"  # nem gasta IA
    db.expire_all()
    assert db.execute(select(WhatsappJob)).scalar_one().proxima_execucao_em == SEG + timedelta(minutes=10)
    assert rodar_job(sf, LlmFalso(_pergunta()), SEG + timedelta(minutes=11)).startswith("outbox")


def test_tres_avisos_seguidos_param_e_abordagem_entregue_entre_eles_zera(db, cenario, sf):
    empresa, conta = cenario
    autorizar(db, empresa)
    rodar_job(sf, LlmFalso(_pergunta()), SEG)
    [out] = saidas(db)
    for m in (60, 40, 20):
        _aviso(db, conta, SEG - timedelta(minutes=m))
    v = avaliar_outbox(db, out, SEG)
    assert (v.acao, v.motivo) == ("adiar", "modo_seguro")
    out.primeiro_contato = False  # resposta a cliente não é segurada
    db.flush()
    assert avaliar_outbox(db, out, SEG).motivo != "modo_seguro"
    out.primeiro_contato, out.status, out.enviado_em = True, "entregue", SEG - timedelta(minutes=30)
    db.flush()
    e = modo_seguro.estado(db, conta.id)
    assert (e.avisos, e.parado) == (1, False)


def test_restricao_explicita_para_na_hora_e_a_tela_explica(db, cenario):
    empresa, conta = cenario
    autorizar(db, empresa)
    _aviso(db, conta, SEG, restrito=True)
    assert modo_seguro.estado(db, conta.id).parado
    conversa = db.execute(select(WhatsappConversa)).scalar_one()
    assert "modo_seguro" in [b["codigo"] for b in bloqueios_da_conversa(db, conversa, SEG)]


def test_numero_parado_passa_os_leads_novos_para_outro(db, cenario, fab):
    _, conta = cenario
    n2 = _segundo_numero(db)
    _aviso(db, conta, SEG, restrito=True)
    assert conta.id in fila.numeros_travados(db, [conta, n2], SEG)


def test_liberar_pela_api_zera_os_avisos_e_remonta_a_fila(client, db, cenario):
    empresa, conta = cenario
    autorizar(db, empresa)
    _aviso(db, conta, agora_utc() - timedelta(minutes=1), restrito=True)
    n = client.get("/api/v1/whatsapp/numeros").json()["itens"][0]
    assert n["modo_seguro"]["parado"] is True
    r = client.post(f"/api/v1/whatsapp/numeros/{conta.id}/voltar-a-abordar")
    assert r.status_code == 200 and r.json()["modo_seguro"] == {"avisos": 0, "parado": False, "ate": None}
    assert client.post("/api/v1/whatsapp/numeros/999/voltar-a-abordar").status_code == 404
