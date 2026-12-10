"""archived definitions

A workflow or skill can be archived: out of the library, starting nothing, and restorable. Its versions and runs stay.
Generic types only, like 0011 to 0017; a host porting the engine applies it after 0017.

Revision ID: 0025
Revises: 0024
Create Date: 2026-12-10 18:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = '0025'
down_revision: str | None = '0024'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column('wf_definitions', sa.Column('archived_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('wf_definitions', sa.Column('archived_by', sa.Unicode(length=200), nullable=True))


def downgrade() -> None:
    op.drop_column('wf_definitions', 'archived_by')
    op.drop_column('wf_definitions', 'archived_at')
