"""The record of every indicator looked up in an outside service (lookup_calls), its caps and its cache.

A lookup is recorded before it is sent and finished when the service answers, so a worker that stops mid-call still
leaves a `running` row that counts. Counting and recording run under one transaction-scoped advisory lock, so workers
looking up at the same moment can't both take the last call of the day or of the minute. When the minute's calls
(VIRUSTOTAL_MAX_CALLS_PER_MINUTE) are used up, the lookup waits, outside the lock, for the oldest to leave the
minute, at most MAX_WAIT_SECONDS; past that, or past the day's calls (VIRUSTOTAL_MAX_CALLS_PER_DAY), it is recorded
`refused` and nothing is sent. An answer (found or not found) is reused for LOOKUP_CACHE_HOURS: the reuse is recorded
`cached` and sends nothing. `cached`, `refused` and `not_sent` never reached the service, so they don't count.
"""

import logging
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from datetime import time as day_start
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings
from app.enrichment.indicators import Indicator
from app.enrichment.virustotal import LookupFailed
from app.models import LookupCall
from app.text import without_invisible

log = logging.getLogger(__name__)

MAX_ERROR_CHARS = 500
MAX_WAIT_SECONDS = 90.0  # the longest a lookup waits for the minute's calls to free up
NOT_COUNTED = ("cached", "refused", "not_sent")
ANSWERED = ("succeeded", "not_found")
_LOCK = 7_300_027  # pg_advisory_xact_lock key for counting and recording lookups (hunting calls use 7_300_026)


class LookupLog:
    def __init__(self, session_factory: sessionmaker[Session], settings: Settings, provider: str = "virustotal",
                 clock: Callable[[], datetime] | None = None, sleep: Callable[[float], None] = time.sleep):
        """`clock` is the database's (clock_timestamp()) unless a test passes one: every worker then counts the minute
        and the day on the same clock."""
        self._session_factory, self._settings, self._provider = session_factory, settings, provider
        self._clock, self._sleep = clock, sleep

    def _now(self, session: Session) -> datetime:
        return self._clock() if self._clock is not None else session.scalar(select(func.clock_timestamp()))

    def cached(self, indicator: Indicator, *, run_id: int | None, step_id: str | None) -> dict[str, Any] | None:
        """The summary of an answer for this indicator within LOOKUP_CACHE_HOURS, recording the reuse; None if none."""
        hours = self._settings.lookup_cache_hours
        if hours == 0:
            return None
        with self._session_factory() as session, session.begin():
            now = self._now(session)
            result = session.scalar(
                select(LookupCall.result).where(
                    LookupCall.provider == self._provider, LookupCall.indicator_type == indicator.type,
                    LookupCall.indicator == indicator.value, LookupCall.status.in_(ANSWERED),
                    LookupCall.finished_at >= now - timedelta(hours=hours), LookupCall.result.is_not(None))
                .order_by(LookupCall.finished_at.desc()).limit(1))
            if result is None:
                return None
            session.add(LookupCall(provider=self._provider, indicator_type=indicator.type, indicator=indicator.value,
                                   run_id=run_id, step_id=step_id, status="cached", started_at=now, finished_at=now))
            return result

    def start(self, indicator: Indicator, *, run_id: int | None, step_id: str | None) -> int:
        """Record a lookup about to be sent and return its id, waiting for a free slot in the minute. Records it
        refused and raises LookupFailed when the day's lookups are used up (or the cap is 0), or no slot frees in
        time."""
        per_day, per_minute = self._settings.virustotal_max_calls_per_day, self._settings.virustotal_max_calls_per_minute
        waited = 0.0
        while True:
            with self._session_factory() as session, session.begin():
                session.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": _LOCK})
                now = self._now(session)
                reason, wait = None, 0.0
                if per_day == 0:
                    reason = ("VirusTotal lookups are turned off on this platform (VIRUSTOTAL_MAX_CALLS_PER_DAY=0); "
                              "nothing was sent.")
                elif self._count(session, datetime.combine(now.astimezone(UTC).date(), day_start(), tzinfo=UTC)) >= per_day:
                    reason = (f"Today's {per_day} VirusTotal lookups are used up (VIRUSTOTAL_MAX_CALLS_PER_DAY); nothing "
                              "was sent. Lookups are allowed again after midnight UTC.")
                else:
                    minute_ago = now - timedelta(seconds=60)
                    if self._count(session, minute_ago) >= per_minute:
                        oldest = session.scalar(
                            select(LookupCall.started_at).where(*self._counted(minute_ago))
                            .order_by(LookupCall.started_at.desc()).offset(per_minute - 1).limit(1))
                        wait = max(0.5, (oldest + timedelta(seconds=60) - now).total_seconds() + 0.5)
                        if waited + wait > MAX_WAIT_SECONDS:
                            reason = (f"VirusTotal's {per_minute} lookups a minute (VIRUSTOTAL_MAX_CALLS_PER_MINUTE) "
                                      f"stayed in use for {MAX_WAIT_SECONDS:.0f} seconds; nothing was sent.")
                if reason or not wait:
                    call = LookupCall(provider=self._provider, indicator_type=indicator.type, indicator=indicator.value,
                                      run_id=run_id, step_id=step_id, status="refused" if reason else "running",
                                      started_at=now, finished_at=now if reason else None, error=reason)
                    session.add(call)
                    session.flush()
                    call_id = call.id
            if reason:
                raise LookupFailed(reason, sent=False)
            if not wait:
                return call_id
            self._sleep(wait)  # outside the lock: other workers' lookups go on meanwhile
            waited += wait

    def finish(self, call_id: int, *, status: str, result: dict[str, Any] | None = None,
               error: str | None = None) -> None:
        with self._session_factory() as session, session.begin():
            call = session.get(LookupCall, call_id)
            call.status = status
            call.finished_at = self._now(session)
            call.result = result
            call.error = error[:MAX_ERROR_CHARS] if error is not None else None

    def _counted(self, since: datetime) -> tuple:
        return (LookupCall.provider == self._provider, LookupCall.started_at >= since,
                LookupCall.status.not_in(NOT_COUNTED))

    def _count(self, session: Session, since: datetime) -> int:
        return session.scalar(select(func.count()).select_from(LookupCall).where(*self._counted(since))) or 0


def looked_up(calls: LookupLog | None, indicator: Indicator, lookup: Callable[[], dict[str, Any] | None],
              summarise: Callable[[dict[str, Any] | None], dict[str, Any]], *, run_id: int | None,
              step_id: str | None) -> tuple[dict[str, Any], bool]:
    """The summary of the indicator's answer and whether it came from the cache. With no log (no configured client),
    `lookup()` is called as it is (it fails without sending). Raises LookupFailed."""
    if calls is None:
        return summarise(lookup()), False
    reused = calls.cached(indicator, run_id=run_id, step_id=step_id)
    if reused is not None:
        return reused, True
    call_id = calls.start(indicator, run_id=run_id, step_id=step_id)
    try:
        answer = lookup()
        summary = summarise(answer)
    except LookupFailed as error:
        _finish(calls, call_id, status="failed" if error.sent else "not_sent", error=without_invisible(str(error)))
        raise
    except Exception as error:
        _finish(calls, call_id, status="failed", error=f"internal error ({type(error).__name__})")
        raise
    _finish(calls, call_id, status="succeeded" if answer is not None else "not_found", result=summary)
    return summary, False


def _finish(calls: LookupLog, call_id: int, **outcome: Any) -> None:
    """Record how a lookup ended. If that fails, the row stays `running` (still counted) and the step keeps the answer:
    losing the record must not lose the result."""
    try:
        calls.finish(call_id, **outcome)
    except Exception:
        log.exception("Could not record how lookup %s ended; it stays 'running'", call_id)
