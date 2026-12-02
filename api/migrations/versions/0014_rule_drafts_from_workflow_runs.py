"""rule drafts from workflow runs

Workflow builder slice 4: a coverage workflow run drafts rules for the gaps it finds and puts them in the review queue.
Such a rule has no pipeline run: `run_id` becomes nullable, `workflow_run_id` points at the engine's wf_runs, and every
rule has exactly one of the two. `behaviour` keeps the gap the draft covers; `draft_key` makes drafting idempotent
across re-runs. This is the application's table: the workflow engine's own tables are unchanged.

Revision ID: 0014
Revises: 0013
Create Date: 2026-12-02 17:07:20.545449
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = '0014'
down_revision: str | None = '0013'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column('detection_rules', sa.Column('workflow_run_id', sa.Integer(), nullable=True))
    op.add_column('detection_rules', sa.Column('behaviour', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=True))
    op.add_column('detection_rules', sa.Column('draft_key', sa.String(length=100), nullable=True))
    op.alter_column('detection_rules', 'run_id', existing_type=sa.INTEGER(), nullable=True)
    op.create_index(op.f('ix_detection_rules_workflow_run_id'), 'detection_rules', ['workflow_run_id'], unique=False)
    op.create_unique_constraint('uq_detection_rules_draft_key', 'detection_rules', ['draft_key'])
    op.create_foreign_key('fk_detection_rules_workflow_run_id', 'detection_rules', 'wf_runs', ['workflow_run_id'], ['id'])
    op.create_check_constraint('ck_detection_rules_one_origin', 'detection_rules',
                               '(run_id IS NULL) <> (workflow_run_id IS NULL)')


def downgrade() -> None:
    # Workflow drafts have no pipeline run, so they can't survive the downgrade: every one is deleted, approved ones
    # too (the next `sync-rules` then removes their files). Rules flagged as their duplicates lose the flag's score as
    # well as the link (`duplicate_of` is ON DELETE SET NULL).
    op.execute("UPDATE detection_rules SET duplicate_similarity = NULL WHERE duplicate_of IN "
               "(SELECT id FROM detection_rules WHERE run_id IS NULL)")
    op.execute("DELETE FROM detection_rules WHERE run_id IS NULL")
    op.drop_constraint('ck_detection_rules_one_origin', 'detection_rules', type_='check')
    op.drop_constraint('fk_detection_rules_workflow_run_id', 'detection_rules', type_='foreignkey')
    op.drop_constraint('uq_detection_rules_draft_key', 'detection_rules', type_='unique')
    op.drop_index(op.f('ix_detection_rules_workflow_run_id'), table_name='detection_rules')
    op.alter_column('detection_rules', 'run_id', existing_type=sa.INTEGER(), nullable=False)
    op.drop_column('detection_rules', 'draft_key')
    op.drop_column('detection_rules', 'behaviour')
    op.drop_column('detection_rules', 'workflow_run_id')
