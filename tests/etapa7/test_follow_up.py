"""Follow-up: um lembrete para quem conversou e sumiu; esgotado, a conversa é encerrada."""

from __future__ import annotations

import copy
import json
from datetime import timedelta

from sqlalchemy import select

from api.persistence.whatsapp_models import WhatsappConversa, WhatsappJob, WhatsappMensagem
from etapa7_whatsapp.follow_up import agendar_follow_ups
from etapa7_whatsapp.politica import politica_ativa, publicar_politica
from tests.etapa7.test_whatsapp import (  # noqa: F401
    SEG, LlmFalso, _pergunta, autorizar, cenario, evento, ingerir, rodar_job, saidas, sf,
)

DIA = timedelta(hours=24)


def _enviar_tudo(db, quando):
    """Simula o gateway: marca outbox e mensagens como enviadas e atualiza a conversa."""
    for o in saidas(db, "aguardando_envio"):
        o.status, o.enviado_em = "aceita", quando
        db.get(WhatsappMensagem, o.mensagem_id).estado_transporte = "aceita"
        db.get(WhatsappConversa, o.conversa_id).ultima_enviada_em = quando
    db.commit()


def _conversa_em_que_o_cliente_sumiu(db, sf, empresa, conta):
    """Primeiro contato -> cliente responde -> nós respondemos -> silêncio."""
    _, conversa, _ = autorizar(db, empresa)
    rodar_job(sf, LlmFalso(_pergunta("Oi, boa tarde! Tudo certo? É da Alfa Contabil?")))
    _enviar_tudo(db, SEG)
    evento(db, conta, "Sim, é daqui", msg_id="IN1")
    ingerir(sf, SEG + timedelta(minutes=5))
    rodar_job(sf, LlmFalso({"acao": "perguntar", "texto": "Vocês atendem quais serviços aí?"}), SEG + timedelta(minutes=6))
    _enviar_tudo(db, SEG + timedelta(minutes=8))
    return conversa


def _agendar(sf, quando):
    with sf() as s:
        r = agendar_follow_ups(s, quando)
        s.commit()
        return r


def _jobs_follow_up(db):
    db.expire_all()
    return db.execute(select(WhatsappJob).where(WhatsappJob.tipo == "follow_up")).scalars().all()


def test_lembrete_depois_de_um_dia_com_a_tarefa_de_follow_up(db, cenario, sf):
    empresa, conta = cenario
    conversa = _conversa_em_que_o_cliente_sumiu(db, sf, empresa, conta)
    ultimo = SEG + timedelta(minutes=8)
    assert _agendar(sf, ultimo + DIA - timedelta(minutes=1))["agendados"] == 0  # ainda não fez um dia
    assert _agendar(sf, ultimo + DIA)["agendados"] == 1
    assert _agendar(sf, ultimo + DIA)["agendados"] == 0  # idempotente: o job já existe
    llm = LlmFalso({"acao": "responder", "texto": "Oi! Conseguiu ver? Se não fizer sentido agora, sem problema."})
    assert rodar_job(sf, llm, ultimo + DIA) == "outbox_responder"
    assert json.loads(llm.ultimas[1]["content"])["tarefa"].startswith("FOLLOW-UP")
    db.expire_all()
    assert db.get(WhatsappConversa, conversa.id).estado_comercial["follow_ups"] == 1


def test_quem_nunca_respondeu_a_abordagem_nao_recebe_follow_up(db, cenario, sf):
    empresa, _ = cenario
    autorizar(db, empresa)
    rodar_job(sf, LlmFalso(_pergunta()))
    _enviar_tudo(db, SEG)
    assert _agendar(sf, SEG + 3 * DIA) == {"agendados": 0, "encerradas": 0}


def test_cliente_que_respondeu_nao_recebe_lembrete(db, cenario, sf):
    empresa, conta = cenario
    conversa = _conversa_em_que_o_cliente_sumiu(db, sf, empresa, conta)
    db.get(WhatsappConversa, conversa.id).ultima_recebida_em = SEG + 2 * DIA  # respondeu depois da nossa última
    db.commit()
    assert _agendar(sf, SEG + 3 * DIA)["agendados"] == 0


def test_esgotado_o_lembrete_encerra_um_dia_depois_dele(db, cenario, sf):
    empresa, conta = cenario
    conversa = _conversa_em_que_o_cliente_sumiu(db, sf, empresa, conta)
    t = SEG + timedelta(minutes=8) + DIA
    _agendar(sf, t)
    rodar_job(sf, LlmFalso({"acao": "responder", "texto": "Oi! Conseguiu ver?"}), t)
    _enviar_tudo(db, t + timedelta(minutes=1))  # o lembrete saiu
    assert _agendar(sf, t + DIA)["encerradas"] == 0  # ainda não passou um dia inteiro desde o lembrete
    assert _agendar(sf, t + timedelta(minutes=1) + DIA) == {"agendados": 0, "encerradas": 1}
    db.expire_all()
    c = db.get(WhatsappConversa, conversa.id)
    assert (c.controle, c.estagio, c.motivo_escalada) == ("encerrada", "perdida", "sem_resposta_apos_follow_up")


def test_se_o_cliente_escreve_antes_do_lembrete_rodar_vira_resposta_normal(db, cenario, sf):
    empresa, conta = cenario
    _conversa_em_que_o_cliente_sumiu(db, sf, empresa, conta)
    t = SEG + timedelta(minutes=8) + DIA
    _agendar(sf, t)
    evento(db, conta, "Desculpa a demora, pode mandar", msg_id="IN2")
    ingerir(sf, t)
    llm = LlmFalso({"acao": "responder", "texto": "Claro!"})
    rodar_job(sf, llm, t + timedelta(minutes=1))
    tarefa = json.loads(llm.ultimas[1]["content"])["tarefa"]
    assert not tarefa.startswith("FOLLOW-UP")


def test_desligado_na_politica_nao_agenda(db, cenario, sf):
    empresa, conta = cenario
    _conversa_em_que_o_cliente_sumiu(db, sf, empresa, conta)
    cfg = copy.deepcopy(politica_ativa(db).config)
    cfg["follow_up"] = {"ativo": False}
    publicar_politica(db, cfg, "teste")
    db.commit()
    assert _agendar(sf, SEG + 3 * DIA) == {"agendados": 0, "encerradas": 0}


def _politica_follow_up(db, **chaves):
    cfg = copy.deepcopy(politica_ativa(db).config)
    cfg["follow_up"] = {"ativo": True, "horas": 24, "max": 1, "encerrar_apos_horas": 24, "so_quem_respondeu": True, **chaves}
    publicar_politica(db, cfg, "teste")
    db.commit()


def test_lembrete_so_para_conversas_novas_e_quem_viu_previa_ou_preco(db, cenario, sf):
    """Lembretes só para conversas novas que já viram a prévia ou o preço."""
    empresa, conta = cenario
    conversa = _conversa_em_que_o_cliente_sumiu(db, sf, empresa, conta)
    quando = SEG + timedelta(minutes=8) + DIA
    _politica_follow_up(db, a_partir_de=(conversa.criado_em + timedelta(days=1)).isoformat())
    assert _agendar(sf, quando)["agendados"] == 0  # conversa antiga: sem lembrete
    _politica_follow_up(db, so_apos_previa_ou_preco=True)
    assert _agendar(sf, quando)["agendados"] == 0  # ainda não viu prévia nem preço
    db.expire_all()
    c = db.get(WhatsappConversa, conversa.id)
    c.estado_comercial = {**(c.estado_comercial or {}), "previa": "enviada"}
    db.commit()
    assert _agendar(sf, quando)["agendados"] == 1


def test_cliente_que_volta_atras_depois_do_nao_reabre_a_conversa(db, cenario, sf):
    """O cliente recusa, o bot encerra e o cliente volta atrás: a conversa precisa reabrir."""
    empresa, conta = cenario
    conversa = _conversa_em_que_o_cliente_sumiu(db, sf, empresa, conta)
    evento(db, conta, "Nao", msg_id="IN2")
    ingerir(sf, SEG + timedelta(minutes=9))
    rodar_job(sf, LlmFalso({"acao": "encerrar", "motivo_encerramento": "sem_interesse", "texto": "Sem problema, tudo de bom."}),
              SEG + timedelta(minutes=10))
    db.expire_all()
    assert db.get(WhatsappConversa, conversa.id).controle == "encerrada"
    evento(db, conta, "Obrigado", msg_id="IN3")  # só agradecimento: continua encerrada
    ingerir(sf, SEG + timedelta(minutes=11))
    db.expire_all()
    assert db.get(WhatsappConversa, conversa.id).controle == "encerrada"
    evento(db, conta, "Pensando bem, pode mandar", msg_id="IN4")
    ingerir(sf, SEG + timedelta(minutes=12))
    db.expire_all()
    c = db.get(WhatsappConversa, conversa.id)
    assert c.controle == "automatizada" and c.estagio == "qualificacao" and "encerrada_por" not in c.estado_comercial
    assert db.execute(select(WhatsappJob).where(WhatsappJob.conversa_id == c.id, WhatsappJob.tipo == "processar_entrada",
                                                WhatsappJob.status == "pendente")).first() is not None


def test_apresentacao_cancelada_em_transito_nao_conta_como_ja_apresentou(db, cenario, sf):
    """A apresentação estava "em envio" quando o cliente escreveu; o gateway cancelou os balões
    e a nova apresentação era barrada como reapresentação, mandando a conversa para humano."""
    empresa, conta = cenario
    _, conversa, _ = autorizar(db, empresa)
    rodar_job(sf, LlmFalso(_pergunta("Oi, bom dia! Tudo certo? É da Alfa Contabil?")))
    _enviar_tudo(db, SEG)
    evento(db, conta, "Tudo certo e por aí?", msg_id="T1")
    ingerir(sf, SEG + timedelta(minutes=5))
    apresentacao = {"acao": "perguntar", "texto": "Sou da equipe WebExemplo, a gente cria sites.\n\nProcurei vocês no Google e não "
                                                  "encontrei um site próprio.\n\nGostaria de uma prévia do site de vocês?"}
    rodar_job(sf, LlmFalso(apresentacao), SEG + timedelta(minutes=6))
    for m in db.execute(select(WhatsappMensagem).where(WhatsappMensagem.conversa_id == conversa.id,
                                                       WhatsappMensagem.estado_transporte == "aguardando_envio")).scalars():
        m.estado_transporte = "envio_em_andamento"  # o gateway pegou para digitar
    db.commit()
    evento(db, conta, "Sim, é da contabilidade", msg_id="T2")
    ingerir(sf, SEG + timedelta(minutes=7))
    resultado = rodar_job(sf, LlmFalso(apresentacao), SEG + timedelta(minutes=8))
    assert "escalado" not in resultado
    db.expire_all()
    assert db.get(WhatsappConversa, conversa.id).controle == "automatizada"


def test_abordagem_recusada_na_queda_do_chip_ganha_uma_nova_tentativa(db, cenario, sf):
    """O WhatsApp recusou o primeiro contato no instante em que a sessão caiu; a conversa ficou
    parada sem tarefa. Agora ganha UMA nova tentativa; "número sem WhatsApp" continua sem tentar de novo."""
    from api.persistence.whatsapp_models import WhatsappConta, WhatsappOutbox
    from etapa7_whatsapp import servico
    empresa, conta = cenario
    _, conversa, _ = autorizar(db, empresa)
    rodar_job(sf, LlmFalso(_pergunta("Oi, boa tarde! Tudo certo? É da Alfa Contabil?")))
    c = db.get(WhatsappConta, conta.id)
    c.estado, c.automacao_habilitada = "conectado", True

    def falhar(erro=None):
        for o in db.execute(select(WhatsappOutbox).where(WhatsappOutbox.conversa_id == conversa.id)).scalars():
            o.status, o.erro = "falhou", erro
        for m in db.execute(select(WhatsappMensagem).where(WhatsappMensagem.conversa_id == conversa.id)).scalars():
            m.estado_transporte = "falhou"
        for j in db.execute(select(WhatsappJob).where(WhatsappJob.conversa_id == conversa.id)).scalars():
            j.status = "concluido"
        db.commit()

    falhar()
    with sf() as s:
        assert servico.repor_falhas_de_envio(s, SEG) == 1
        s.commit()
    assert any(j.status == "pendente" and j.tipo == "primeiro_contato"
               for j in db.execute(select(WhatsappJob).where(WhatsappJob.conversa_id == conversa.id)).scalars())
    falhar()  # falhou de novo: não insiste
    with sf() as s:
        assert servico.repor_falhas_de_envio(s, SEG) == 0
    falhar("numero_sem_whatsapp")
    db.expire_all()
    cv = db.get(WhatsappConversa, conversa.id)
    cv.estado_comercial = {**(cv.estado_comercial or {}), "repostas_apos_falha": 0}
    db.commit()
    with sf() as s:
        assert servico.repor_falhas_de_envio(s, SEG) == 0  # sem WhatsApp: não tenta de novo
