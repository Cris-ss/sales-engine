"""Prévias: referência de design achada na web na hora de gerar

Revision ID: 0019
Revises: 0018

Aditiva. `referencia_url` / `referencia_nome`: o design (Figma Community, Dribbble, Behance...) em que a prévia se
inspirou, quando `previa.referencias_web` está ligado. Serve para mostrar no painel e para não repetir a mesma
referência em duas prévias.
"""
from alembic import op

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE site_previas ADD COLUMN referencia_url VARCHAR(500)")
    op.execute("ALTER TABLE site_previas ADD COLUMN referencia_nome VARCHAR(200)")


def downgrade() -> None:
    op.execute("ALTER TABLE site_previas DROP COLUMN referencia_nome")
    op.execute("ALTER TABLE site_previas DROP COLUMN referencia_url")
