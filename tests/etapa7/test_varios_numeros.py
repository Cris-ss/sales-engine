"""Vários números de WhatsApp: distribuição da fila, limite por número, lead fixo no número que o abordou,
bloqueio e pausa valendo para todos, avisos pelo principal e a API dos números."""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import select

from api.persistence.whatsapp_models import WhatsappAutorizacao, WhatsappConversa, WhatsappJob, WhatsappNotificacaoOperador, WhatsappOutbox
from db.models import LeadScore
from etapa7_whatsapp import fila, servico
from etapa7_whatsapp.guards import avaliar_outbox, suprimido
from tests.etapa7.test_whatsapp import SEG, LlmFalso, _pergunta, cenario, rodar_job, sf  # noqa: F401

MEIO = lambda: 0.5  # noqa: E731


def _lead(fab, db, n, score=50):
    e = fab.empresa(f"Advocacia {n}", tel1=f"4199555{n:04d}", validacao=False)
    e.fonte = "csv"
    db.add(LeadScore(empresa_id=e.id, score=score, modelo_usado="csv", prompt_versao="csv-v1"))
    db.commit()
    return e


def _segundo_numero(db, pareado=True, **limites):
    n2 = servico.criar_numero(db, "Chip 2")
    if pareado:  # QR lido: o gateway grava o número e o estado
        n2.numero, n2.estado = "5541999990002", "conectado"
    if limites:
        servico.atualizar_numero(db, n2.id, novos_contatos_dia=limites["novos_contatos_dia"])
    db.commit()
    return n2


def test_fila_distribui_entre_os_numeros_pelo_horario_livre_mais_cedo(db, cenario, fab):
    _, principal = cenario
    n2 = _segundo_numero(db)
    leads = [_lead(fab, db, i) for i in range(4)]
    r = fila.agendar(db, [e.id for e in leads], "operador", SEG, aleatorio=MEIO)
    db.commit()
    por_numero = [x["conta_id"] for x in r]
    assert sorted(por_numero) == sorted([principal.id, principal.id, n2.id, n2.id])  # metade para cada
    assert r[0]["quando"] == SEG and r[1]["quando"] == SEG  # os dois números começam já, em paralelo
    conversas = {c.empresa_id: c.conta_id for c in db.execute(select(WhatsappConversa)).scalars()}
    assert all(conversas[x["empresa_id"]] == x["conta_id"] for x in r)  # a conversa fica no número que vai abordar


def test_limite_proprio_do_numero_novo_e_respeitado(db, cenario, fab):
    _, principal = cenario
    n2 = _segundo_numero(db, novos_contatos_dia=1)  # chip novo: só 1 por dia
    leads = [_lead(fab, db, 10 + i) for i in range(5)]
    r = fila.agendar(db, [e.id for e in leads], "operador", SEG, aleatorio=MEIO)
    do_chip_no_primeiro_dia = [x for x in r if x["conta_id"] == n2.id and x["quando"].date() == SEG.date()]
    assert len(do_chip_no_primeiro_dia) == 1


def test_numero_fora_das_abordagens_nao_recebe_leads(db, cenario, fab):
    _, principal = cenario
    n2 = _segundo_numero(db)
    servico.atualizar_numero(db, n2.id, usar_para_abordagem=False)
    db.commit()
    r = fila.agendar(db, [_lead(fab, db, 20 + i).id for i in range(3)], "operador", SEG, aleatorio=MEIO)
    assert {x["conta_id"] for x in r} == {principal.id}


def test_lead_que_ja_conversa_com_um_numero_continua_nele(db, cenario, fab):
    _, principal = cenario
    n2 = _segundo_numero(db)
    e = _lead(fab, db, 30)
    aut, conversa, _ = servico.autorizar_lead(db, e.id, e.telefone1, "operador", SEG, conta=n2)
    servico.revogar_autorizacao(db, aut.id, "operador")
    db.commit()
    aut2, conversa2, _ = servico.autorizar_lead(db, e.id, e.telefone1, "operador", SEG)  # pedido sem número: vai para o mesmo
    assert aut2.conta_id == n2.id and conversa2.id == conversa.id


def test_pausar_e_retomar_valem_para_todos_os_numeros(db, cenario):
    _, principal = cenario
    n2 = _segundo_numero(db)
    servico.alternar_kill_switch(db, True, "operador", "teste")
    db.commit()
    db.expire_all()
    assert not principal.automacao_habilitada and not db.get(type(n2), n2.id).automacao_habilitada
    servico.alternar_kill_switch(db, False, "operador")
    db.commit()
    db.expire_all()
    assert principal.automacao_habilitada and db.get(type(n2), n2.id).automacao_habilitada


def test_bloqueio_vale_para_todos_os_numeros(db, cenario, fab, sf):
    _, principal = cenario
    n2 = _segundo_numero(db)
    e = _lead(fab, db, 40)
    aut, conversa, _ = servico.autorizar_lead(db, e.id, e.telefone1, "operador", SEG, conta=principal)
    servico.suprimir(db, principal.id, conversa.contato_id, "descadastro", "teste")
    db.commit()
    assert suprimido(db, n2.id, conversa.contato_id)  # pediu para parar no principal = bloqueado no chip 2 também


def test_avisos_ao_operador_saem_sempre_do_numero_principal(db, cenario, fab):
    _, principal = cenario
    n2 = _segundo_numero(db)
    e = _lead(fab, db, 50)
    aut, conversa, _ = servico.autorizar_lead(db, e.id, e.telefone1, "operador", SEG, conta=n2)
    servico.notificar_escalada(db, n2, conversa, "pedido_de_atendimento_humano")
    db.commit()
    assert db.execute(select(WhatsappNotificacaoOperador.conta_id)).scalar_one() == principal.id


def test_envio_e_limitado_por_numero(db, cenario, fab, sf):
    """O intervalo entre primeiros contatos conta só os do MESMO número: dois números saem em paralelo."""
    _, principal = cenario
    n2 = _segundo_numero(db)
    a, b = _lead(fab, db, 60), _lead(fab, db, 61)
    _, c1, _ = servico.autorizar_lead(db, a.id, a.telefone1, "operador", SEG, conta=principal)
    _, c2, _ = servico.autorizar_lead(db, b.id, b.telefone1, "operador", SEG, conta=n2)
    db.commit()
    aut1 = servico.autorizacao_ativa(db, principal.id, c1.contato_id, SEG)
    o1 = servico._nova_saida(db, principal, c1, aut1, "oi", "ia", True)
    o1.status, o1.enviado_em = "aceita", SEG
    aut2 = servico.autorizacao_ativa(db, n2.id, c2.contato_id, SEG)
    o2 = servico._nova_saida(db, n2, c2, aut2, "oi", "ia", True)
    db.commit()
    assert avaliar_outbox(db, o2, SEG + timedelta(seconds=5)).ok  # o envio do principal não segura o chip 2


def test_api_cria_lista_e_edita_numeros(client, db, cenario):
    criado = client.post("/api/v1/whatsapp/numeros", json={"apelido": "Chip 2"}).json()
    assert criado["apelido"] == "Chip 2" and criado["estado"] == "desconectado" and criado["usar_para_abordagem"] is True
    editado = client.patch(f"/api/v1/whatsapp/numeros/{criado['id']}", json={"novos_contatos_dia": 3}).json()
    assert editado["novos_contatos_dia"] == 3 and editado["limite_proprio"] == 3
    volta = client.patch(f"/api/v1/whatsapp/numeros/{criado['id']}", json={"limpar_limite": True}).json()
    assert volta["limite_proprio"] is None
    status = client.get("/api/v1/whatsapp/status").json()
    assert [n["apelido"] for n in status["numeros"]][1] == "Chip 2"
    r = client.post("/api/v1/whatsapp/conectar", json={"confirmar": True, "conta_id": criado["id"]})
    assert r.status_code == 200
    db.expire_all()
    from api.persistence.whatsapp_models import WhatsappConta
    assert db.get(WhatsappConta, criado["id"]).comando_pendente == "conectar"
    assert client.get(f"/api/v1/whatsapp/qr?conta_id={criado['id']}").status_code == 404  # ainda sem QR
    assert client.post("/api/v1/whatsapp/numeros", json={"apelido": ""}).status_code == 422


def test_caixa_de_entrada_mostra_conversas_de_todos_os_numeros_com_a_origem(client, db, cenario, fab):
    _, principal = cenario
    n2 = _segundo_numero(db)
    a, b = _lead(fab, db, 70), _lead(fab, db, 71)
    servico.autorizar_lead(db, a.id, a.telefone1, "operador", SEG, conta=principal)
    servico.autorizar_lead(db, b.id, b.telefone1, "operador", SEG, conta=n2)
    db.commit()
    itens = client.get("/api/v1/whatsapp/conversas").json()["itens"]
    assert sorted(i["numero_apelido"] for i in itens) == sorted([principal.apelido or f"Número {principal.id}", "Chip 2"])


def test_aviso_de_previa_pronta_sai_do_principal_mesmo_com_a_conversa_no_chip(db, cenario, fab, sf):
    """Regressão: o aviso "Prévia pronta" era gravado no número da conversa, e o gateway só envia avisos do principal."""
    from etapa7_whatsapp import previas
    from etapa7_whatsapp.politica import politica_ativa, publicar_politica
    from tests.etapa7.test_previas import HTML_OK, config_estrategia

    _, principal = cenario
    publicar_politica(db, {**config_estrategia(politica_ativa(db).config), "modo_envio": "automatico"}, "teste")
    n2 = _segundo_numero(db)
    e = _lead(fab, db, 51)
    _, conversa, _ = servico.autorizar_lead(db, e.id, e.telefone1, "operador", SEG, conta=n2)
    previas.solicitar(db, conversa, "Advocacia em Curitiba.", SEG, aleatorio=lambda: 0.0)
    db.commit()
    assert previas.processar_proxima(sf, lambda prompt: HTML_OK, SEG) == "pronta"
    db.expire_all()
    avisos = db.execute(select(WhatsappNotificacaoOperador.conta_id, WhatsappNotificacaoOperador.tipo)).all()
    assert avisos == [(principal.id, "previa")]


@pytest.mark.parametrize("ajuste", ["nunca_pareado", "requer_pareamento", "fora_das_abordagens"])
def test_fila_nao_manda_lead_para_chip_que_nao_consegue_enviar(db, cenario, fab, ajuste):
    """Cartão criado mas QR ainda não lido, ou sessão caída: os leads ficam todos no principal, nada fica preso."""
    _, principal = cenario
    n2 = _segundo_numero(db, pareado=ajuste != "nunca_pareado")
    if ajuste == "requer_pareamento":
        n2.estado = "requer_pareamento"
    if ajuste == "fora_das_abordagens":
        n2.usar_para_abordagem = False
    db.commit()
    leads = [_lead(fab, db, 60 + i) for i in range(4)]
    r = fila.agendar(db, [e.id for e in leads], "operador", SEG)
    db.commit()
    assert {x["conta_id"] for x in r} == {principal.id}


def test_chip_pareado_mas_reconectando_continua_recebendo(db, cenario, fab):
    """Queda momentânea (reconectando/desconectado) não tira o chip da fila: o envio espera a conexão voltar."""
    _, principal = cenario
    n2 = _segundo_numero(db)
    n2.estado = "reconectando"
    db.commit()
    r = fila.agendar(db, [_lead(fab, db, 70 + i).id for i in range(4)], "operador", SEG)
    db.commit()
    assert {x["conta_id"] for x in r} == {principal.id, n2.id}


def _fila_so_no_principal(db, fab, base, n=6):
    """Fila montada quando o chip ainda não estava pareado: tudo no principal."""
    r = fila.agendar(db, [_lead(fab, db, base + i).id for i in range(n)], "operador", SEG, aleatorio=MEIO)
    db.commit()
    return r


def _pendentes(db):
    return db.execute(select(WhatsappJob).where(WhatsappJob.tipo == "primeiro_contato", WhatsappJob.status == "pendente")
                      .order_by(WhatsappJob.proxima_execucao_em, WhatsappJob.id)).scalars().all()


def test_chip_pareado_depois_assume_parte_da_fila_que_ja_estava_no_principal(db, cenario, fab):
    _, principal = cenario
    n2 = _segundo_numero(db, pareado=False, novos_contatos_dia=2)
    fila.redistribuir(db, SEG)  # ponto de partida: só o principal aborda
    ordem = [x["conversa_id"] for x in _fila_so_no_principal(db, fab, 100)]
    assert {j.conta_id for j in _pendentes(db)} == {principal.id}

    n2.numero, n2.estado = "5541999990002", "conectado"  # QR lido
    db.commit()
    movidos = fila.redistribuir(db, SEG, aleatorio=MEIO)
    db.commit()

    assert movidos and {m["para"] for m in movidos} == {n2.id}
    jobs = _pendentes(db)
    no_chip = [j for j in jobs if j.conta_id == n2.id]
    assert len([j for j in no_chip if j.proxima_execucao_em.date() == SEG.date()]) <= 2  # limite próprio do chip
    for j in no_chip:  # conversa, autorização e job mudam juntos (o gateway envia pelo número da conversa)
        conversa = db.get(WhatsappConversa, j.conversa_id)
        aut = db.get(WhatsappAutorizacao, int(j.chave_idempotencia.split(":")[1]))
        assert conversa.conta_id == n2.id and aut.conta_id == n2.id
    assert any(j.proxima_execucao_em == SEG for j in no_chip)  # o chip começa já
    assert sorted(j.conversa_id for j in jobs) == sorted(ordem)  # ninguém some nem duplica
    assert fila.redistribuir(db, SEG) == []  # mesmo conjunto de números: a fila não fica "dançando"


def test_lead_que_ja_tem_mensagem_nao_muda_de_numero(db, cenario, fab):
    from api.persistence.whatsapp_models import WhatsappMensagem
    _, principal = cenario
    n2 = _segundo_numero(db, pareado=False)
    fila.redistribuir(db, SEG)
    r = _fila_so_no_principal(db, fab, 120, n=4)
    for x in r:
        c = db.get(WhatsappConversa, x["conversa_id"])
        db.add(WhatsappMensagem(conta_id=c.conta_id, conversa_id=c.id, contato_id=c.contato_id, direcao="entrada",
                                autoria="cliente", texto="oi"))
    n2.numero, n2.estado = "5541999990002", "conectado"
    db.commit()
    assert fila.redistribuir(db, SEG, aleatorio=MEIO) == []
    assert {j.conta_id for j in _pendentes(db)} == {principal.id}


def test_chip_que_cai_devolve_ao_principal_os_leads_ainda_nao_abordados(db, cenario, fab):
    _, principal = cenario
    n2 = _segundo_numero(db)
    fila.redistribuir(db, SEG)
    fila.agendar(db, [_lead(fab, db, 140 + i).id for i in range(4)], "operador", SEG, aleatorio=MEIO)
    db.commit()
    assert n2.id in {j.conta_id for j in _pendentes(db)}
    n2.estado = "requer_pareamento"  # sessão revogada no celular
    db.commit()
    fila.redistribuir(db, SEG, aleatorio=MEIO)
    db.commit()
    assert {j.conta_id for j in _pendentes(db)} == {principal.id}


def test_lead_suprimido_no_chip_nao_vai_para_ele(db, cenario, fab):
    from api.persistence.whatsapp_models import WhatsappSupressao
    _, principal = cenario
    n2 = _segundo_numero(db, pareado=False)
    fila.redistribuir(db, SEG)
    r = _fila_so_no_principal(db, fab, 160, n=2)
    for x in r:
        c = db.get(WhatsappConversa, x["conversa_id"])
        db.add(WhatsappSupressao(conta_id=n2.id, contato_id=c.contato_id, motivo="bloqueio_manual", origem="teste"))
    n2.numero, n2.estado = "5541999990002", "conectado"
    db.commit()
    assert fila.redistribuir(db, SEG, aleatorio=MEIO) == []


def test_caixa_de_entrada_mostra_no_topo_a_abordagem_recem_enviada_sem_resposta(client, db, cenario, fab):
    """Chip novo acabou de abordar e o lead ainda não respondeu: a conversa aparece no topo, não depois das que têm
    resposta antiga (antes a ordem era só pela última mensagem RECEBIDA e ela sumia além do limite da lista)."""
    _, principal = cenario
    n2 = _segundo_numero(db)
    antigas = []
    for i in range(3):
        e = _lead(fab, db, 180 + i)
        _, c, _ = servico.autorizar_lead(db, e.id, e.telefone1, "operador", SEG, conta=principal)
        c.ultima_recebida_em = c.ultima_enviada_em = SEG - timedelta(days=1, minutes=i)
        antigas.append(c.id)
    e = _lead(fab, db, 190)
    _, nova, _ = servico.autorizar_lead(db, e.id, e.telefone1, "operador", SEG, conta=n2)
    nova.ultima_enviada_em = SEG  # só enviamos; ultima_recebida_em continua vazia
    db.commit()
    itens = client.get("/api/v1/whatsapp/conversas", params={"limite": 2}).json()["itens"]
    assert itens[0]["id"] == nova.id and itens[0]["numero_apelido"] == "Chip 2"


def test_subir_o_limite_de_um_numero_remonta_a_fila_com_a_vaga_nova(db, cenario, fab):
    _, principal = cenario
    servico.atualizar_numero(db, principal.id, novos_contatos_dia=2)
    db.commit()
    fila.redistribuir(db, SEG)
    fila.agendar(db, [_lead(fab, db, 200 + i).id for i in range(6)], "operador", SEG, aleatorio=MEIO)
    db.commit()
    assert len([j for j in _pendentes(db) if j.proxima_execucao_em.date() == SEG.date()]) == 2
    servico.atualizar_numero(db, principal.id, novos_contatos_dia=4)  # ex.: Principal de 10 para 15
    db.commit()
    fila.redistribuir(db, SEG, aleatorio=MEIO)
    db.commit()
    assert len([j for j in _pendentes(db) if j.proxima_execucao_em.date() == SEG.date()]) == 4
    assert fila.redistribuir(db, SEG) == [] and len(_pendentes(db)) == 6


def test_chip_com_automacao_desligada_nao_recebe_leads_mas_pausa_geral_nao_esvazia(db, cenario, fab):
    """Número reconectado com a automação ainda pausada e a fila seguiu mandando leads para ele."""
    _, principal = cenario
    n2 = _segundo_numero(db)
    n2.automacao_habilitada = False
    db.commit()
    r = fila.agendar(db, [_lead(fab, db, 400 + i).id for i in range(4)], "operador", SEG)
    db.commit()
    assert {x["conta_id"] for x in r} == {principal.id}
    servico.alternar_kill_switch(db, True, "operador")  # pausa geral: todos desligados, o chip continua na fila
    db.commit()
    assert {c.id for c in fila._numeros_que_abordam(servico.contas(db))} == {principal.id, n2.id}


def _abordagem_presa_no_chip(db, fab, n2, n, quando=SEG):
    e = _lead(fab, db, n)
    _, c, _ = servico.autorizar_lead(db, e.id, e.telefone1, "operador", quando, conta=n2)
    db.commit()
    job = db.execute(select(WhatsappJob).where(WhatsappJob.conversa_id == c.id)).scalar_one()
    job.status = "concluido"  # o worker escreveu a abordagem; ela ficou esperando o gateway
    aut = servico.autorizacao_ativa(db, n2.id, c.contato_id, quando)
    out = servico._nova_saida(db, n2, c, aut, "oi", "ia", True)
    out.agendado_para = quando
    db.commit()
    return c, job, out


def test_abordagem_presa_em_chip_travado_vai_para_outro_numero(db, cenario, fab):
    """Número recusado pelo WhatsApp não pode segurar as abordagens."""
    _, principal = cenario
    n2 = _segundo_numero(db)
    fila.redistribuir(db, SEG)
    c, job, out = _abordagem_presa_no_chip(db, fab, n2, 420)
    n2.estado = "reconectando"
    db.commit()
    assert fila.liberar_presos(db, SEG + timedelta(minutes=5)) == []  # queda curta: espera a conexão voltar
    assert fila.liberar_presos(db, SEG + timedelta(minutes=20), aleatorio=MEIO) == [c.id]
    db.commit()
    db.refresh(out), db.refresh(job), db.refresh(c)
    assert out.status == "cancelado" and out.erro == "numero_parado"
    assert job.status == "pendente" and job.conta_id == principal.id and c.conta_id == principal.id
    assert db.get(WhatsappAutorizacao, int(job.chave_idempotencia.split(":")[1])).conta_id == principal.id
    # enquanto não reconectar, o chip travado não recebe lead novo; reconectou, volta para a fila
    r = fila.agendar(db, [_lead(fab, db, 430 + i).id for i in range(3)], "operador", SEG + timedelta(minutes=30))
    db.commit()
    assert {x["conta_id"] for x in r} == {principal.id}
    n2.estado = "conectado"
    db.commit()
    r = fila.agendar(db, [_lead(fab, db, 440 + i).id for i in range(4)], "operador", SEG + timedelta(minutes=31))
    assert n2.id in {x["conta_id"] for x in r}


def test_lead_que_ja_respondeu_nao_e_liberado_do_chip(db, cenario, fab):
    from api.persistence.whatsapp_models import WhatsappMensagem
    _, principal = cenario
    n2 = _segundo_numero(db)
    c, job, out = _abordagem_presa_no_chip(db, fab, n2, 450)
    db.add(WhatsappMensagem(conta_id=n2.id, conversa_id=c.id, contato_id=c.contato_id, direcao="entrada", autoria="cliente", texto="oi"))
    n2.estado = "reconectando"
    db.commit()
    assert fila.liberar_presos(db, SEG + timedelta(minutes=20)) == []
    db.refresh(out)
    assert out.status == "aguardando_envio"
