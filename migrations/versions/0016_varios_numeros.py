"""Vários números de WhatsApp: apelido, uso nas abordagens e limite por número

Revision ID: 0016
Revises: 0015

Aditiva. O resto já era por conta (sessão, contatos, autorizações, conversas, fila de envio).
`limites` (JSONB, já existente) passa a guardar o que o número sobrescreve da política, ex.: {"novos_contatos_dia": 3}.
"""
from alembic import op

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE whatsapp_accounts ADD COLUMN apelido VARCHAR(60)")
    op.execute("ALTER TABLE whatsapp_accounts ADD COLUMN usar_para_abordagem BOOLEAN NOT NULL DEFAULT true")
    op.execute("UPDATE whatsapp_accounts SET apelido = 'Principal' WHERE id = (SELECT min(id) FROM whatsapp_accounts)")


def downgrade() -> None:
    op.execute("ALTER TABLE whatsapp_accounts DROP COLUMN usar_para_abordagem")
    op.execute("ALTER TABLE whatsapp_accounts DROP COLUMN apelido")
