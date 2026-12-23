"""Mensagens temporárias: duração ligada em cada conversa

Revision ID: 0017
Revises: 0016

Aditiva. O gateway grava a duração quando o cliente (ou você) liga/desliga as mensagens temporárias, e as respostas
saem com a mesma duração, como faria o app do WhatsApp.
"""
from alembic import op

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE whatsapp_conversations ADD COLUMN efemero_seg INTEGER")


def downgrade() -> None:
    op.execute("ALTER TABLE whatsapp_conversations DROP COLUMN efemero_seg")
