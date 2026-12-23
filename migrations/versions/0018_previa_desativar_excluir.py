"""Prévias: desativar (tirar do ar, com volta) e excluir do painel

Revision ID: 0018
Revises: 0017

Aditiva. `fora_do_ar_em`: a prévia saiu do site publicado mas continua na lista e pode ser reativada (o status,
enviada ou aprovada, não muda). `excluida_em`: some do painel; a linha fica no banco para o histórico e a auditoria.
"""
from alembic import op

revision = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE site_previas ADD COLUMN fora_do_ar_em TIMESTAMPTZ")
    op.execute("ALTER TABLE site_previas ADD COLUMN excluida_em TIMESTAMPTZ")


def downgrade() -> None:
    op.execute("ALTER TABLE site_previas DROP COLUMN excluida_em")
    op.execute("ALTER TABLE site_previas DROP COLUMN fora_do_ar_em")
