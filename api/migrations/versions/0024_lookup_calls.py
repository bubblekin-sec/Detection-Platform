"""lookup calls

Assistant authoring increment 8: every indicator looked up in an outside service such as VirusTotal
(app/enrichment/calls.py): the audit trail, what VIRUSTOTAL_MAX_CALLS_PER_DAY and _PER_MINUTE count, and the cache.
App-only, not one of the workflow engine's migrations.

Revision ID: 0024
Revises: 0023
Create Date: 2026-12-09 12:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision: str = '0024'
down_revision: str | None = '0023'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        'lookup_calls',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('provider', sa.String(length=20), nullable=False),
        sa.Column('indicator_type', sa.String(length=10), nullable=False),
        sa.Column('indicator', sa.String(length=2048), nullable=False),
        sa.Column('run_id', sa.Integer(), nullable=True),
        sa.Column('step_id', sa.String(length=200), nullable=True),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('started_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('error', sa.Text(), nullable=True),
        sa.Column('result', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=True),
        sa.CheckConstraint(
            "status IN ('running', 'succeeded', 'not_found', 'failed', 'not_sent', 'refused', 'cached')",
            name='ck_lookup_calls_status'),
        sa.PrimaryKeyConstraint('id', name='pk_lookup_calls'),
    )
    op.create_index('ix_lookup_calls_started_at', 'lookup_calls', ['started_at'])
    op.create_index('ix_lookup_calls_indicator', 'lookup_calls', ['provider', 'indicator_type', 'indicator', 'finished_at'])


def downgrade() -> None:
    op.drop_index('ix_lookup_calls_indicator', table_name='lookup_calls')
    op.drop_index('ix_lookup_calls_started_at', table_name='lookup_calls')
    op.drop_table('lookup_calls')
