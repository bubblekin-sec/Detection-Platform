"""The record of every hunting query sent to a security platform, and HUNTING_MAX_CALLS_PER_DAY (assistant authoring
decision 26).

A call is recorded before it is sent and finished when the platform answers, so a worker that stops mid-call still
leaves a `running` row that counts against the day. Counting and recording run under one transaction-scoped
advisory lock, so workers calling at the same moment can't both take the last call. A call the cap refuses is
recorded `refused`, and one whose sign-in failed `not_sent`; neither reached the platform, so neither counts. A
failure from the platform (throttled, refused, timed out) counts: the query was sent. Must not import
app.workflows (app/hunting/saved.py uses it).
"""

from collections.abc import Callable
from datetime import UTC, datetime, time

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings
from app.hunting.client import HuntingError
from app.models import HuntingQueryCall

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

    def start(self, *, platform: str, query_name: str, query_version: int, run_id: int | None,
              step_id: str | None) -> int:
        """Record a call about to be sent and return its id, or record it refused and raise HuntingError when the
        day's calls are used up (or the cap is 0)."""
        limit = self._settings.hunting_max_calls_per_day
        with self._session_factory() as session, session.begin():
            session.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": _LOCK})
            now = self._clock()
            reason = None
            if limit == 0:
                reason = "Hunting queries are turned off on this platform (HUNTING_MAX_CALLS_PER_DAY=0); nothing was sent."
            elif calls_today(session, now) >= limit:
                reason = (f"Today's {limit} hunting calls are used up (HUNTING_MAX_CALLS_PER_DAY); nothing was sent. "
                          "Calls are allowed again after midnight UTC.")
            call = HuntingQueryCall(platform=platform, query_name=query_name, query_version=query_version,
                                    run_id=run_id, step_id=step_id, status="refused" if reason else "running",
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
