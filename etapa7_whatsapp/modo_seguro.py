"""Modo seguro: o WhatsApp pediu para desacelerar? O número para de abordar leads novos (respostas a clientes continuam).

O gateway grava cada aviso (`whatsapp_pediu_calma`, em services/whatsapp-gateway/src/modoSeguro.ts). Cada aviso segura as
abordagens por 15 min; no 3º seguido, ou numa restrição explícita da conta, elas param até o operador liberar. "Seguidos" =
sem nenhuma abordagem entregue entre eles. Nada fica gravado como estado: é sempre calculado da auditoria e dos envios.
O gateway repete a mesma conta em SQL; mudou aqui, mude lá.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from api.persistence.whatsapp_models import WhatsappAuditoria, WhatsappOutbox

AVISO, LIBERADO = "whatsapp_pediu_calma", "modo_seguro_liberado"
AVISOS_PARA_PARAR = 3
ESPERA = timedelta(minutes=15)


@dataclass
class EstadoSeguro:
    avisos: int = 0
    parado: bool = False
    ate: datetime | None = None  # fim da espera do último aviso (sem sentido quando `parado`)

    def segurando(self, agora: datetime) -> bool:
        return self.parado or (self.ate is not None and agora < self.ate)


def estado(session: Session, conta_id: int) -> EstadoSeguro:
    entregue = session.execute(select(func.max(WhatsappOutbox.enviado_em)).where(
        WhatsappOutbox.conta_id == conta_id, WhatsappOutbox.primeiro_contato.is_(True),
        WhatsappOutbox.status.in_(("entregue", "lida")))).scalar_one()
    liberado = session.execute(select(func.max(WhatsappAuditoria.criado_em)).where(
        WhatsappAuditoria.conta_id == conta_id, WhatsappAuditoria.acao == LIBERADO)).scalar_one()
    filtro = [WhatsappAuditoria.conta_id == conta_id, WhatsappAuditoria.acao == AVISO]
    filtro += [WhatsappAuditoria.criado_em > t for t in (entregue, liberado) if t is not None]
    avisos = session.execute(select(WhatsappAuditoria).where(*filtro).order_by(WhatsappAuditoria.criado_em)).scalars().all()
    if not avisos:
        return EstadoSeguro()
    parado = len(avisos) >= AVISOS_PARA_PARAR or any((a.detalhes or {}).get("restrito") for a in avisos)
    return EstadoSeguro(len(avisos), parado, avisos[-1].criado_em + ESPERA)
