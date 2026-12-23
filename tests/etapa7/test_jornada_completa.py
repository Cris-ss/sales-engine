"""Jornadas completas de uma conversa, do lead do CSV ao encerramento, passando por todas as peças juntas.

O "gateway" aqui é simulado, mas cada envio passa pelas MESMAS checagens de segurança do envio real (`avaliar_outbox`),
na ordem em que o gateway pega a fila (balões em ordem). A IA é o LlmFalso: o que se testa é o sistema em volta dela.
"""

from __future__ import annotations

import copy
import json
from datetime import timedelta

from sqlalchemy import select

from api.persistence.whatsapp_models import (
    AceiteComercial, PropostaComercial, WhatsappConversa, WhatsappMensagem, WhatsappNotificacaoOperador, WhatsappOutbox,
)
from db.models import LeadScore
from etapa7_whatsapp import fila, servico
from etapa7_whatsapp.follow_up import agendar_follow_ups
from etapa7_whatsapp.guards import avaliar_outbox
from etapa7_whatsapp.politica import politica_ativa, publicar_politica
from tests.etapa7.test_copiloto import _sug, copiloto  # noqa: F401
from tests.etapa7.test_whatsapp import SEG, LlmFalso, cenario, evento, ingerir, rodar_job, sf  # noqa: F401

PIX = {"chave": "e2dc5a7f-0000-4000-8000-000000000000", "tipo": "chave aleatória", "titular": "Fulano de Tal"}
MIN = timedelta(minutes=1)


# ------------------------------------------------------------------ apoio

def _lead_csv(db, fab):
    e = fab.empresa("Clínica Sorriso", tel1="41991234567", validacao=False)
    e.fonte = "csv"
    e.contexto_manual = "[CSV]\nSite: nenhum encontrado na busca (confirmar na conversa).\n[/CSV]"
    db.add(LeadScore(empresa_id=e.id, score=96, modelo_usado="csv", prompt_versao="csv-v1"))
    db.commit()
    return e


def _com_pix(db):
    cfg = copy.deepcopy(politica_ativa(db).config)
    cfg["pix"] = PIX
    publicar_politica(db, cfg, "teste")
    db.commit()


def gateway_envia(sf, agora) -> list[str]:
    """Como o gateway: pega a fila em ordem (balão só depois do anterior), revalida e 'envia'. Devolve os textos enviados."""
    enviados = []
    with sf() as s:
        while True:
            prontas = s.execute(
                select(WhatsappOutbox).where(WhatsappOutbox.status == "aguardando_envio", WhatsappOutbox.agendado_para <= agora)
                .order_by(WhatsappOutbox.agendado_para, WhatsappOutbox.id)
            ).scalars().all()
            # mesma regra do SELECT do gateway: balão só entra depois que os anteriores do grupo saíram
            prontas = [o for o in prontas if o.grupo is None or not any(
                p.grupo == o.grupo and p.parte < o.parte and p.status in ("aguardando_envio", "envio_em_andamento") for p in prontas)]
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
            else:  # adiar: a fila espera; nesta simulação, paramos aqui
                break
            s.commit()
    return enviados


def _cliente(db, sf, conta, texto, n, quando, tipo="texto"):
    evento(db, conta, texto, msg_id=f"CLI{n}", tipo_msg=tipo)
    ingerir(sf, quando)


def _conversa(db):
    db.expire_all()
    return db.execute(select(WhatsappConversa)).scalar_one()


# ------------------------------------------------------------------ modo automático

def test_jornada_automatica_do_csv_ao_encerramento(db, cenario, fab, sf):
    _, conta = cenario
    _com_pix(db)
    lead = _lead_csv(db, fab)
    t = SEG

    # 1) Fila: o lead é agendado e o primeiro contato sai na hora marcada, num balão, só confirmando o contato.
    [agendado] = fila.agendar(db, [lead.id], "operador", t)
    db.commit()
    assert agendado["quando"] == t
    assert rodar_job(sf, LlmFalso({"acao": "perguntar", "texto": "Oi, bom dia! Tudo certo? É da Clínica Sorriso?"}), t) == "outbox_perguntar"
    assert gateway_envia(sf, t + MIN) == ["Oi, bom dia! Tudo certo? É da Clínica Sorriso?"]

    # 2) O cliente responde; a IA se apresenta em 2 balões (máximo antes do interesse), que saem em ordem.
    t += 5 * MIN
    _cliente(db, sf, conta, "Sim, quem fala?", 1, t)
    dois = "Oi! Sou da equipe WebExemplo, a gente cria sites pra clínicas.\n\nVocês atendem quais especialidades aí?"
    assert rodar_job(sf, LlmFalso({"acao": "perguntar", "texto": dois}), t) == "outbox_perguntar"
    assert gateway_envia(sf, t + MIN) == ["Oi! Sou da equipe WebExemplo, a gente cria sites pra clínicas.", "Vocês atendem quais especialidades aí?"]

    # 3) O cliente responde por ÁUDIO (já transcrito pelo gateway); a IA lê e propõe o site com o preço do sistema.
    t += 5 * MIN
    _cliente(db, sf, conta, "A gente faz clínico geral e implante, não temos site", 2, t, tipo="audio")
    llm = LlmFalso({"acao": "propor", "pacote": "site", "extras": [], "caminho": "site",
                    "texto": "Pelo que você contou, faz sentido ter um site.\n\nO site institucional sai por R$ 3.000."})
    assert rodar_job(sf, llm, t) == "outbox_propor"
    assert json.loads(llm.ultimas[1]["content"])["novas_mensagens_do_cliente"] == ["[áudio transcrito] A gente faz clínico geral e implante, não temos site"]
    assert len(gateway_envia(sf, t + MIN)) == 2
    assert db.execute(select(PropostaComercial.status, PropostaComercial.setup_centavos)).one() == ("enviada", 300_000)

    # 4) Aceite: a resposta da IA e, em seguida, o Pix (template fixo, chave sozinha num balão). Você é avisado.
    t += 5 * MIN
    _cliente(db, sf, conta, "Fechado, pode seguir", 3, t)
    assert rodar_job(sf, LlmFalso({"acao": "registrar_aceite", "texto": "Combinado! Vou passar para a equipe."}), t) == "outbox_registrar_aceite"
    enviados = gateway_envia(sf, t + MIN)
    assert enviados[0] == "Combinado! Vou passar para a equipe."
    assert "R$ 3.000" in enviados[1] and "Fulano de Tal" in enviados[1]
    assert enviados[2] == PIX["chave"] and "comprovante" in enviados[3]
    assert db.execute(select(AceiteComercial)).scalar_one() is not None
    assert db.execute(select(WhatsappNotificacaoOperador.tipo)).scalars().all() == ["aceite"]

    # 5) O cliente manda uma imagem: possível comprovante -> você é avisado; NADA vira pago; a IA pausa.
    t += 10 * MIN
    _cliente(db, sf, conta, None, 4, t, tipo="imagem")
    assert rodar_job(sf, LlmFalso(), t) == "escalado_comprovante"
    assert gateway_envia(sf, t + MIN) == ["Recebi, obrigado! Vou passar pra equipe conferir e já te retorno por aqui."]
    c = _conversa(db)
    assert (c.controle, c.motivo_escalada, c.estagio) == ("humano", "possivel_comprovante", "aceita")
    avisos = db.execute(select(WhatsappNotificacaoOperador.texto).where(WhatsappNotificacaoOperador.tipo == "escalada")).scalars().all()
    assert len(avisos) == 1 and "POSSÍVEL COMPROVANTE" in avisos[0]

    # 6) Você responde pelo celular (a IA segue pausada) e depois manda #bot: a conversa volta para a IA.
    t += 30 * MIN
    evento(db, conta, "Recebido, já confirmei aqui. Obrigado!", msg_id="OP1", from_me=True, origem="dispositivo_proprio")
    ingerir(sf, t)
    db.get(WhatsappConversa, c.id).ultima_enviada_em = t  # o aparelho enviou
    db.commit()
    assert _conversa(db).controle == "humano"
    evento(db, conta, "#bot", msg_id="OP2", from_me=True, origem="dispositivo_proprio")
    ingerir(sf, t + MIN)
    c = _conversa(db)
    assert c.controle == "automatizada" and c.motivo_escalada is None
    assert db.execute(select(WhatsappMensagem).where(WhatsappMensagem.texto == "#bot")).first() is None

    # 7) Silêncio de um dia: um lembrete curto; mais um dia sem resposta: a conversa é encerrada.
    t += timedelta(hours=24)
    with sf() as s:
        assert agendar_follow_ups(s, t)["agendados"] == 1
        s.commit()
    llm = LlmFalso({"acao": "responder", "texto": "Passando só pra lembrar: qualquer dúvida sobre o site, é só chamar."})
    assert rodar_job(sf, llm, t) == "outbox_responder"
    assert json.loads(llm.ultimas[1]["content"])["tarefa"].startswith("FOLLOW-UP")
    assert gateway_envia(sf, t + MIN) == ["Passando só pra lembrar: qualquer dúvida sobre o site, é só chamar."]
    with sf() as s:
        assert agendar_follow_ups(s, t + timedelta(hours=24, minutes=1))["encerradas"] == 1
        s.commit()
    assert _conversa(db).controle == "encerrada"

    # Em toda a jornada, nada saiu fora de ordem e nada ficou preso na fila.
    db.expire_all()
    assert db.execute(select(WhatsappOutbox).where(WhatsappOutbox.status == "aguardando_envio")).first() is None


def test_cliente_que_escreve_no_meio_dos_baloes_cancela_o_resto(db, cenario, fab, sf):
    """Se o cliente manda mensagem enquanto os balões saem, os que faltam são cancelados (a IA responde de novo, com tudo)."""
    _, conta = cenario
    lead = _lead_csv(db, fab)
    fila.agendar(db, [lead.id], "operador", SEG)
    db.commit()
    rodar_job(sf, LlmFalso({"acao": "perguntar", "texto": "Oi! Tudo certo?\n\nÉ da Clínica Sorriso?\n\nPosso te fazer uma pergunta?"}), SEG)
    with sf() as s:  # só o 1º balão saiu
        o = s.execute(select(WhatsappOutbox).order_by(WhatsappOutbox.id)).scalars().first()
        o.status, o.enviado_em = "aceita", SEG
        s.commit()
    _cliente(db, sf, conta, "Oi, sim! Quem é?", 1, SEG + MIN)
    assert gateway_envia(sf, SEG + 2 * MIN) == []  # os 2 balões restantes foram cancelados (conversa mudou)
    db.expire_all()
    status = db.execute(select(WhatsappOutbox.status).order_by(WhatsappOutbox.id)).scalars().all()
    assert status == ["aceita", "cancelado", "cancelado"]


# ------------------------------------------------------------------ modo copiloto

def test_jornada_copiloto_voce_envia_pelo_celular_e_tudo_se_reconcilia(db, copiloto, fab, sf):
    _, conta = copiloto
    _com_pix(db)
    lead = _lead_csv(db, fab)
    t = SEG

    def envia_pelo_celular(n):
        """Você copia cada balão sugerido e envia pelo app: o eco de cada um confirma a sugestão sozinho."""
        for k, sug in enumerate(_sug(db)):
            evento(db, conta, sug.texto, msg_id=f"ECO{n}-{k}", from_me=True, origem="dispositivo_proprio")
            ingerir(sf, t)
        assert _sug(db) == []

    fila.agendar(db, [lead.id], "operador", t)
    db.commit()
    assert rodar_job(sf, LlmFalso({"acao": "perguntar", "texto": "Oi, bom dia! Tudo certo? É da Clínica Sorriso?"}), t) == "sugestao_perguntar"
    envia_pelo_celular(1)

    t += 5 * MIN
    _cliente(db, sf, conta, "Sim, quem fala?", 1, t)
    rodar_job(sf, LlmFalso({"acao": "perguntar", "texto": "Sou da equipe WebExemplo.\n\nVocês atendem quais especialidades?"}), t)
    assert [s.meta["balao"]["parte"] for s in _sug(db)] == [1, 2]
    envia_pelo_celular(2)

    t += 5 * MIN
    _cliente(db, sf, conta, "Clínico geral. Não temos site.", 2, t)
    rodar_job(sf, LlmFalso({"acao": "propor", "pacote": "site", "extras": [], "texto": "O site institucional sai por R$ 3.000."}), t)
    assert db.execute(select(PropostaComercial.status)).scalar_one() == "sugerida"  # ainda não foi enviada
    envia_pelo_celular(3)
    db.expire_all()
    assert db.execute(select(PropostaComercial.status)).scalar_one() == "enviada"

    t += 5 * MIN
    _cliente(db, sf, conta, "Fechado", 3, t)
    assert rodar_job(sf, LlmFalso({"acao": "registrar_aceite", "texto": "Combinado!"}), t) == "sugestao_registrar_aceite"
    textos = [s.texto for s in _sug(db)]
    assert textos[0] == "Combinado!" and textos[2] == PIX["chave"] and len(textos) == 4
    envia_pelo_celular(4)

    db.expire_all()
    assert db.execute(select(WhatsappOutbox)).first() is None  # copiloto: o sistema não enviou nada
    assert db.execute(select(AceiteComercial)).scalar_one() is not None
    enviadas = db.execute(select(WhatsappMensagem.texto).where(WhatsappMensagem.estado_transporte == "enviada_manual")
                          .order_by(WhatsappMensagem.id)).scalars().all()
    assert len(enviadas) == 1 + 2 + 1 + 4  # cada balão virou uma mensagem enviada, nenhum ficou pendente


def test_quem_te_procurou_ate_a_proposta(db, cenario, fab, sf):
    """Número desconhecido escreve -> fica fora do escopo (sem IA) -> você aprova -> IA consultiva -> proposta."""
    _, conta = cenario
    evento(db, conta, "Oi, vi o anúncio. Quanto custa um site?", msg_id="ENT1", jid="5541988887777@s.whatsapp.net")
    ingerir(sf, SEG)
    c = _conversa(db)
    assert c.controle == "fora_escopo"
    assert rodar_job(sf, LlmFalso(), SEG) is None  # nada vai para a IA sem a sua aprovação

    servico.atender_entrada(db, c.id, "Clínica Nova", fab.nicho_c.id, "operador", SEG)
    db.commit()
    # perguntou o valor: a resposta TEM de trazer o preço (o sistema rejeita resposta que desconversa)
    resposta = "Oi! Que bom que chamou. O site institucional sai por R$ 3.000. Vocês já têm algum site hoje?"
    llm = LlmFalso({"acao": "perguntar", "texto": resposta})
    assert rodar_job(sf, llm, SEG + MIN) == "outbox_perguntar"
    assert json.loads(llm.ultimas[1]["content"])["estado_comercial"]["origem"] == "entrada"
    assert gateway_envia(sf, SEG + 2 * MIN) == [resposta]

    evento(db, conta, "Não temos, seria o primeiro", msg_id="ENT2", jid="5541988887777@s.whatsapp.net")
    ingerir(sf, SEG + 5 * MIN)
    assert rodar_job(sf, LlmFalso({"acao": "propor", "pacote": "site", "extras": [], "texto": "O site institucional sai por R$ 3.000."}),
                     SEG + 5 * MIN) == "outbox_propor"
    assert gateway_envia(sf, SEG + 6 * MIN) == ["O site institucional sai por R$ 3.000."]
