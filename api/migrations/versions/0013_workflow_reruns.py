"""workflow reruns

Workflow engine slice 3: a run can re-run a finished one from its failed steps (wf_runs.rerun_of), and a step result
copied from that earlier run says so (wf_step_results.reused_from). Generic types only, like 0011 and 0012; a host
porting the engine applies them in order, or runs workflow_engine/sql/<dialect>.sql on an empty database.

Revision ID: 0013
Revises: 0012
Create Date: 2026-12-02 16:13:52.250230
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = '0013'
down_revision: str | None = '0012'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column('wf_runs', sa.Column('rerun_of', sa.Integer(), nullable=True))
    op.create_foreign_key(op.f('fk_wf_runs_rerun_of'), 'wf_runs', 'wf_runs', ['rerun_of'], ['id'])
    op.add_column('wf_step_results', sa.Column('reused_from', sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column('wf_step_results', 'reused_from')
    op.drop_constraint(op.f('fk_wf_runs_rerun_of'), 'wf_runs', type_='foreignkey')
    op.drop_column('wf_runs', 'rerun_of')
