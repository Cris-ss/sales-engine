"""Nicho sem CNAE (nichos vindos do CSV)

Revision ID: 0013
Revises: 0012

Só relaxa uma restrição: nichos.cnae passa a aceitar NULL. Nenhum dado é alterado.
"""
from alembic import op

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE nichos ALTER COLUMN cnae DROP NOT NULL")


def downgrade() -> None:
    # Falha (de propósito) se já existir nicho sem CNAE: não inventamos um valor.
    op.execute("ALTER TABLE nichos ALTER COLUMN cnae SET NOT NULL")
