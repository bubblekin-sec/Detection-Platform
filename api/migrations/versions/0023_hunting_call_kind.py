"""hunting call kind

Assistant authoring increment 7.5: hunting_query_calls also records the platform read tools (app/hunting/reads.py),
which count against the same HUNTING_MAX_CALLS_PER_DAY. A `kind` (existing rows are hunting queries), the read's
input in `request`, and `query_version` only for a hunting query. App-only, not one of the workflow engine's
migrations.

Downgrading deletes the rows of read tools: the older table can't hold a call without a query version.

Revision ID: 0023
Revises: 0022
Create Date: 2026-12-06 23:59:30.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision: str = '0023'
down_revision: str | None = '0022'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column('hunting_query_calls', sa.Column('kind', sa.String(length=30), server_default='hunting_query',
                                                   nullable=False))
    op.add_column('hunting_query_calls', sa.Column(
        'request', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=True))
    op.alter_column('hunting_query_calls', 'query_version', existing_type=sa.Integer(), nullable=True)
    op.create_check_constraint('ck_hunting_query_calls_kind', 'hunting_query_calls',
                               "kind IN ('hunting_query', 'alerts', 'detection_rules')")
    op.create_check_constraint('ck_hunting_query_calls_version', 'hunting_query_calls',
                               "(kind = 'hunting_query') = (query_version IS NOT NULL)")


def downgrade() -> None:
    op.drop_constraint('ck_hunting_query_calls_version', 'hunting_query_calls', type_='check')
    op.drop_constraint('ck_hunting_query_calls_kind', 'hunting_query_calls', type_='check')
    op.execute("DELETE FROM hunting_query_calls WHERE kind <> 'hunting_query'")
    op.alter_column('hunting_query_calls', 'query_version', existing_type=sa.Integer(), nullable=False)
    op.drop_column('hunting_query_calls', 'request')
    op.drop_column('hunting_query_calls', 'kind')
