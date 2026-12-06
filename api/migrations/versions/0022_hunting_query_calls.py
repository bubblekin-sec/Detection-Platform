"""hunting query calls

Assistant authoring increment 7.3: every hunting query sent to a security platform (app/hunting/calls.py), the
audit trail that HUNTING_MAX_CALLS_PER_DAY counts. App-only, not one of the workflow engine's migrations.

Revision ID: 0022
Revises: 0021
Create Date: 2026-12-06 23:59:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = '0022'
down_revision: str | None = '0021'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        'hunting_query_calls',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('platform', sa.String(length=20), nullable=False),
        sa.Column('query_name', sa.String(length=63), nullable=False),
        sa.Column('query_version', sa.Integer(), nullable=False),
        sa.Column('run_id', sa.Integer(), nullable=True),
        sa.Column('step_id', sa.String(length=200), nullable=True),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('started_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('row_count', sa.Integer(), nullable=True),
        sa.Column('error', sa.Text(), nullable=True),
        sa.CheckConstraint("status IN ('running', 'succeeded', 'failed', 'not_sent', 'refused')",
                           name='ck_hunting_query_calls_status'),
        sa.PrimaryKeyConstraint('id', name='pk_hunting_query_calls'),
    )
    op.create_index('ix_hunting_query_calls_started_at', 'hunting_query_calls', ['started_at'])


def downgrade() -> None:
    op.drop_index('ix_hunting_query_calls_started_at', table_name='hunting_query_calls')
    op.drop_table('hunting_query_calls')
