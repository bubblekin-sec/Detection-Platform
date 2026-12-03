"""workflow step trace

Workflow engine slice 6: an agent step records its turns and tool calls (wf_step_results.trace). Generic types only,
like 0011 to 0013; a host porting the engine applies them in order, or runs workflow_engine/sql/<dialect>.sql on an
empty database.

Revision ID: 0015
Revises: 0014
Create Date: 2026-12-02 20:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = '0015'
down_revision: str | None = '0014'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column('wf_step_results', sa.Column('trace', sa.JSON(none_as_null=True), nullable=True))


def downgrade() -> None:
    op.drop_column('wf_step_results', 'trace')
