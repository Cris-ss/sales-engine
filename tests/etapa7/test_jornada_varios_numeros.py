"""Jornada completa com DOIS números de WhatsApp, todas as peças juntas (IA falsa; gateway simulado POR NÚMERO, com as
mesmas checagens do envio real): fila distribuindo, abordagens em paralelo, resposta no número certo, aceite com Pix
pelo número da conversa e aviso pelo principal, bloqueio valendo para todos, número desconhecido e pausa geral."""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select

from api.persistence.whatsapp_models import (
    AceiteComercial, WhatsappConta, WhatsappConversa, WhatsappMensagem, WhatsappNotificacaoOperador, WhatsappOutbox,
)
from db.models import LeadScore
from etapa7_whatsapp import fila, servico
from etapa7_whatsapp.guards import avaliar_outbox, suprimido
from tests.etapa7.test_jornada_completa import _com_pix
from tests.etapa7.test_whatsapp import SEG, LlmFalso, cenario, evento, ingerir, rodar_job, sf  # noqa: F401

MIN = timedelta(minutes=1)
TEL_A, TEL_B, TEL_X = "41991110101", "41991110102", "41991110199"


def _jid(tel):
    return f"55{tel}@s.whatsapp.net"


def _lead(db, fab, nome, tel, score):
    e = fab.empresa(nome, tel1=tel, validacao=False)
    e.fonte = "csv"
    db.add(LeadScore(empresa_id=e.id, score=score, modelo_usado="csv", prompt_versao="csv-v1"))
    db.commit()
    return e


def gateway_do_numero(sf, conta_id, agora) -> list[str]:
    """Como o gateway de UM número: só a fila dele, em ordem (balão depois do anterior), revalidando cada envio."""
    enviados = []
    with sf() as s:
        while True:
            prontas = s.execute(
                select(WhatsappOutbox).where(WhatsappOutbox.conta_id == conta_id, WhatsappOutbox.status == "aguardando_envio",
                                             WhatsappOutbox.agendado_para <= agora)
                .order_by(WhatsappOutbox.agendado_para, WhatsappOutbox.id)
            ).scalars().all()
            prontas = [o for o in prontas if o.grupo is None or not any(
                p.grupo == o.grupo and p.parte < o.parte and p.status == "aguardando_envio" for p in prontas)]
            if not prontas:
                break
            o = prontas[0]
            v = avaliar_outbox(s, o, agora)
            msg = s.get(WhatsappMensagem, o.mensagem_id)
            if v.acao == "enviar":
                o.status, o.enviado_em, o.provider_msg_id = "aceita", agora, f"GW{o.id}"
                msg.estado_transporte, msg.provider_msg_id = "aceita", f"GW{o.id}"
                s.get(WhatsappConversa, o.conversa_id).ultima_enviada_em = agora
                enviados.append(o.texto)
            elif v.acao == "cancelar":
                o.status, o.erro = "cancelado", v.motivo
                msg.estado_transporte = "cancelado"
            else:
                break
            s.commit()
    return enviados


def _conversa_de(db, tel):
    db.expire_all()
    contato_id = servico._contato_por_telefone(db, servico.normalizar_telefone_e164(tel)).id
    return db.execute(select(WhatsappConversa).where(WhatsappConversa.contato_id == contato_id)).scalar_one()


def test_jornada_com_dois_numeros_do_agendamento_ao_aceite(db, cenario, fab, sf):
    _, principal = cenario
    _com_pix(db)
    chip = servico.criar_numero(db, "Chip 2")
    chip.numero, chip.estado = "5541999990002", "conectado"  # QR lido: o chip já tem número
    db.commit()
    a = _lead(db, fab, "Advocacia A", TEL_A, 90)
    b = _lead(db, fab, "Advocacia B", TEL_B, 80)

    # 1) Fila: um lead para cada número, os dois já no início (em paralelo)
    r = fila.agendar(db, [a.id, b.id], "operador", SEG, aleatorio=lambda: 0.5)
    db.commit()
    assert [x["conta_id"] for x in r] == [principal.id, chip.id] and r[0]["quando"] == r[1]["quando"] == SEG

    # 2) Worker: gera as duas abordagens AO MESMO TEMPO (o intervalo é por número, não global)
    for _ in range(2):
        assert rodar_job(sf, LlmFalso({"acao": "perguntar", "texto": "Oi, bom dia! Tudo certo? É da Advocacia?"}), SEG) == "outbox_perguntar"
    # 3) Cada número envia a sua, no mesmo minuto
    assert gateway_do_numero(sf, principal.id, SEG + MIN) == ["Oi, bom dia! Tudo certo? É da Advocacia?"]
    assert gateway_do_numero(sf, chip.id, SEG + MIN) == ["Oi, bom dia! Tudo certo? É da Advocacia?"]

    # 4) B responde ao Chip 2: a resposta sai pelo Chip 2
    t = SEG + 10 * MIN
    evento(db, chip, "Sim, é aqui. Quanto custa um site?", jid=_jid(TEL_B), msg_id="B1")
    ingerir(sf, t)
    proposta = {"acao": "propor", "pacote": "site", "extras": [], "texto": "O site institucional sai por R$ 3.000."}
    assert rodar_job(sf, LlmFalso(proposta), t) == "outbox_propor"
    assert gateway_do_numero(sf, principal.id, t + MIN) == []  # nada sai pelo número errado
    assert gateway_do_numero(sf, chip.id, t + MIN) == ["O site institucional sai por R$ 3.000."]

    # 5) B fecha: Pix sai pelo Chip 2 e o aviso de aceite vai pelo PRINCIPAL (seu número)
    t += 10 * MIN
    evento(db, chip, "Fechado, pode seguir", jid=_jid(TEL_B), msg_id="B2")
    ingerir(sf, t)
    assert rodar_job(sf, LlmFalso({"acao": "registrar_aceite", "texto": "Combinado! Vou passar para a equipe."}), t) == "outbox_registrar_aceite"
    enviados = gateway_do_numero(sf, chip.id, t + MIN)
    assert enviados[0] == "Combinado! Vou passar para a equipe." and any("e2dc5a7f-0000-4000-8000-000000000000" in x for x in enviados)
    db.expire_all()
    assert db.execute(select(AceiteComercial)).scalar_one()
    assert db.execute(select(WhatsappNotificacaoOperador.conta_id)).scalar_one() == principal.id
    assert _conversa_de(db, TEL_B).conta_id == chip.id and _conversa_de(db, TEL_A).conta_id == principal.id


def test_bloqueio_num_numero_impede_abordagem_por_qualquer_outro(db, cenario, fab, sf):
    _, principal = cenario
    chip = servico.criar_numero(db, "Chip 2")
    chip.numero, chip.estado = "5541999990002", "conectado"  # QR lido: o chip já tem número
    db.commit()
    a = _lead(db, fab, "Advocacia A", TEL_A, 90)
    fila.agendar(db, [a.id], "operador", SEG)
    db.commit()
    rodar_job(sf, LlmFalso({"acao": "perguntar", "texto": "Oi, bom dia! É da Advocacia A?"}), SEG)
    gateway_do_numero(sf, principal.id, SEG + MIN)
    evento(db, principal, "Não mande mais mensagem para este número.", jid=_jid(TEL_A), msg_id="A1")
    ingerir(sf, SEG + 5 * MIN)
    assert rodar_job(sf, LlmFalso({"acao": "perguntar", "texto": "x"}), SEG + 5 * MIN) == "suprimido"
    db.expire_all()
    contato_id = _conversa_de(db, TEL_A).contato_id
    assert suprimido(db, chip.id, contato_id)
    # outra ficha com o mesmo número não vai para a fila por nenhum dos números
    copia = _lead(db, fab, "Advocacia A (outra ficha)", TEL_A, 99)
    candidatos, ocultos = fila.selecionar(db)
    assert copia.id not in [c["empresa_id"] for c in candidatos] and ocultos[0]["motivo"] == "suprimido"
    with __import__("pytest").raises(servico.ServicoErro):
        servico.autorizar_lead(db, copia.id, TEL_A, "operador", SEG, conta=chip)


def test_numero_desconhecido_escrevendo_para_o_chip_fica_fora_do_escopo_no_chip(db, cenario, fab, sf):
    _, principal = cenario
    chip = servico.criar_numero(db, "Chip 2")
    db.commit()
    evento(db, chip, "Oi, vi o anúncio", jid=_jid(TEL_X), msg_id="X1")
    ingerir(sf, SEG)
    c = _conversa_de(db, TEL_X)
    assert c.conta_id == chip.id and c.controle == "fora_escopo"
    assert rodar_job(sf, LlmFalso({"acao": "perguntar", "texto": "x"}), SEG) is None  # nada vai para a IA sem a sua aprovação


def test_pausa_geral_cancela_o_pendente_de_todos_os_numeros(db, cenario, fab, sf):
    _, principal = cenario
    chip = servico.criar_numero(db, "Chip 2")
    db.commit()
    a, b = _lead(db, fab, "Advocacia A", TEL_A, 90), _lead(db, fab, "Advocacia B", TEL_B, 80)
    fila.agendar(db, [a.id, b.id], "operador", SEG)
    db.commit()
    for _ in range(2):
        rodar_job(sf, LlmFalso({"acao": "perguntar", "texto": "Oi, bom dia! É da Advocacia?"}), SEG)
    servico.alternar_kill_switch(db, True, "operador", "teste")
    db.commit()
    db.expire_all()
    assert {o.status for o in db.execute(select(WhatsappOutbox)).scalars()} == {"cancelado"}
    assert gateway_do_numero(sf, principal.id, SEG + MIN) == [] and gateway_do_numero(sf, chip.id, SEG + MIN) == []
    assert not any(c.automacao_habilitada for c in db.execute(select(WhatsappConta)).scalars())


def test_resposta_automatica_e_conversa_apagada_no_chip(db, cenario, fab, sf):
    from sqlalchemy.dialects.postgresql import insert as pg_insert
    from api.persistence.whatsapp_models import WhatsappEventoEntrada, WhatsappJob
    _, principal = cenario
    chip = servico.criar_numero(db, "Chip 2")
    db.commit()
    b = _lead(db, fab, "Advocacia B", TEL_B, 80)
    servico.autorizar_lead(db, b.id, TEL_B, "operador", SEG, conta=chip)
    db.commit()
    rodar_job(sf, LlmFalso({"acao": "perguntar", "texto": "Oi, bom dia! É da Advocacia B?"}), SEG)
    gateway_do_numero(sf, chip.id, SEG + MIN)
    # a saudação automática do WhatsApp Business deles não dispara resposta
    evento(db, chip, "*Mensagem automática* Dra. Beltrana agradece seu contato.", jid=_jid(TEL_B), msg_id="AUTO")
    ingerir(sf, SEG + 2 * MIN)
    assert rodar_job(sf, LlmFalso({"acao": "perguntar", "texto": "x"}), SEG + 3 * MIN) is None
    # você apagou a conversa no celular do Chip 2: sai da automação
    db.execute(pg_insert(WhatsappEventoEntrada).values(conta_id=chip.id, tipo="chat_apagado", from_me=True, jid=_jid(TEL_B), origem="dispositivo_proprio"))
    db.commit()
    ingerir(sf, SEG + 4 * MIN)
    c = _conversa_de(db, TEL_B)
    assert servico.autorizacao_ativa(db, chip.id, c.contato_id, SEG + 4 * MIN) is None
    assert db.execute(select(WhatsappJob).where(WhatsappJob.status == "pendente")).first() is None


def test_numero_tirado_das_abordagens_continua_respondendo_quem_ja_conversa_com_ele(db, cenario, fab, sf):
    _, principal = cenario
    chip = servico.criar_numero(db, "Chip 2")
    db.commit()
    b = _lead(db, fab, "Advocacia B", TEL_B, 80)
    servico.autorizar_lead(db, b.id, TEL_B, "operador", SEG, conta=chip)
    db.commit()
    rodar_job(sf, LlmFalso({"acao": "perguntar", "texto": "Oi, bom dia! É da Advocacia B?"}), SEG)
    gateway_do_numero(sf, chip.id, SEG + MIN)
    servico.atualizar_numero(db, chip.id, usar_para_abordagem=False)
    db.commit()
    evento(db, chip, "Sim, é aqui", jid=_jid(TEL_B), msg_id="B1")
    ingerir(sf, SEG + 5 * MIN)
    assert rodar_job(sf, LlmFalso({"acao": "perguntar", "texto": "Sou da WebExemplo. Gostaria de uma prévia?"}), SEG + 5 * MIN) == "outbox_perguntar"
    assert gateway_do_numero(sf, chip.id, SEG + 6 * MIN)  # a resposta sai normalmente pelo Chip 2
