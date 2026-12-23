"""API do modo copiloto: sugestão pendente, confirmar/descartar, registrar envio, contador de primeiros contatos."""

from __future__ import annotations

from sqlalchemy import func, select

from api.persistence.whatsapp_models import WhatsappConversa, WhatsappMensagem, WhatsappOutbox
from etapa7_whatsapp import servico

FONE = "41991234567"


def _conversa_com_sugestao(client, fab, db, texto="Olá! Vocês já têm site?"):
    e = fab.empresa("Alfa", tel1=FONE)
    db.commit()
    a = client.post(f"/api/v1/whatsapp/leads/{e.id}/autorizar", json={"telefone": FONE, "confirmar": True}).json()
    conversa = db.get(WhatsappConversa, a["conversa_id"])
    msg = servico.nova_sugestao(db, conversa, texto, acao="perguntar", primeiro_contato=True, pergunta=True)
    db.commit()
    return a["conversa_id"], msg.id


def test_status_mostra_modo_copiloto_e_o_contador_de_primeiros_contatos_do_dia(client, fab, db):
    s = client.get("/api/v1/whatsapp/status").json()
    assert s["modo_envio"] == "manual" and s["primeiros_contatos_hoje"] == 0 and s["sugestoes_pendentes"] == 0
    cid, mid = _conversa_com_sugestao(client, fab, db)
    assert client.get("/api/v1/whatsapp/status").json()["sugestoes_pendentes"] == 1
    assert client.post(f"/api/v1/whatsapp/mensagens/{mid}/enviada", json={}).status_code == 200
    s = client.get("/api/v1/whatsapp/status").json()
    assert s["sugestoes_pendentes"] == 0 and s["primeiros_contatos_hoje"] == 1  # lembrete, não bloqueia nada


def test_detalhe_da_conversa_lista_a_sugestao_pendente_e_a_caixa_filtra_por_ela(client, fab, db):
    cid, mid = _conversa_com_sugestao(client, fab, db, "Olá! Texto sugerido.")
    d = client.get(f"/api/v1/whatsapp/conversas/{cid}").json()
    assert [(x["id"], x["texto"], x["primeiro_contato"]) for x in d["sugestoes"]] == [(mid, "Olá! Texto sugerido.", True)]
    assert "sugestao_aguardando_envio" in [b["codigo"] for b in d["bloqueios"]]  # (a conta de teste segue pausada: outros avisos coexistem)
    lista = client.get("/api/v1/whatsapp/conversas?sugestoes=true").json()
    assert [i["id"] for i in lista["itens"]] == [cid] and lista["itens"][0]["sugestao_pendente"] is True and lista["resumo"]["com_sugestao"] == 1


def test_enviei_outra_versao_pela_api_e_descartar(client, fab, db):
    cid, mid = _conversa_com_sugestao(client, fab, db)
    r = client.post(f"/api/v1/whatsapp/mensagens/{mid}/enviada", json={"texto": "Oi! Sou da WebExemplo, vocês têm site?"})
    assert r.status_code == 200 and r.json() == {"id": mid, "estado": "enviada_manual", "editada": True}
    d = client.get(f"/api/v1/whatsapp/conversas/{cid}").json()
    assert d["sugestoes"] == [] and any(m["texto"] == "Oi! Sou da WebExemplo, vocês têm site?" and m["estado"] == "enviada_manual" for m in d["mensagens"])
    assert client.post(f"/api/v1/whatsapp/mensagens/{mid}/enviada", json={}).status_code == 409  # já confirmada


def test_descartar_pela_api(client, fab, db):
    cid, mid = _conversa_com_sugestao(client, fab, db)
    assert client.post(f"/api/v1/whatsapp/mensagens/{mid}/descartar").json()["estado"] == "descartada"
    assert client.post(f"/api/v1/whatsapp/mensagens/{mid}/descartar").status_code == 409
    assert client.get(f"/api/v1/whatsapp/conversas/{cid}").json()["sugestoes"] == []


def test_registrar_envio_e_bloqueio_do_envio_manual_pelo_gateway(client, fab, db):
    cid, mid = _conversa_com_sugestao(client, fab, db)
    blq = client.post(f"/api/v1/whatsapp/conversas/{cid}/mensagens", json={"texto": "oi"})
    assert blq.status_code == 409 and blq.json()["erro"]["codigo"] == "modo_envio_manual"
    r = client.post(f"/api/v1/whatsapp/conversas/{cid}/registrar-envio", json={"texto": "Mandei pelo app"})
    assert r.status_code == 201 and r.json()["estado"] == "enviada_manual"
    d = client.get(f"/api/v1/whatsapp/conversas/{cid}").json()
    assert d["sugestoes"] == []  # a sugestão pendente ficou desatualizada
    assert db.execute(select(func.count()).select_from(WhatsappOutbox)).scalar_one() == 0  # NADA foi para o gateway
    assert client.post("/api/v1/whatsapp/conversas/999999/registrar-envio", json={"texto": "x"}).status_code == 404


def test_lead_informa_o_modo_para_a_tela_explicar_o_que_a_autorizacao_faz(client, fab, db):
    e = fab.empresa("Beta", tel1=FONE)
    db.commit()
    assert client.get(f"/api/v1/whatsapp/leads/{e.id}").json()["conta"]["modo_envio"] == "manual"


# ------------------------------------------------------------------ contador "aceites aguardando você"

def _com_aceite(client, fab, db):
    from api.persistence.whatsapp_models import AceiteComercial, PropostaComercial

    cid, _ = _conversa_com_sugestao(client, fab, db)
    prop = PropostaComercial(conversa_id=cid, politica_versao=1, pacote="site", itens=[], setup_centavos=300_000, status="aceita")
    db.add(prop)
    db.flush()
    aceite = AceiteComercial(proposta_id=prop.id)
    db.add(aceite)
    db.commit()
    return cid, aceite.id


def test_contador_de_aceites_aguardando_voce_e_marcar_como_tratado(client, fab, db):
    assert client.get("/api/v1/whatsapp/status").json()["aceites_pendentes"] == 0
    cid, aid = _com_aceite(client, fab, db)
    assert client.get("/api/v1/whatsapp/status").json()["aceites_pendentes"] == 1
    d = client.get(f"/api/v1/whatsapp/conversas/{cid}").json()
    assert [(a["id"], a["tratado_em"]) for a in d["aceites"]] == [(aid, None)]
    lista = client.get("/api/v1/whatsapp/conversas?aceites=true").json()
    assert [i["id"] for i in lista["itens"]] == [cid] and lista["itens"][0]["aceite_pendente"] is True and lista["resumo"]["com_aceite"] == 1
    r = client.post(f"/api/v1/whatsapp/aceites/{aid}/tratado")
    assert r.status_code == 200 and r.json()["tratado_em"] is not None
    assert client.post(f"/api/v1/whatsapp/aceites/{aid}/tratado").status_code == 200  # idempotente
    assert client.get("/api/v1/whatsapp/status").json()["aceites_pendentes"] == 0
    assert client.get("/api/v1/whatsapp/conversas?aceites=true").json()["itens"] == []
    assert client.post("/api/v1/whatsapp/aceites/999999/tratado").status_code == 404


# ------------------------------------------------------------------ contexto manual do lead (API)

def test_api_atalho_com_contexto_e_edicao_posterior_na_tela_do_lead(client, fab, db):
    db.commit()
    corpo = {"telefone": "5541977776666", "nome": "Padaria Nova", "nicho_id": fab.nicho_c.id, "confirmar": True,
             "contexto": "Site sem HTTPS; perde confiança do visitante."}
    r = client.post("/api/v1/whatsapp/autorizar-novo", json=corpo)
    assert r.status_code == 201
    eid = r.json()["empresa_id"]
    assert client.get(f"/api/v1/whatsapp/leads/{eid}").json()["contexto_manual"] == "Site sem HTTPS; perde confiança do visitante."
    # editar depois (lead existente)
    up = client.put(f"/api/v1/whatsapp/leads/{eid}/contexto", json={"contexto": "Novo: telefone não é clicável no celular."})
    assert up.status_code == 200 and up.json()["contexto_manual"] == "Novo: telefone não é clicável no celular."
    assert client.put(f"/api/v1/whatsapp/leads/{eid}/contexto", json={"contexto": ""}).json()["contexto_manual"] is None  # limpar
    assert client.put(f"/api/v1/whatsapp/leads/{eid}/contexto", json={"contexto": "x" * 4001}).status_code == 422
    assert client.put("/api/v1/whatsapp/leads/999999/contexto", json={"contexto": "x"}).status_code == 404


def test_api_atalho_sem_contexto_continua_funcionando(client, fab, db):
    db.commit()
    r = client.post("/api/v1/whatsapp/autorizar-novo",
                    json={"telefone": "5541977776666", "nome": "Sem Contexto", "nicho_id": fab.nicho_c.id, "confirmar": True})
    assert r.status_code == 201
    assert client.get(f"/api/v1/whatsapp/leads/{r.json()['empresa_id']}").json()["contexto_manual"] is None
