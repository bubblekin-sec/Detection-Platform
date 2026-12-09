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
from sqlalchemy.exc import SQLAlchemyError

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
    worker_id = f"{socket.gethostname()}:{os.getpid()}"
    _best_effort(lambda session: register(session, worker_id, llm.provider), session_factory, "register the worker")
    # Beat from a thread: the loop below can spend minutes inside one model call.
    stop = threading.Event()
    beating = threading.Thread(target=_beat_until, args=(stop, session_factory, worker_id, llm.provider), daemon=True)
    beating.start()
    registry = build_registry(session_factory, settings, hunting=hunting, lookups=lookups)
    workflow_runner = runner_settings(settings, session_factory)
    workflow_model = LLMModelClient(llm, settings)
    log.info("Worker started (provider=%s, relevance=%s, hunting=%s, lookups=%s)", llm.provider,
             settings.relevance_model, ",".join(sorted(hunting)) or "off", ",".join(sorted(lookups)) or "off")
    try:
        while True:
            # Scheduled workflows first, so a run that falls due is claimed in the same pass.
            _fire_schedules(session_factory, registry, settings)
            # One of each per pass, so a backlog of pipeline runs never starves workflow runs (or the reverse).
            run_id = process_next_run(session_factory, llm, settings, worker_id=worker_id)
            if run_id is not None:
                log.info("Run %s processed", run_id)
            workflow_run_id = claim_and_run_next(
                session_factory, registry, runner_id=worker_id, model=workflow_model, settings=workflow_runner
            )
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
            _best_effort(lambda session: forget(session, worker_id), session_factory, "remove the worker heartbeat")
        except KeyboardInterrupt:  # a second Ctrl+C or SIGTERM while cleaning up
            pass
        engine.dispose()
    return 0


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


def _beat_until(stop: threading.Event, session_factory, worker_id: str, provider: str) -> None:
    while not stop.wait(BEAT_INTERVAL.total_seconds()):
        _best_effort(lambda session: beat(session, worker_id, provider), session_factory, "record the worker heartbeat")


def _best_effort(action, session_factory, what: str) -> None:
    """A heartbeat problem only makes the UI say no worker is running; it never stops the worker."""
    try:
        with session_factory() as session:
            action(session)
    except SQLAlchemyError:
        log.warning("Could not %s", what, exc_info=True)


if __name__ == "__main__":
    sys.exit(main())
