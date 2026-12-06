"""data query versions

Assistant authoring increment 6.3: saved data queries, served as tools by app/workflows/saved_queries.py. App-only,
not one of the workflow engine's migrations.

Revision ID: 0019
Revises: 0018
Create Date: 2026-12-06 22:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision: str = '0019'
down_revision: str | None = '0018'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        'data_query_versions',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('name', sa.String(length=63), nullable=False),
        sa.Column('version', sa.Integer(), nullable=False),
        sa.Column('document', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'),
                  nullable=False),
        sa.Column('author', sa.String(length=100), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.PrimaryKeyConstraint('id', name='pk_data_query_versions'),
        sa.UniqueConstraint('name', 'version', name='uq_data_query_versions_name_version'),
    )
    op.create_index('ix_data_query_versions_name', 'data_query_versions', ['name'])


def downgrade() -> None:
    op.drop_index('ix_data_query_versions_name', table_name='data_query_versions')
    op.drop_table('data_query_versions')
