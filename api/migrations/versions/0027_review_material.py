"""Scope a decision to the material reviewed. Preserve historical decisions and run associations."""

import hashlib
import json

import sqlalchemy as sa
from alembic import op

revision = "0027"
down_revision = "0026"

TABLE = "review_requests"
KEY = ["origin_run_id", "step_id", "subject"]
OLD = "uq_review_requests_origin_step_subject"
NEW = "uq_review_requests_material"


def upgrade() -> None:
    op.add_column(TABLE, sa.Column("material_hash", sa.String(64)))
    db = op.get_bind()
    last = 0
    while rows := db.execute(sa.text(
        "SELECT id, title, question, evidence FROM review_requests WHERE id > :last ORDER BY id LIMIT 25"
    ), {"last": last}).all():
        for last, title, question, evidence in rows:
            snapshot = json.dumps([title, question, evidence], sort_keys=True, separators=(",", ":"))
            db.execute(sa.text("UPDATE review_requests SET material_hash = :digest WHERE id = :id"),
                       {"digest": hashlib.sha256(snapshot.encode()).hexdigest(), "id": last})
    op.alter_column(TABLE, "material_hash", nullable=False)
    op.create_unique_constraint(NEW, TABLE, [*KEY, "material_hash"])
    op.drop_constraint(OLD, TABLE, type_="unique")


def downgrade() -> None:
    # Refuse to collapse distinct decisions if the previous key no longer fits.
    op.create_unique_constraint(OLD, TABLE, KEY)
    op.drop_constraint(NEW, TABLE, type_="unique")
    op.drop_column(TABLE, "material_hash")
