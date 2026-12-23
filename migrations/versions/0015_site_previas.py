"""Prévias de site (geradas pelo Claude Code, aprovadas pelo operador)

Revision ID: 0015
Revises: 0014

Aditiva: uma tabela nova.
"""
from alembic import op

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE site_previas (
            id SERIAL PRIMARY KEY,
            conversa_id INTEGER NOT NULL REFERENCES whatsapp_conversations(id) ON DELETE CASCADE,
            empresa_id INTEGER REFERENCES empresas(id) ON DELETE SET NULL,
            status VARCHAR(12) NOT NULL DEFAULT 'pendente',
            briefing TEXT NOT NULL,
            instrucoes_operador TEXT,
            html TEXT,
            url VARCHAR(300),
            erro TEXT,
            tentativas INTEGER NOT NULL DEFAULT 0,
            lease_ate TIMESTAMPTZ,
            enviar_apos TIMESTAMPTZ,
            criado_em TIMESTAMPTZ NOT NULL DEFAULT now(),
            gerada_em TIMESTAMPTZ,
            aprovada_em TIMESTAMPTZ,
            enviada_em TIMESTAMPTZ,
            CONSTRAINT ck_site_previa_status CHECK (status IN ('pendente','gerando','pronta','aprovada','enviada','descartada','erro'))
        )
    """)
    op.execute("CREATE INDEX ix_site_previa_status ON site_previas (status)")


def downgrade() -> None:
    op.execute("DROP TABLE site_previas")
