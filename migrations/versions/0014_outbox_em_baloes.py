"""Resposta em balões: grupo e parte na outbox

Revision ID: 0014
Revises: 0013

Aditiva: duas colunas anuláveis e um índice. Linhas existentes ficam com NULL (= um balão só).
"""
from alembic import op

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE whatsapp_outbox ADD COLUMN grupo INTEGER, ADD COLUMN parte INTEGER")
    op.execute("CREATE INDEX ix_wa_outbox_grupo ON whatsapp_outbox (grupo, parte)")


def downgrade() -> None:
    op.execute("DROP INDEX ix_wa_outbox_grupo")
    op.execute("ALTER TABLE whatsapp_outbox DROP COLUMN parte, DROP COLUMN grupo")
