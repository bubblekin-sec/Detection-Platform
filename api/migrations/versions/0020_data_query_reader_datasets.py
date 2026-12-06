"""data query reader: profile fields, pipeline_runs and detection_rules

Assistant authoring increment 6.4 grants data_query_reader (migration 0018) the columns that the new fields and
datasets in app/workflows/datasets.py read: the profile-relative fields on `articles` (scores, and runs and stage
results of a profile's versions), and the `pipeline_runs` and `detection_rules` datasets. Profile definitions, stage
outputs and prompts, run errors and rule bodies stay denied: the latest version's threshold is looked up by the app
before a query switches to the role.

Revision ID: 0020
Revises: 0019
Create Date: 2026-12-06 23:00:00.000000
"""

from collections.abc import Sequence

from alembic import op


revision: str = '0020'
down_revision: str | None = '0019'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ROLE = "data_query_reader"
COLUMNS = {
    "article_scores": "article_id, profile_version_id, score",
    "profiles": "id, slug",
    "profile_versions": "id, profile_id, version",
    "pipeline_runs": "id, article_id, profile_version_id, status, trigger, created_at, started_at, finished_at",
    "stage_results": "id, run_id, stage, status, input_tokens, output_tokens",
    "detection_rules": ("id, article_id, run_id, title, level, status, created_at, reviewed_at, duplicate_of, "
                        "duplicate_similarity"),
}


def upgrade() -> None:
    for table, columns in COLUMNS.items():
        op.execute(f"GRANT SELECT ({columns}) ON {table} TO {ROLE}")


def downgrade() -> None:
    for table in COLUMNS:
        op.execute(f"REVOKE SELECT ON {table} FROM {ROLE}")
