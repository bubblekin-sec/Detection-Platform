"""Worker for pipeline runs and workflow runs (workflow_engine). Usage: uv run python -m app.worker [--once]

Runs separately from the API (on Azure: a second Container App with no ingress). It is the only process
that builds an LLM client, so the API stays usable without credentials.
"""

import argparse
import logging
import os
import signal
import socket
import sys
import threading
import time

from pydantic import ValidationError
from sqlalchemy.exc import InterfaceError, OperationalError, SQLAlchemyError

from app.config import Settings
from app.db import make_engine, make_session_factory
from app.enrichment.factory import LookupNotConfigured, build_lookup_clients
from app.llm.factory import LLMNotConfigured, build_llm_client
from app.pipeline.run import process_next_run
from app.pipeline.workers import BEAT_INTERVAL, beat, forget, register
from app.hunting.factory import HuntingNotConfigured, build_hunting_clients
from app.workflows import build_registry, runner_settings
from app.workflows.model import LLMModelClient
from app.workflows.triggers import fire_schedules
from workflow_engine import claim_and_run_next

log = logging.getLogger("app.worker")

# How long the worker keeps trying when the database goes away (a restart, a failover) before it exits for whatever
# runs it to notice and restart it.
OUTAGE_SECONDS = 300
MAX_RETRY_SECONDS = 15


def _raise_interrupt(signum, frame) -> None:
    raise KeyboardInterrupt


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.worker")
    parser.add_argument("--once", action="store_true", help="Process queued runs until the queue is empty, then exit.")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    try:
        settings = Settings()
    except ValidationError as error:
        fields = ", ".join(".".join(str(part) for part in issue["loc"]) for issue in error.errors())
        print(f"Worker cannot start: invalid settings ({fields}). Check api/.env.", file=sys.stderr)
        return 2
    try:
        llm = build_llm_client(settings)
    except LLMNotConfigured as error:
        print(f"Worker cannot start: {error}", file=sys.stderr)
        return 2
    try:
        hunting = build_hunting_clients(settings)
    except HuntingNotConfigured as error:
        print(f"Worker cannot start: {error}", file=sys.stderr)
        return 2
    try:
        lookups = build_lookup_clients(settings)
    except LookupNotConfigured as error:
        print(f"Worker cannot start: {error}", file=sys.stderr)
        return 2
    # Azure stops revisions with SIGTERM: turn it into KeyboardInterrupt so an in-flight run is marked failed.
    signal.signal(signal.SIGTERM, _raise_interrupt)

    engine = make_engine(settings)
    session_factory = make_session_factory(engine)
    identity = _Identity()
    _best_effort(lambda session: register(session, identity.id, llm.provider), session_factory, "register the worker")
    # Beat from a thread: the loop below can spend minutes inside one model call.
    stop = threading.Event()
    beating = threading.Thread(target=_beat_until, args=(stop, session_factory, identity, llm.provider), daemon=True)
    beating.start()
    registry = build_registry(session_factory, settings, hunting=hunting, lookups=lookups)
    workflow_runner = runner_settings(settings, session_factory)
    workflow_model = LLMModelClient(llm, settings)
    log.info("Worker started (provider=%s, relevance=%s, hunting=%s, lookups=%s)", llm.provider,
             settings.relevance_model, ",".join(sorted(hunting)) or "off", ",".join(sorted(lookups)) or "off")
    reached = False  # the database, at least once: one that never answers is a wrong setting, not an outage
    lost_at: float | None = None
    failures = 0
    try:
        while True:
            try:
                if lost_at is not None:
                    _go_on(session_factory, identity, llm.provider)
                # Scheduled workflows first, so a run that falls due is claimed in the same pass.
                _fire_schedules(session_factory, registry, settings)
                # One of each per pass, so a backlog of pipeline runs never starves workflow runs (or the reverse).
                run_id = process_next_run(session_factory, llm, settings, worker_id=identity.id)
                if run_id is not None:
                    log.info("Run %s processed", run_id)
                workflow_run_id = claim_and_run_next(
                    session_factory, registry, runner_id=identity.id, model=workflow_model, settings=workflow_runner
                )
            except (OperationalError, InterfaceError) as error:
                now = time.monotonic()
                lost_at = now if lost_at is None else lost_at
                if args.once or not reached or now - lost_at > OUTAGE_SECONDS:
                    raise
                failures += 1
                wait = min(MAX_RETRY_SECONDS, 2 ** min(failures - 1, 10))
                log.warning("The database could not be used (%s); trying again in %s s", type(error.orig).__name__, wait)
                engine.dispose()
                time.sleep(wait)
                continue
            reached, lost_at, failures = True, None, 0
            if workflow_run_id is not None:
                log.info("Workflow run %s processed", workflow_run_id)
            if run_id is not None or workflow_run_id is not None:
                continue
            if args.once:
                break
            time.sleep(settings.worker_poll_seconds)
    except KeyboardInterrupt:
        log.info("Worker stopping")
    finally:
        stop.set()
        beating.join(timeout=5)
        try:  # the database may be why we're stopping; the row then just ages out
            _best_effort(lambda session: forget(session, identity.id), session_factory, "remove the worker heartbeat")
        except KeyboardInterrupt:  # a second Ctrl+C or SIGTERM while cleaning up
            pass
        engine.dispose()
    return 0


class _Identity:
    """The name this worker claims runs and beats under: host:pid, then host:pid:2 and so on after each outage."""

    def __init__(self) -> None:
        self.generation = 1
        self.id = f"{socket.gethostname()}:{os.getpid()}"

    def following(self) -> str:
        return f"{socket.gethostname()}:{os.getpid()}:{self.generation + 1}"

    def become(self, worker_id: str) -> None:
        self.generation += 1
        self.id = worker_id


def _go_on(session_factory, identity: _Identity, provider: str) -> None:
    """After an outage, before claiming anything: a run it cut off still names the worker that claimed it, so go on under
    a new name and drop the old one. That run is then failed like any stopped worker's, instead of looking alive. Raises
    while the database is still away."""
    with session_factory() as session:
        new = identity.following()
        register(session, new, provider)
        forget(session, identity.id)
    identity.become(new)  # only now: until both are done, the old name is still the one to drop
    log.info("The database is back; going on as %s", identity.id)


def _fire_schedules(session_factory, registry, settings: Settings) -> None:
    """A schedule problem is logged and tried again next pass; it never stops the worker, which also runs the
    pipeline and every other workflow."""
    try:
        with session_factory() as session:
            queued = fire_schedules(session, registry, settings)
    except Exception:
        log.exception("Could not fire scheduled workflows")
        return
    if queued:
        log.info("Scheduled workflows queued %s run(s)", queued)


def _beat_until(stop: threading.Event, session_factory, identity: _Identity, provider: str) -> None:
    while not stop.wait(BEAT_INTERVAL.total_seconds()):
        _best_effort(lambda session: beat(session, identity.id, provider), session_factory, "record the worker heartbeat")


def _best_effort(action, session_factory, what: str) -> None:
    """A heartbeat problem only makes the UI say no worker is running; it never stops the worker."""
    try:
        with session_factory() as session:
            action(session)
    except SQLAlchemyError:
        log.warning("Could not %s", what, exc_info=True)


if __name__ == "__main__":
    sys.exit(main())
