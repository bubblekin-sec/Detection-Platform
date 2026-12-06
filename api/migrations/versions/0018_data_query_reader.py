"""data query reader role

Assistant authoring increment 6.2: data queries (app/workflows/data_queries.py) run under SET LOCAL ROLE
data_query_reader, which may read only the columns the datasets in app/workflows/datasets.py name. Article text and
everything else is denied by the database, not only by the query compiler.

App-only and PostgreSQL-only (the app database is PostgreSQL everywhere); not part of the workflow engine's
migrations. Roles are cluster-wide, so the role is created only if missing and survives a downgrade; the grants are
per database. The migrating user needs CREATEROLE (the compose superuser has it; on Azure Database for PostgreSQL,
the server admin does) and is made a member, because the api and worker connect as the same user. A deployment that
connects as another user must also run `GRANT data_query_reader TO <that user>`. Retiring the role needs
`DROP OWNED BY data_query_reader` in every database that ran this before `DROP ROLE`.

A later dataset adds its columns here in its own migration.

Revision ID: 0018
Revises: 0017
Create Date: 2026-12-06 21:00:00.000000
"""

from collections.abc import Sequence

from alembic import op


revision: str = '0018'
down_revision: str | None = '0017'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ROLE = "data_query_reader"
COLUMNS = {
    "articles": "id, source_id, title, url, published_at, fetched_at, word_count",
    "sources": "id, slug, name",
}
TABLE_SCHEMA = "(SELECT relnamespace::regnamespace::text FROM pg_class WHERE oid = 'articles'::regclass)"


def upgrade() -> None:
    op.execute(f"""
        DO $$ BEGIN
            IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = '{ROLE}') THEN
                CREATE ROLE {ROLE} NOLOGIN;
            END IF;
        END $$""")
    # USAGE on the tables' own schema (not current_schema(), which a per-user schema can shadow): not every server
    # leaves it to PUBLIC, and the long-lived compose volume this was built on did not.
    op.execute(f"DO $$ BEGIN EXECUTE format('GRANT USAGE ON SCHEMA %I TO {ROLE}', {TABLE_SCHEMA}); END $$")
    for table, columns in COLUMNS.items():
        op.execute(f"GRANT SELECT ({columns}) ON {table} TO {ROLE}")
    op.execute(f"GRANT {ROLE} TO CURRENT_USER")


def downgrade() -> None:
    for table in COLUMNS:
        op.execute(f"REVOKE SELECT ON {table} FROM {ROLE}")
    op.execute(f"DO $$ BEGIN EXECUTE format('REVOKE USAGE ON SCHEMA %I FROM {ROLE}', {TABLE_SCHEMA}); END $$")
