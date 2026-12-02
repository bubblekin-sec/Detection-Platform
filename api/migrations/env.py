from logging.config import fileConfig

from alembic import context

from app import models  # noqa: F401  (registers tables on Base.metadata)
from app.config import Settings
from app.db import Base, make_engine
from workflow_engine.store import EngineBase

config = context.config
if config.config_file_name and config.attributes.get("configure_logging", True):
    fileConfig(config.config_file_name, disable_existing_loggers=False)

# The workflow engine keeps its own metadata (wf_ tables) so the package can move to another app unchanged.
target_metadata = [Base.metadata, EngineBase.metadata]


def database_url() -> str:
    # Tests pass their own URL; otherwise use the same settings as the app.
    return config.attributes.get("database_url") or Settings().database_url


def run_migrations_offline() -> None:
    context.configure(url=database_url(), target_metadata=target_metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    # Same construction as the app, so a migration job against an unreachable database fails fast.
    engine = make_engine(Settings(database_url=database_url()))
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()
    engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
