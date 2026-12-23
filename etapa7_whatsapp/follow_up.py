"""Follow-up: retoma quem conversou e sumiu. Roda a cada ciclo do worker (barato: só consulta e agenda).

Regras (política, chave `follow_up`; ausente = padrão abaixo):
- só conversa automatizada, com autorização ativa, sem supressão e sem trabalho/sugestão pendente;
- a última mensagem é NOSSA e o cliente não respondeu há `horas`;
- por padrão só quem já respondeu alguma vez (`so_quem_respondeu`): quem ignorou a abordagem não é insistido;
- no máximo `max` lembretes; esgotados e passadas mais `encerrar_apos_horas` sem resposta, a conversa é encerrada;
- `a_partir_de` (ISO com fuso): só conversas criadas a partir daí; `so_apos_previa_ou_preco`: só quem já viu a prévia ou o preço.
O texto é gerado pelo worker (job `follow_up`), com as mesmas validações de qualquer resposta.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from api.persistence.whatsapp_models import WhatsappConversa, WhatsappJob
from etapa7_whatsapp import servico
from etapa7_whatsapp.guards import autorizacao_ativa, suprimido
from etapa7_whatsapp.politica import politica_ativa

PADRAO = {"ativo": True, "horas": 24, "max": 1, "encerrar_apos_horas": 24, "so_quem_respondeu": True}


def config_follow_up(config: dict) -> dict:
    return {**PADRAO, **(config.get("follow_up") or {})}


def agendar_follow_ups(session: Session, agora: datetime) -> dict:
    """Cria jobs de follow-up vencidos e encerra conversas sem resposta. Devolve contagens (para log e testes)."""
    cfg = config_follow_up(politica_ativa(session).config)
    feitos = {"agendados": 0, "encerradas": 0}
    if not cfg["ativo"]:
        return feitos
    conversas = session.execute(
        select(WhatsappConversa).where(
            WhatsappConversa.controle == "automatizada", WhatsappConversa.ultima_enviada_em.is_not(None),
            WhatsappConversa.ultima_enviada_em <= agora - timedelta(hours=cfg["horas"]),
        ).with_for_update(skip_locked=True)
    ).scalars().all()
    a_partir_de = datetime.fromisoformat(cfg["a_partir_de"]) if cfg.get("a_partir_de") else None
    for c in conversas:
        if a_partir_de is not None and c.criado_em < a_partir_de:
            continue  # conversa anterior à religação dos lembretes: não recebe lembrete (decisão do operador)
        if cfg.get("so_apos_previa_ou_preco") and not ((c.estado_comercial or {}).get("previa") == "enviada"
                                                       or c.estagio in ("proposta", "negociacao")):
            continue  # só quem já viu a prévia ou o preço
        if c.ultima_recebida_em is not None and c.ultima_recebida_em > c.ultima_enviada_em:
            continue  # o cliente respondeu: a vez é nossa (job normal de resposta)
        if cfg["so_quem_respondeu"] and c.ultima_recebida_em is None:
            continue
        if suprimido(session, c.conta_id, c.contato_id) or autorizacao_ativa(session, c.conta_id, c.contato_id, agora) is None:
            continue
        trabalho = servico.estado_do_trabalho(session, c)
        if trabalho["pendente"] or trabalho["sugestao"]:
            continue
        feitos_ate_agora = int((c.estado_comercial or {}).get("follow_ups", 0))
        if feitos_ate_agora < cfg["max"]:
            session.execute(pg_insert(WhatsappJob).values(
                tipo="follow_up", conta_id=c.conta_id, conversa_id=c.id, chave_idempotencia=f"follow:{c.id}:{feitos_ate_agora + 1}",
                status="pendente", primeira_entrada_em=agora, proxima_execucao_em=agora,
            ).on_conflict_do_nothing(index_elements=["chave_idempotencia"]))
            feitos["agendados"] += 1
        # Lembretes esgotados: o último deles atualizou `ultima_enviada_em`; espera mais `encerrar_apos_horas` a partir dele.
        elif c.ultima_enviada_em <= agora - timedelta(hours=cfg["encerrar_apos_horas"]):
            c.controle, c.estagio, c.motivo_escalada, c.versao = "encerrada", "perdida", "sem_resposta_apos_follow_up", c.versao + 1
            c.estado_comercial = {**(c.estado_comercial or {}), "encerrada_por": "follow_up"}  # reabre se o cliente voltar
            servico.auditar(session, c.conta_id, "worker", "encerrada_sem_resposta", "conversa", c.id, {"follow_ups": feitos_ate_agora})
            feitos["encerradas"] += 1
    session.flush()
    return feitos
