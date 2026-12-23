"""Mensagem automática do WhatsApp Business não é resposta da pessoa; conversa apagada no celular = remover da automação."""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from api.persistence.whatsapp_models import WhatsappConversa, WhatsappEventoEntrada, WhatsappJob, WhatsappMensagem
from etapa7_whatsapp import servico
from etapa7_whatsapp.decisao import resposta_automatica
from etapa7_whatsapp.follow_up import agendar_follow_ups
from tests.etapa7.test_whatsapp import (  # noqa: F401
    JID, SEG, LlmFalso, _gateway_enviou, _pergunta, autorizar, cenario, evento, ingerir, rodar_job, sf,
)

# Exemplos inventados de resposta automática.
AUTOMATICAS = [
    "Olá! 😊 Sou a secretária do escritório Exemplo Advogados. Seja bem-vindo(a)!",
    "‎Escritório Modelo - Serviços jurídicos - Agradece seu contato. Como podemos ajudar?",
    "Dra. Exemplo agradece seu contato. Como podemos ajudar?",
    "Agradecemos sua mensagem. Não estamos disponíveis no momento, mas entraremos em contato assim que possível.",
    "Olá! Você entrou em contato com a Dra. Fulana de Tal. Assim que possível, ela retornará.",
    "Olá, seja bem-vindo(a). Agradeço o seu contato. Retornarei em breve, com a devida atenção.",
    "⚖️ Olá, seja bem-vindo(a) ao nosso escritório! ⚖️ Agradecemos o seu contato.",
    "*Mensagem automática* Dra. Beltrana agradece seu contato. Como podemos ajudar?",
]
HUMANAS = ["Olá\nBom dia! Isso mesmo.\nComo posso te ajudar?", "Em que posso ajudar?", "Boa tarde, é sim", "Sim, com quem falo?",
           "Estou de recesso", "Só segunda", "Mto obrigado", "Manda a ideia e o orçamento",
           # Começa com a fórmula da saudação, mas é a pessoa recusando.
           "Boa tarde!\n\nAgradecemos o contato, porém já temos uma empresa que cuida disso.",
           "Agradecemos o contato, mas não temos interesse no momento."]


@pytest.mark.parametrize("texto", AUTOMATICAS)
def test_reconhece_resposta_automatica(texto):
    assert resposta_automatica(texto)


@pytest.mark.parametrize("texto", HUMANAS)
def test_resposta_humana_nao_e_automatica(texto):
    assert not resposta_automatica(texto)


def _abordado(db, sf, empresa):
    autorizar(db, empresa)
    rodar_job(sf, LlmFalso(_pergunta("Oi, bom dia! Tudo certo? É da Alfa Contabil?")))
    _gateway_enviou(sf)


def test_mensagem_automatica_fica_no_historico_mas_nao_dispara_resposta_nem_lembrete(db, cenario, sf):
    empresa, conta = cenario
    _abordado(db, sf, empresa)
    evento(db, conta, AUTOMATICAS[-1], msg_id="AUTO1")
    ingerir(sf, SEG)
    db.expire_all()
    c = db.execute(select(WhatsappConversa)).scalar_one()
    m = db.execute(select(WhatsappMensagem).where(WhatsappMensagem.direcao == "entrada")).scalar_one()
    assert (m.meta or {}).get("automatica") is True
    assert c.ultima_recebida_em is None
    assert db.execute(select(WhatsappJob).where(WhatsappJob.status == "pendente")).first() is None  # a IA não responde a robô
    # 2 dias depois: quem só mandou mensagem automática NÃO recebe lembrete
    assert agendar_follow_ups(db, SEG + timedelta(days=2))["agendados"] == 0


def test_resposta_humana_depois_da_automatica_e_respondida_normalmente(db, cenario, sf):
    empresa, conta = cenario
    _abordado(db, sf, empresa)
    evento(db, conta, AUTOMATICAS[2], msg_id="AUTO2")
    evento(db, conta, "Boa tarde, é sim", msg_id="HUM1")
    ingerir(sf, SEG)
    llm = LlmFalso({"acao": "perguntar", "texto": "Sou da WebExemplo. Gostaria de uma prévia?"})
    assert rodar_job(sf, llm, SEG + timedelta(minutes=5)) == "outbox_perguntar"
    assert "agradece seu contato" not in llm.ultimas[1]["content"]  # a IA lê só o que a pessoa escreveu


def test_conversa_apagada_no_celular_remove_da_automacao(db, cenario, sf):
    empresa, conta = cenario
    aut, conversa, _ = autorizar(db, empresa)
    db.execute(pg_insert(WhatsappEventoEntrada).values(conta_id=conta.id, tipo="chat_apagado", from_me=True, jid=JID, origem="dispositivo_proprio"))
    db.commit()
    ingerir(sf, SEG)
    db.expire_all()
    assert servico.autorizacao_ativa(db, conta.id, conversa.contato_id, SEG) is None
    assert db.execute(select(WhatsappJob).where(WhatsappJob.status == "pendente")).first() is None  # abordagem cancelada
    assert agendar_follow_ups(db, SEG + timedelta(days=2))["agendados"] == 0


def test_aviso_do_whatsapp_sem_texto_nao_vira_mensagem_nem_resposta(db, cenario, sf):
    """O cliente mudou a duração das mensagens temporárias; cada aviso chegava como
    "[texto]" vazio e a IA respondia sem ninguém ter escrito. Vindo do seu aparelho, ainda tirava a conversa da IA."""
    empresa, conta = cenario
    _abordado(db, sf, empresa)
    evento(db, conta, None, msg_id="EFEM1")
    evento(db, conta, "", msg_id="EFEM2")
    evento(db, conta, None, msg_id="EFEM3", from_me=True, origem="dispositivo_proprio")
    ingerir(sf, SEG)
    db.expire_all()
    c = db.execute(select(WhatsappConversa)).scalar_one()
    assert db.execute(select(WhatsappMensagem).where(WhatsappMensagem.direcao == "entrada")).first() is None
    assert db.execute(select(WhatsappJob).where(WhatsappJob.status == "pendente")).first() is None
    assert c.controle == "automatizada" and c.ultima_recebida_em is None


def test_conversa_so_com_resposta_automatica_nao_aparece_como_parada(db, cenario, sf):
    """O WhatsApp Business do lead respondeu sozinho e a caixa
    de entrada marcava "parada" (cliente sem resposta e nenhuma tarefa). A IA espera a pessoa de propósito: é o estado
    normal de "aguardando o cliente", e o "Retomar IA" não recria resposta para a mensagem automática."""
    from etapa7_whatsapp.bloqueios import bloqueios_da_conversa
    empresa, conta = cenario
    _abordado(db, sf, empresa)
    evento(db, conta, "Agradecemos sua mensagem, logo te responderemos. Para pagamentos nossa chave", msg_id="AUTO9")
    ingerir(sf, SEG)
    db.expire_all()
    c = db.execute(select(WhatsappConversa)).scalar_one()
    b = bloqueios_da_conversa(db, c, SEG)
    assert [x["codigo"] for x in b] == ["aguardando_cliente"] and all(x["nivel"] != "alerta" for x in b)
    assert servico.garantir_trabalho_pendente(db, c, SEG) is None
    evento(db, conta, "Oi, pode falar", msg_id="HUM9")  # a pessoa escreveu: aí sim há resposta a dar
    ingerir(sf, SEG)
    db.expire_all()
    c = db.execute(select(WhatsappConversa)).scalar_one()
    assert db.execute(select(WhatsappJob).where(WhatsappJob.status == "pendente")).first() is not None


def test_numero_sem_whatsapp_nao_aparece_como_parada_nem_e_retentado(db, cenario, sf):
    """O gateway não achou WhatsApp no telefone e a abordagem falhou. A caixa
    mostrava "parada" e o "Retomar IA" recriaria a abordagem, que falharia de novo."""
    from api.persistence.whatsapp_models import WhatsappOutbox
    from etapa7_whatsapp.bloqueios import bloqueios_da_conversa
    empresa, conta = cenario
    autorizar(db, empresa)
    rodar_job(sf, LlmFalso(_pergunta("Oi, bom dia! Tudo certo? É da Alfa Contabil?")))
    with sf() as s:  # o gateway tentou: onWhatsApp disse que o número não existe
        s.query(WhatsappOutbox).update({"status": "falhou", "erro": "numero_sem_whatsapp"})
        s.query(WhatsappMensagem).filter(WhatsappMensagem.direcao == "saida").update({"estado_transporte": "falhou"})
        s.commit()
    db.expire_all()
    c = db.execute(select(WhatsappConversa)).scalar_one()
    b = bloqueios_da_conversa(db, c, SEG)
    assert [x["codigo"] for x in b] == ["numero_sem_whatsapp"] and b[0]["nivel"] == "info"
    assert servico.garantir_trabalho_pendente(db, c, SEG) is None
