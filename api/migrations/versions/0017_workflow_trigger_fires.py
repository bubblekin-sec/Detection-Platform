"""workflow trigger fires

Workflow builder slice 9: one row per firing of a workflow's trigger (a new article or a scheduled day), whatever its
outcome, unique per workflow and key so a fire never happens twice. Generic types only, like 0011 to 0016; a host
porting the engine applies them in order, or runs workflow_engine/sql/<dialect>.sql on an empty database.

Revision ID: 0017
Revises: 0016
Create Date: 2026-12-04 14:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = '0017'
down_revision: str | None = '0016'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        'wf_trigger_fires',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('definition_id', sa.Integer(), nullable=False),
        sa.Column('trigger_type', sa.Unicode(length=20), nullable=False),
        sa.Column('fire_key', sa.Unicode(length=200), nullable=False),
        sa.Column('status', sa.Unicode(length=20), nullable=False),
        sa.Column('run_id', sa.Integer(), nullable=True),
        sa.Column('detail', sa.UnicodeText(), nullable=True),
        sa.Column('fired_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['definition_id'], ['wf_definitions.id'], name='fk_wf_trigger_fires_definition_id'),
        sa.ForeignKeyConstraint(['run_id'], ['wf_runs.id'], name='fk_wf_trigger_fires_run_id'),
        sa.PrimaryKeyConstraint('id', name='pk_wf_trigger_fires'),
        sa.UniqueConstraint('definition_id', 'fire_key', name='uq_wf_trigger_fires_definition_id_fire_key'),
    )
    op.create_index('ix_wf_trigger_fires_definition_id_fired_at', 'wf_trigger_fires', ['definition_id', 'fired_at'])
    op.create_index('ix_wf_trigger_fires_run_id', 'wf_trigger_fires', ['run_id'])


def downgrade() -> None:
    op.drop_index('ix_wf_trigger_fires_run_id', table_name='wf_trigger_fires')
    op.drop_index('ix_wf_trigger_fires_definition_id_fired_at', table_name='wf_trigger_fires')
    op.drop_table('wf_trigger_fires')
