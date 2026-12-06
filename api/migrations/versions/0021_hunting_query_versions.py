"""hunting query versions

Assistant authoring increment 7.2: saved hunting queries (app/hunting/saved.py), served as tools beside saved data
queries. App-only, not one of the workflow engine's migrations.

Revision ID: 0021
Revises: 0020
Create Date: 2026-12-06 23:30:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision: str = '0021'
down_revision: str | None = '0020'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        'hunting_query_versions',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('name', sa.String(length=63), nullable=False),
        sa.Column('version', sa.Integer(), nullable=False),
        sa.Column('document', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'),
                  nullable=False),
        sa.Column('author', sa.String(length=100), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.PrimaryKeyConstraint('id', name='pk_hunting_query_versions'),
        sa.UniqueConstraint('name', 'version', name='uq_hunting_query_versions_name_version'),
    )
    op.create_index('ix_hunting_query_versions_name', 'hunting_query_versions', ['name'])


def downgrade() -> None:
    op.drop_index('ix_hunting_query_versions_name', table_name='hunting_query_versions')
    op.drop_table('hunting_query_versions')
