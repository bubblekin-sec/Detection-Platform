"""review requests

Agentic workbench increment 3: a decision a workflow asks a person for. A workflow's last step, `request_review`, files
one (app/workflows/reviews.py); the run finishes and the request waits until someone approves or rejects it, once.
`review_request_runs` records every run whose step asked for it: the one that filed it and each re-run that found it.
App-only, not one of the workflow engine's migrations.

Revision ID: 0026
Revises: 0025
Create Date: 2026-12-11 16:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision: str = '0026'
down_revision: str | None = '0025'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        'review_requests',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('run_id', sa.Integer(), nullable=False),
        sa.Column('origin_run_id', sa.Integer(), nullable=False),
        sa.Column('step_id', sa.String(length=200), nullable=False),
        sa.Column('subject', sa.String(length=200), nullable=False),
        sa.Column('title', sa.String(length=200), nullable=False),
        sa.Column('question', sa.Text(), nullable=False),
        sa.Column('evidence', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=True),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('note', sa.Text(), nullable=True),
        sa.Column('decided_by', sa.String(length=200), nullable=True),
        sa.Column('decided_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.CheckConstraint("status IN ('waiting', 'approved', 'rejected')", name='ck_review_requests_status'),
        sa.ForeignKeyConstraint(['run_id'], ['wf_runs.id'], name='fk_review_requests_run_id'),
        sa.ForeignKeyConstraint(['origin_run_id'], ['wf_runs.id'], name='fk_review_requests_origin_run_id'),
        sa.PrimaryKeyConstraint('id', name='pk_review_requests'),
        sa.UniqueConstraint('origin_run_id', 'step_id', 'subject', name='uq_review_requests_origin_step_subject'),
    )
    op.create_index('ix_review_requests_run_id', 'review_requests', ['run_id'])
    op.create_index('ix_review_requests_status', 'review_requests', ['status'])
    op.create_table(
        'review_request_runs',
        sa.Column('review_request_id', sa.Integer(), nullable=False),
        sa.Column('run_id', sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(['review_request_id'], ['review_requests.id'], name='fk_review_request_runs_review_request_id'),
        sa.ForeignKeyConstraint(['run_id'], ['wf_runs.id'], name='fk_review_request_runs_run_id'),
        sa.PrimaryKeyConstraint('review_request_id', 'run_id', name='pk_review_request_runs'),
    )
    op.create_index('ix_review_request_runs_run_id', 'review_request_runs', ['run_id'])


def downgrade() -> None:
    op.drop_index('ix_review_request_runs_run_id', table_name='review_request_runs')
    op.drop_table('review_request_runs')
    op.drop_index('ix_review_requests_status', table_name='review_requests')
    op.drop_index('ix_review_requests_run_id', table_name='review_requests')
    op.drop_table('review_requests')
