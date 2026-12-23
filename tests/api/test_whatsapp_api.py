"""API da Etapa 7: autorização, kill switch, política e caixa de entrada (sem gateway, sem modelo)."""

from __future__ import annotations

from sqlalchemy import func, select

from api.persistence.whatsapp_models import WhatsappConta, WhatsappJob, WhatsappOutbox

FONE = "41991234567"


def _empresa(fab, db):
    e = fab.empresa("Alfa", tel1=FONE, tel2="4133334444")
    db.commit()
    return e


def test_autorizar_exige_confirmacao_e_e_idempotente(client, fab, db):
    e = _empresa(fab, db)
    r = client.post(f"/api/v1/whatsapp/leads/{e.id}/autorizar", json={"telefone": FONE})
    assert r.status_code == 422 and r.json()["erro"]["codigo"] == "confirmacao_necessaria"
    r1 = client.post(f"/api/v1/whatsapp/leads/{e.id}/autorizar", json={"telefone": FONE, "confirmar": True})
    r2 = client.post(f"/api/v1/whatsapp/leads/{e.id}/autorizar", json={"telefone": FONE, "confirmar": True})
    assert r1.status_code == 201 and r1.json()["criada"] is True and r2.json()["criada"] is False
    assert db.execute(select(func.count()).select_from(WhatsappJob)).scalar_one() == 1
    info = client.get(f"/api/v1/whatsapp/leads/{e.id}").json()
    assert [t["autorizacao"] is not None for t in info["telefones"]] == [True, False]  # só o número escolhido


def test_autorizar_telefone_de_outra_empresa_e_recusado(client, fab, db):
    e = _empresa(fab, db)
    r = client.post(f"/api/v1/whatsapp/leads/{e.id}/autorizar", json={"telefone": "11900000000", "confirmar": True})
    assert r.status_code == 422 and r.json()["erro"]["codigo"] == "telefone_invalido"


def test_revogar_e_fora_de_escopo_na_caixa(client, fab, db):
    e = _empresa(fab, db)
    a = client.post(f"/api/v1/whatsapp/leads/{e.id}/autorizar", json={"telefone": FONE, "confirmar": True}).json()["autorizacao"]
    assert client.post(f"/api/v1/whatsapp/autorizacoes/{a['id']}/revogar").json()["status"] == "revogada"
    lista = client.get("/api/v1/whatsapp/conversas?controle=fora_escopo").json()
    assert len(lista["itens"]) == 1 and lista["resumo"]["fora_escopo"] == 1


def test_bloquear_numero_suprime_revoga_e_impede_nova_autorizacao(client, fab, db):
    e = _empresa(fab, db)
    r = client.post(f"/api/v1/whatsapp/leads/{e.id}/autorizar", json={"telefone": FONE, "confirmar": True}).json()
    cid = r["conversa_id"]
    assert client.post(f"/api/v1/whatsapp/conversas/{cid}/bloquear", json={}).status_code == 422
    assert client.post(f"/api/v1/whatsapp/conversas/{cid}/bloquear", json={"confirmar": True}).json()["suprimido"] is True
    det = client.get(f"/api/v1/whatsapp/conversas/{cid}").json()
    assert det["suprimido"] is True and det["autorizacao"] is None and det["controle"] == "encerrada"
    assert client.post(f"/api/v1/whatsapp/leads/{e.id}/autorizar", json={"telefone": FONE, "confirmar": True}).status_code >= 400
    assert client.post("/api/v1/whatsapp/conversas/999999/bloquear", json={"confirmar": True}).status_code == 404

def test_kill_switch_e_status(client, fab, db):
    s = client.get("/api/v1/whatsapp/status").json()
    assert s["automacao_habilitada"] is False and s["vendas_ativas"] is False and s["estado"] == "desconectado"
    conta = client.post("/api/v1/whatsapp/kill-switch", json={"pausar": True, "motivo": "teste"}).json()
    assert conta["motivo_pausa"] == "teste"
    db.expire_all()
    assert db.execute(select(WhatsappConta.kill_geracao)).scalar_one() == 1


def test_conectar_exige_confirmacao_e_grava_comando(client, db):
    assert client.post("/api/v1/whatsapp/conectar", json={}).status_code == 422
    assert client.post("/api/v1/whatsapp/conectar", json={"confirmar": True}).status_code == 200
    db.expire_all()
    assert db.execute(select(WhatsappConta.comando_pendente)).scalar_one() == "conectar"
    assert client.get("/api/v1/whatsapp/qr").status_code == 404


def test_politica_versionada_e_ativar_vendas_exige_confirmacao(client):
    p = client.get("/api/v1/whatsapp/politica").json()["ativa"]
    assert p["versao"] == 1 and p["config"]["vendas_ativas"] is False
    cfg = p["config"]
    cfg["vendas_ativas"] = True
    r = client.put("/api/v1/whatsapp/politica", json={"config": cfg})
    assert r.status_code == 422 and r.json()["erro"]["codigo"] == "confirmacao_necessaria"
    ok = client.put("/api/v1/whatsapp/politica", json={"config": cfg, "confirmar_ativacao_vendas": True})
    assert ok.status_code == 200 and ok.json()["versao"] == 2
    cfg["pacotes"]["sdr"]["piso_setup_centavos"] = 10**9
    assert client.put("/api/v1/whatsapp/politica", json={"config": cfg}).status_code == 422


def test_envio_manual_pela_api_cria_outbox_e_exige_autorizacao(client, fab, db):
    e = _empresa(fab, db)
    aut = client.post(f"/api/v1/whatsapp/leads/{e.id}/autorizar", json={"telefone": FONE, "confirmar": True}).json()
    cid = aut["conversa_id"]
    # padrão = modo copiloto: o sistema não envia nada, nem "manual" pela interface
    bloq = client.post(f"/api/v1/whatsapp/conversas/{cid}/mensagens", json={"texto": "Olá, tudo bem?"})
    assert bloq.status_code == 409 and bloq.json()["erro"]["codigo"] == "modo_envio_manual"
    cfg = client.get("/api/v1/whatsapp/politica").json()["ativa"]["config"]
    cfg["modo_envio"] = "automatico"
    assert client.put("/api/v1/whatsapp/politica", json={"config": cfg}).json()["erro"]["codigo"] == "confirmacao_necessaria"
    assert client.put("/api/v1/whatsapp/politica", json={"config": cfg, "confirmar_envio_automatico": True}).status_code == 200
    r = client.post(f"/api/v1/whatsapp/conversas/{cid}/mensagens", json={"texto": "Olá, tudo bem?"})
    assert r.status_code == 201
    det = client.get(f"/api/v1/whatsapp/conversas/{cid}").json()
    assert det["controle"] == "humano" and det["mensagens"][-1]["autoria"] == "operador"
    client.post(f"/api/v1/whatsapp/autorizacoes/{aut['autorizacao']['id']}/revogar")
    r2 = client.post(f"/api/v1/whatsapp/conversas/{cid}/mensagens", json={"texto": "de novo"})
    assert r2.status_code == 409 and r2.json()["erro"]["codigo"] == "sem_autorizacao"
    assert db.execute(select(func.count()).select_from(WhatsappOutbox)).scalar_one() == 1


def test_status_expoe_avisos_ao_operador_pendentes_e_com_falha(client, db):
    from api.persistence.whatsapp_models import WhatsappConta, WhatsappNotificacaoOperador

    client.get("/api/v1/whatsapp/status")
    conta = db.execute(select(WhatsappConta)).scalar_one()
    db.add_all([WhatsappNotificacaoOperador(conta_id=conta.id, texto="a"), WhatsappNotificacaoOperador(conta_id=conta.id, texto="b", status="falhou")])
    db.commit()
    assert client.get("/api/v1/whatsapp/status").json()["notificacoes_operador"] == {"pendentes": 1, "falhas": 1}


# ------------------------------------------------------------------ atalho: criar empresa + autorizar

def _novo(client, **kw):
    corpo = {"telefone": "5541977776666", "nome": "Padaria Modelo", "nicho_id": kw.pop("nicho_id"), "confirmar": True, **kw}
    return client.post("/api/v1/whatsapp/autorizar-novo", json=corpo)


def test_autorizar_novo_cria_empresa_manual_e_autoriza_no_mesmo_passo(client, fab, db):
    from api.persistence.whatsapp_models import WhatsappAutorizacao, WhatsappConversa
    from db.models import Empresa

    db.commit()
    r = _novo(client, nicho_id=fab.nicho_c.id)
    assert r.status_code == 201 and r.json()["empresa_criada"] is True and r.json()["criada"] is True
    db.expire_all()
    e = db.get(Empresa, r.json()["empresa_id"])
    assert (e.fonte, e.nome_fantasia, e.telefone1, e.nicho_id, e.cnpj) == ("manual_operador", "Padaria Modelo", "41977776666", fab.nicho_c.id, None)
    assert db.execute(select(WhatsappAutorizacao.status)).scalar_one() == "ativa"
    assert db.execute(select(WhatsappConversa.controle)).scalar_one() == "automatizada"
    assert db.execute(select(func.count()).select_from(WhatsappJob)).scalar_one() == 1  # primeiro contato na fila (sem segundo clique)
    # aparece na Lista como qualquer outro lead, com a origem marcada
    lead = client.get(f"/api/v1/leads/{e.id}").json()
    assert lead["fonte"] == "manual_operador" and lead["nome"] == "Padaria Modelo" and lead["coluna"] == "novo"
    itens = client.get("/api/v1/leads?q=Padaria").json()["itens"]
    assert [i["id"] for i in itens] == [e.id]


def test_autorizar_novo_com_telefone_ja_cadastrado_nao_duplica_a_empresa(client, fab, db):
    from db.models import Empresa

    existente = fab.empresa("Ja Existe", tel1="41977776666")
    db.commit()
    r = _novo(client, nicho_id=fab.nicho_c.id)
    assert r.status_code == 201 and r.json()["empresa_criada"] is False and r.json()["empresa_id"] == existente.id
    assert db.execute(select(func.count()).select_from(Empresa)).scalar_one() == 1


def test_autorizar_novo_validacoes_e_supressao_nao_deixam_empresa_orfa(client, fab, db):
    from api.persistence.whatsapp_models import WhatsappConta, WhatsappContato, WhatsappSupressao
    from db.models import Empresa

    assert _novo(client, nicho_id=fab.nicho_c.id, confirmar=False).json()["erro"]["codigo"] == "confirmacao_necessaria"
    assert _novo(client, nicho_id=fab.nicho_c.id, telefone="123").json()["erro"]["codigo"] == "telefone_invalido"
    assert _novo(client, nicho_id=999999).json()["erro"]["codigo"] == "nicho_nao_encontrado"
    assert _novo(client, nicho_id=fab.nicho_c.id, nome=" ").status_code == 422
    conta = client.get("/api/v1/whatsapp/status") and db.execute(select(WhatsappConta)).scalar_one()
    contato = WhatsappContato(telefone_e164="+5541977776666")
    db.add(contato)
    db.flush()
    db.add(WhatsappSupressao(conta_id=conta.id, contato_id=contato.id, motivo="descadastro", origem="teste"))
    db.commit()
    r = _novo(client, nicho_id=fab.nicho_c.id)
    assert r.status_code == 409 and r.json()["erro"]["codigo"] == "contato_suprimido"
    assert db.execute(select(func.count()).select_from(Empresa)).scalar_one() == 0  # a empresa não foi criada


def test_aviso_de_aceite_usa_o_nome_da_empresa_criada_pelo_atalho(client, fab, db):
    from types import SimpleNamespace

    from api.persistence.whatsapp_models import WhatsappConversa
    from etapa7_whatsapp import servico

    db.commit()
    r = _novo(client, nicho_id=fab.nicho_c.id)
    db.expire_all()
    conversa = db.get(WhatsappConversa, r.json()["conversa_id"])
    proposta = SimpleNamespace(pacote="site", itens=[], setup_centavos=300_000, mensalidade_centavos=0, desconto_pct=0)
    texto = servico.texto_notificacao_aceite(db, conversa, proposta)
    assert "Aceite registrado: Padaria Modelo" in texto and "+5541977776666" in texto


# ------------------------------------------------------------------ editar telefone de lead existente sem telefone

def _sem_telefone(fab, db, nome="Oficina Exemplo"):
    e = fab.empresa(nome)
    db.commit()
    return e


def test_lead_sem_telefone_recebe_telefone_manual_e_pode_ser_autorizado(client, fab, db):
    from api.persistence.whatsapp_models import EmpresaTelefoneManual
    from db.models import Empresa

    e = _sem_telefone(fab, db)
    info = client.get(f"/api/v1/whatsapp/leads/{e.id}").json()
    assert info["telefones"] == [] and info["pode_adicionar_telefone"] is True
    r = client.put(f"/api/v1/whatsapp/leads/{e.id}/telefone", json={"telefone": "(41) 99123-4567"})
    assert r.status_code == 200 and r.json()["alterado"] is True
    db.expire_all()
    assert db.get(Empresa, e.id).telefone1 == "41991234567"  # mesmo formato dos telefones da Receita
    reg = db.execute(select(EmpresaTelefoneManual)).scalar_one()
    assert (reg.empresa_id, reg.telefone, reg.campo, reg.origem) == (e.id, "41991234567", "telefone1", "manual_operador")
    info = client.get(f"/api/v1/whatsapp/leads/{e.id}").json()
    assert info["telefones"][0]["telefone"] == "+5541991234567" and info["telefones"][0]["origem"] == "manual_operador"
    # o botão de autorizar passa a funcionar com esse número
    a = client.post(f"/api/v1/whatsapp/leads/{e.id}/autorizar", json={"telefone": "+5541991234567", "confirmar": True})
    assert a.status_code == 201 and a.json()["criada"] is True


def test_telefone_manual_nao_autoriza_nada_sozinho(client, fab, db):
    from api.persistence.whatsapp_models import WhatsappAutorizacao

    e = _sem_telefone(fab, db)
    client.put(f"/api/v1/whatsapp/leads/{e.id}/telefone", json={"telefone": "41991234567"})
    assert db.execute(select(func.count()).select_from(WhatsappAutorizacao)).scalar_one() == 0


def test_telefone_manual_validacao_idempotencia_e_nao_sobrescreve_dados_existentes(client, fab, db):
    from api.persistence.whatsapp_models import EmpresaTelefoneManual
    from db.models import Empresa

    e = _sem_telefone(fab, db)
    assert client.put(f"/api/v1/whatsapp/leads/{e.id}/telefone", json={"telefone": "123"}).json()["erro"]["codigo"] == "telefone_invalido"
    assert client.put("/api/v1/whatsapp/leads/999999/telefone", json={"telefone": "41991234567"}).status_code == 404
    client.put(f"/api/v1/whatsapp/leads/{e.id}/telefone", json={"telefone": "41991234567"})
    again = client.put(f"/api/v1/whatsapp/leads/{e.id}/telefone", json={"telefone": "5541991234567"})  # mesmo número, com DDI
    assert again.json()["alterado"] is False
    client.put(f"/api/v1/whatsapp/leads/{e.id}/telefone", json={"telefone": "4133334444"})  # segundo telefone: vai para telefone2
    full = client.put(f"/api/v1/whatsapp/leads/{e.id}/telefone", json={"telefone": "4144445555"})
    assert full.status_code == 409 and full.json()["erro"]["codigo"] == "sem_campo_livre"
    db.expire_all()
    emp = db.get(Empresa, e.id)
    assert (emp.telefone1, emp.telefone2) == ("41991234567", "4133334444")
    assert db.execute(select(func.count()).select_from(EmpresaTelefoneManual)).scalar_one() == 2


def test_telefone_da_receita_continua_sem_marca_de_origem_manual(client, fab, db):
    e = fab.empresa("Com Telefone", tel1="41991234567")
    db.commit()
    info = client.get(f"/api/v1/whatsapp/leads/{e.id}").json()
    assert info["telefones"][0]["origem"] is None and info["pode_adicionar_telefone"] is True  # telefone2 livre
    r = client.put(f"/api/v1/whatsapp/leads/{e.id}/telefone", json={"telefone": "4133334444"})
    info = client.get(f"/api/v1/whatsapp/leads/{e.id}").json()
    assert [t["origem"] for t in info["telefones"]] == [None, "manual_operador"]  # só o digitado é marcado


def test_api_mostra_por_que_a_conversa_automatizada_esta_parada(client, fab, db):
    e = _empresa(fab, db)
    a = client.post(f"/api/v1/whatsapp/leads/{e.id}/autorizar", json={"telefone": FONE, "confirmar": True}).json()
    conversa = client.get(f"/api/v1/whatsapp/conversas/{a['conversa_id']}").json()
    codigos = [b["codigo"] for b in conversa["bloqueios"]]
    assert "automacao_pausada" in codigos  # estado inicial da conta: pausada
    lead = client.get(f"/api/v1/whatsapp/leads/{e.id}").json()
    assert "automacao_pausada" in [b["codigo"] for b in lead["telefones"][0]["bloqueios"]]
    lista = client.get("/api/v1/whatsapp/conversas").json()["itens"]
    assert lista[0]["bloqueios"] and lista[0]["controle"] == "automatizada"
    client.post("/api/v1/whatsapp/kill-switch", json={"pausar": False})  # retomar automação
    codigos = [b["codigo"] for b in client.get(f"/api/v1/whatsapp/conversas/{a['conversa_id']}").json()["bloqueios"]]
    assert "automacao_pausada" not in codigos


def test_api_retomar_ia_recria_a_tarefa_e_o_aviso_de_sem_tarefa_some(client, fab, db):
    e = _empresa(fab, db)
    a = client.post(f"/api/v1/whatsapp/leads/{e.id}/autorizar", json={"telefone": FONE, "confirmar": True}).json()
    cid = a["conversa_id"]
    client.post(f"/api/v1/whatsapp/conversas/{cid}/pausar")
    r = client.post(f"/api/v1/whatsapp/conversas/{cid}/retomar-ia")
    assert r.status_code == 200 and r.json()["tarefa_recriada"] == "primeiro_contato"
    assert client.post(f"/api/v1/whatsapp/conversas/{cid}/retomar-ia").json()["tarefa_recriada"] is None  # sem duplicar
    codigos = [b["codigo"] for b in client.get(f"/api/v1/whatsapp/conversas/{cid}").json()["bloqueios"]]
    assert "sem_tarefa_nada_enviado" not in codigos
    assert db.execute(select(func.count()).select_from(WhatsappJob).where(WhatsappJob.status == "pendente")).scalar_one() == 1


def test_api_avisa_quando_automatizada_sem_nenhuma_tarefa(client, fab, db):
    e = _empresa(fab, db)
    a = client.post(f"/api/v1/whatsapp/leads/{e.id}/autorizar", json={"telefone": FONE, "confirmar": True}).json()
    db.execute(select(WhatsappJob))
    db.query(WhatsappJob).update({"status": "cancelado"})
    db.commit()
    b = client.get(f"/api/v1/whatsapp/conversas/{a['conversa_id']}").json()["bloqueios"]
    assert [x["codigo"] for x in b] == ["sem_tarefa_nada_enviado"] and b[0]["nivel"] == "alerta"


# ------------------------------------------------------------------ remover telefone digitado manualmente

def test_remover_telefone_manual_desvincula_revoga_autorizacao_e_mantem_o_historico(client, fab, db):
    from api.persistence.whatsapp_models import EmpresaTelefoneManual, WhatsappAutorizacao, WhatsappConversa, WhatsappMensagem
    from db.models import Empresa

    e = _sem_telefone(fab, db, "Loja Exemplo")
    client.put(f"/api/v1/whatsapp/leads/{e.id}/telefone", json={"telefone": "41991234567"})
    a = client.post(f"/api/v1/whatsapp/leads/{e.id}/autorizar", json={"telefone": "41991234567", "confirmar": True}).json()
    conv0 = db.get(WhatsappConversa, a["conversa_id"])
    db.add(WhatsappMensagem(conta_id=conv0.conta_id, conversa_id=conv0.id, contato_id=conv0.contato_id,
                            direcao="entrada", autoria="cliente", texto="histórico do teste", estado_transporte="entregue"))
    db.commit()
    r = client.post(f"/api/v1/whatsapp/leads/{e.id}/telefone/remover", json={"telefone": "(41) 99123-4567"})
    assert r.status_code == 200 and r.json() == {"empresa_id": e.id, "removido": True, "autorizacao_revogada": True}
    db.expire_all()
    emp = db.get(Empresa, e.id)
    assert (emp.telefone1, emp.telefone2) == (None, None)
    assert db.execute(select(func.count()).select_from(EmpresaTelefoneManual)).scalar_one() == 0
    assert db.execute(select(WhatsappAutorizacao.status)).scalar_one() == "revogada"
    conversa = db.get(WhatsappConversa, a["conversa_id"])
    assert conversa.controle == "fora_escopo"  # ninguém mais recebe resposta automática
    assert db.execute(select(func.count()).select_from(WhatsappMensagem).where(WhatsappMensagem.texto == "histórico do teste")).scalar_one() == 1
    # o lead volta a aceitar um telefone novo e não mostra mais o número
    info = client.get(f"/api/v1/whatsapp/leads/{e.id}").json()
    assert info["telefones"] == [] and info["pode_adicionar_telefone"] is True


def test_remover_telefone_recusa_o_que_veio_da_receita_ou_nao_pertence_ao_lead(client, fab, db):
    from db.models import Empresa

    e = fab.empresa("Com Telefone da Receita", tel1="41991234567")
    db.commit()
    r = client.post(f"/api/v1/whatsapp/leads/{e.id}/telefone/remover", json={"telefone": "41991234567"})
    assert r.status_code == 409 and r.json()["erro"]["codigo"] == "telefone_nao_e_manual"
    assert client.post(f"/api/v1/whatsapp/leads/{e.id}/telefone/remover", json={"telefone": "11900000000"}).status_code == 409
    assert client.post(f"/api/v1/whatsapp/leads/{e.id}/telefone/remover", json={"telefone": "123"}).json()["erro"]["codigo"] == "telefone_invalido"
    assert client.post("/api/v1/whatsapp/leads/999999/telefone/remover", json={"telefone": "41991234567"}).status_code == 404
    db.expire_all()
    assert db.get(Empresa, e.id).telefone1 == "41991234567"  # intacto


def test_remover_so_o_manual_preserva_o_da_receita_e_sem_autorizacao_apenas_remove(client, fab, db):
    from db.models import Empresa

    e = fab.empresa("Misto", tel1="4133334444")
    db.commit()
    client.put(f"/api/v1/whatsapp/leads/{e.id}/telefone", json={"telefone": "41991234567"})  # vai para telefone2
    r = client.post(f"/api/v1/whatsapp/leads/{e.id}/telefone/remover", json={"telefone": "41991234567"})
    assert r.json() == {"empresa_id": e.id, "removido": True, "autorizacao_revogada": False}
    db.expire_all()
    emp = db.get(Empresa, e.id)
    assert (emp.telefone1, emp.telefone2) == ("4133334444", None)
    assert client.post(f"/api/v1/whatsapp/leads/{e.id}/telefone/remover", json={"telefone": "41991234567"}).status_code == 409  # já removido
