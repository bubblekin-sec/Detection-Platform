"""The record of every call to a security platform (a saved hunting query, or a read of its alerts or detection
rules), and HUNTING_MAX_CALLS_PER_DAY, which counts them all together (assistant authoring decision 26).

A call is recorded before it is sent and finished when the platform answers, so a worker that stops mid-call still
leaves a `running` row that counts against the day. Counting and recording run under one transaction-scoped
advisory lock, so workers calling at the same moment can't both take the last call. A call the cap refuses is
recorded `refused`, and one whose sign-in failed `not_sent`; neither reached the platform, so neither counts. A
failure from the platform (throttled, refused, timed out) counts: the query was sent. Must not import
app.workflows (app/hunting/saved.py uses it).
"""

import logging
from collections.abc import Callable
from datetime import UTC, datetime, time
from typing import Any, TypeVar

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings
from app.hunting.client import HuntingError
from app.models import HuntingQueryCall
from app.text import without_invisible
from workflow_engine import ToolContext

log = logging.getLogger(__name__)
T = TypeVar("T")

MAX_ERROR_CHARS = 500
NOT_COUNTED = ("refused", "not_sent")  # never reached the platform
_LOCK = 7_300_026  # pg_advisory_xact_lock key for counting and recording calls


def calls_today(session: Session, now: datetime) -> int:
    midnight = datetime.combine(now.astimezone(UTC).date(), time(), tzinfo=UTC)
    return session.scalar(select(func.count()).select_from(HuntingQueryCall).where(
        HuntingQueryCall.started_at >= midnight, HuntingQueryCall.status.not_in(NOT_COUNTED))) or 0


class CallLog:
    def __init__(self, session_factory: sessionmaker[Session], settings: Settings,
                 clock: Callable[[], datetime] = lambda: datetime.now(UTC)):
        self._session_factory, self._settings, self._clock = session_factory, settings, clock

    def start(self, *, platform: str, query_name: str, run_id: int | None, step_id: str | None,
              kind: str = "hunting_query", query_version: int | None = None,
              request: dict[str, Any] | None = None) -> int:
        """Record a call about to be sent and return its id, or record it refused and raise HuntingError when the
        day's calls are used up (or the cap is 0)."""
        limit = self._settings.hunting_max_calls_per_day
        with self._session_factory() as session, session.begin():
            session.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": _LOCK})
            now = self._clock()
            reason = None
            if limit == 0:
                reason = ("Calls to security platforms are turned off on this platform (HUNTING_MAX_CALLS_PER_DAY=0); "
                          "nothing was sent.")
            elif calls_today(session, now) >= limit:
                reason = (f"Today's {limit} security platform calls are used up (HUNTING_MAX_CALLS_PER_DAY); nothing "
                          "was sent. Calls are allowed again after midnight UTC.")
            call = HuntingQueryCall(platform=platform, kind=kind, query_name=query_name, query_version=query_version,
                                    request=request, run_id=run_id, step_id=step_id, status="refused" if reason else "running",
                                    started_at=now, finished_at=now if reason else None, error=reason)
            session.add(call)
            session.flush()
            call_id = call.id
        if reason:
            raise HuntingError(reason)
        return call_id

    def finish(self, call_id: int, *, row_count: int | None = None, error: str | None = None,
               sent: bool = True) -> None:
        with self._session_factory() as session, session.begin():
            call = session.get(HuntingQueryCall, call_id)
            call.status = "succeeded" if error is None else "failed" if sent else "not_sent"
            call.finished_at = self._clock()
            call.row_count = row_count
            call.error = error[:MAX_ERROR_CHARS] if error is not None else None


def recorded(calls: CallLog | None, send: Callable[[], T], count: Callable[[T], int], context: ToolContext,
             **call: Any) -> T:
    """`send()`, recorded and counted through `calls` (the keyword arguments are CallLog.start's) when there is a log:
    there is one only with a configured platform's client, so a call that can't be sent is never recorded. Raises
    HuntingError when the cap refuses the call, or as `send` does."""
    if calls is None:
        return send()
    call_id = calls.start(run_id=context.run_id, step_id=context.step_id, **call)
    try:
        result = send()
    except HuntingError as error:
        _finish(calls, call_id, error=without_invisible(str(error)), sent=error.sent)
        raise
    except Exception as error:
        _finish(calls, call_id, error=f"internal error ({type(error).__name__})")
        raise
    _finish(calls, call_id, row_count=count(result))
    return result


def _finish(calls: CallLog, call_id: int, **outcome: Any) -> None:
    """Record how a call ended. If that fails, the row stays `running` (still counted) and the step keeps the
    platform's answer or error: losing the record must not lose the result, or make a re-run send the call again."""
    try:
        calls.finish(call_id, **outcome)
    except Exception:
        log.exception("Could not record how security platform call %s ended; it stays 'running'", call_id)
