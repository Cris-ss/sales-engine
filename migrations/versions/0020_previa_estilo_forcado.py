"""Prévias: estilo escolhido pelo operador no Refazer

Revision ID: 0020
Revises: 0019

Aditiva. `estilo_forcado`: um dos estilos do catálogo (estilos_previa.ESTILOS), ou "web" para buscar uma referência
na web; NULL = automático (política: referencias_web / mistura_catalogo / perfil do cliente).
"""
from alembic import op

revision = "0020"
down_revision = "0019"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE site_previas ADD COLUMN estilo_forcado VARCHAR(40)")


def downgrade() -> None:
    op.execute("ALTER TABLE site_previas DROP COLUMN estilo_forcado")
