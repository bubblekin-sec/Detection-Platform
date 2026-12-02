"""Fixtures for the engine's own tests. They import nothing from the host application, so they travel with the package.

Storage and runner tests run once per database named in WORKFLOW_TEST_BACKENDS (default "postgresql,mssql"):
  postgresql  WORKFLOW_TEST_POSTGRES_URL (default: the compose Postgres)
  mssql       WORKFLOW_TEST_MSSQL_URL (default: the compose `mssql` service, started with
              `docker compose --profile mssql up -d --wait mssql`)
A host with only SQL Server sets WORKFLOW_TEST_BACKENDS=mssql. Each database gets a `workflow_test` database (created
if missing; SQL Server gets READ_COMMITTED_SNAPSHOT ON, the Azure SQL default) whose engine tables are rebuilt once per
session from the published script in sql/, so the tests exercise exactly what a host without Alembic would create.

A backend that is unreachable, or whose driver isn't installed, stops the session, except the default SQL Server,
which is skipped so a plain `pytest` works without the container.
"""

import os

import pytest
from sqlalchemy import Engine, create_engine, delete, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session, sessionmaker

from workflow_engine.generate import ddl
from workflow_engine.store import EngineBase

DEFAULTS = {
    "postgresql": "postgresql+psycopg://detection:detection@127.0.0.1:5432/workflow_test",
    "mssql": "mssql+mssqlpython://sa:Detection-test-1@127.0.0.1:1433/workflow_test?TrustServerCertificate=yes",
}
ENV = {"postgresql": "WORKFLOW_TEST_POSTGRES_URL", "mssql": "WORKFLOW_TEST_MSSQL_URL"}
HOW_TO_START = {
    "postgresql": "docker compose up -d --wait db",
    "mssql": "docker compose --profile mssql up -d --wait mssql",
}
BACKENDS = [name.strip() for name in os.environ.get("WORKFLOW_TEST_BACKENDS", "postgresql,mssql").split(",") if name.strip()]
unknown = set(BACKENDS) - set(DEFAULTS)
if unknown:
    raise pytest.UsageError(f"WORKFLOW_TEST_BACKENDS: unknown {sorted(unknown)}; use postgresql and/or mssql")


def _prepare_database(url) -> None:
    is_postgres = url.get_backend_name() == "postgresql"
    admin = create_engine(url.set(database="postgres" if is_postgres else "master"), isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as connection:
            catalog = "SELECT 1 FROM pg_database WHERE datname = :n" if is_postgres else "SELECT 1 FROM sys.databases WHERE name = :n"
            if not connection.execute(text(catalog), {"n": url.database}).first():
                connection.execute(text(f'CREATE DATABASE "{url.database}"'))
            if not is_postgres:
                connection.execute(text(f'ALTER DATABASE "{url.database}" SET READ_COMMITTED_SNAPSHOT ON WITH ROLLBACK IMMEDIATE'))
    finally:
        admin.dispose()


def _create_tables_from_script(engine: Engine) -> None:
    script = ddl(engine.dialect.name).split("\n", 1)[1]  # drop the header comment
    separator = "\nGO\n" if engine.dialect.name == "mssql" else ";\n"
    with engine.begin() as connection:
        for statement in script.split(separator):
            if statement.strip():
                connection.exec_driver_sql(statement)


@pytest.fixture(scope="session", params=BACKENDS)
def engine(request) -> Engine:
    backend = request.param
    configured = os.environ.get(ENV[backend])
    url = make_url(configured or DEFAULTS[backend])
    try:
        _prepare_database(url)
    except (DBAPIError, ImportError) as error:
        message = (f"{backend} unavailable for workflow engine tests. Start it with `{HOW_TO_START[backend]}`, set "
                   f"{ENV[backend]}, or leave it out of WORKFLOW_TEST_BACKENDS. ({error.__class__.__name__})")
        if backend == "mssql" and not configured and "WORKFLOW_TEST_BACKENDS" not in os.environ:
            pytest.skip(message)
        pytest.exit(message, returncode=2)
    engine = create_engine(url)
    EngineBase.metadata.drop_all(engine)
    _create_tables_from_script(engine)
    yield engine
    engine.dispose()


@pytest.fixture
def session_factory(engine) -> sessionmaker[Session]:
    with engine.begin() as connection:
        for table in reversed(EngineBase.metadata.sorted_tables):
            connection.execute(delete(table))
    return sessionmaker(engine, expire_on_commit=False)
