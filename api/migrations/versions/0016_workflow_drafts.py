"""workflow drafts

Workflow engine slice 7: definitions the assistant proposes (wf_drafts). Never runnable and never versions; a person
saves one in the editor to make a version. Generic types only, like 0011 to 0015; a host porting the engine applies
them in order, or runs workflow_engine/sql/<dialect>.sql on an empty database.

Revision ID: 0016
Revises: 0015
Create Date: 2026-12-04 10:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = '0016'
down_revision: str | None = '0015'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        'wf_drafts',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('kind', sa.Unicode(length=20), nullable=False),
        sa.Column('slug', sa.Unicode(length=63), nullable=False),
        sa.Column('name', sa.Unicode(length=200), nullable=False),
        sa.Column('document', sa.JSON(none_as_null=True), nullable=False),
        sa.Column('note', sa.Unicode(length=500), nullable=False),
        sa.Column('author', sa.Unicode(length=200), nullable=False),
        sa.Column('base_version', sa.Integer(), nullable=True),
        sa.Column('run_id', sa.Integer(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['run_id'], ['wf_runs.id'], name='fk_wf_drafts_run_id'),
        sa.PrimaryKeyConstraint('id', name='pk_wf_drafts'),
    )
    op.create_index('ix_wf_drafts_run_id', 'wf_drafts', ['run_id'])


def downgrade() -> None:
    op.drop_index('ix_wf_drafts_run_id', table_name='wf_drafts')
    op.drop_table('wf_drafts')
