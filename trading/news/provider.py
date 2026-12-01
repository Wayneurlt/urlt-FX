"""Economic-calendar provider abstraction.

* ``SampleCalendarProvider`` - events loaded from a local JSON/YAML file. These
  are labelled ``origin=sample`` and are never presented as real news.
* ``MockCalendarProvider`` - in-memory events for automated tests.
* ``ForexFactoryCalendarProvider`` - this week's real events from the free Forex Factory
  JSON feed, refreshed at most hourly; the last good copy is kept if a refresh fails.
* ``UnconfiguredCalendarProvider`` - the default for "real" news until a
  provider is chosen; it reports itself unavailable, which blocks
  news-triggered entries.
"""

from __future__ import annotations

import hashlib
import json
import threading
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Protocol

from trading.news.models import EconomicEvent, EventOrigin, EventStatus, Impact


class CalendarUnavailable(RuntimeError):
    pass


@dataclass(frozen=True)
class CalendarHealth:
    available: bool
    last_fetch: datetime | None
    detail: str


class CalendarProvider(Protocol):
    name: str
    origin: EventOrigin

    def events(self, start: datetime, end: datetime) -> list[EconomicEvent]: ...

    def health(self, now: datetime) -> CalendarHealth: ...


class MockCalendarProvider:
    name = "mock"
    origin = EventOrigin.MOCK

    def __init__(
        self,
        events: list[EconomicEvent] | None = None,
        available: bool = True,
        last_fetch: datetime | None = None,
    ) -> None:
        self._events = list(events or [])
        self.available = available
        self.last_fetch = last_fetch

    def events(self, start: datetime, end: datetime) -> list[EconomicEvent]:
        if not self.available:
            raise CalendarUnavailable("mock provider marked unavailable")
        return [e for e in self._events if start <= e.scheduled_at < end]

    def health(self, now: datetime) -> CalendarHealth:
        return CalendarHealth(self.available, self.last_fetch or now, "mock")


class SampleCalendarProvider:
    """Events from a local JSON file: ``[{event_id, currency, name, scheduled_at, impact, ...}]``."""

    name = "sample-file"
    origin = EventOrigin.SAMPLE

    def __init__(self, path: Path | None = None, events: list[dict] | None = None) -> None:
        self.path = path
        raw = (
            events
            if events is not None
            else (json.loads(path.read_text(encoding="utf-8")) if path and path.exists() else [])
        )
        self.loaded_at = datetime.now(UTC)
        self._events = [self._parse(e) for e in raw]

    def _parse(self, e: dict) -> EconomicEvent:
        ts = datetime.fromisoformat(e["scheduled_at"].replace("Z", "+00:00"))
        return EconomicEvent(
            event_id=str(e["event_id"]),
            currency=e["currency"].upper(),
            name=e["name"],
            scheduled_at=ts.astimezone(UTC),
            impact=Impact(e.get("impact", "high")),
            provider=self.name,
            origin=EventOrigin.SAMPLE,
            status=EventStatus(e.get("status", "scheduled")),
            forecast=e.get("forecast"),
            previous=e.get("previous"),
            actual=e.get("actual"),
            fetched_at=self.loaded_at,
        )

    def events(self, start: datetime, end: datetime) -> list[EconomicEvent]:
        return [e for e in self._events if start <= e.scheduled_at < end]

    def health(self, now: datetime) -> CalendarHealth:
        return CalendarHealth(
            True,
            self.loaded_at,
            f"sample data from {self.path.name if self.path else 'memory'}; not real upcoming news",
        )


FOREX_FACTORY_URL = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"
_FF_IMPACT = {"high": Impact.HIGH, "medium": Impact.MEDIUM, "low": Impact.LOW}


def _http_get_json(url: str) -> list[dict]:
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (urlt-FX calendar)"})
    with urllib.request.urlopen(req, timeout=20) as resp:  # noqa: S310 - fixed https URL
        return json.loads(resp.read().decode("utf-8"))


class ForexFactoryCalendarProvider:
    """This week's events from Forex Factory's public JSON feed.

    The feed is rate limited, so it is fetched at most every ``refresh`` and the last good copy is
    kept when a refresh fails. Holidays and unknown impact levels are skipped.
    """

    name = "forexfactory"
    origin = EventOrigin.PROVIDER

    def __init__(
        self,
        url: str = FOREX_FACTORY_URL,
        refresh: timedelta = timedelta(hours=1),
        fetch: Callable[[str], list[dict]] = _http_get_json,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.url, self.refresh, self._fetch, self._clock = url, refresh, fetch, clock
        self._events: list[EconomicEvent] = []
        self.last_fetch: datetime | None = None
        self.last_error: str | None = None
        self._lock = threading.Lock()

    def _parse(self, e: dict, fetched_at: datetime) -> EconomicEvent | None:
        impact = _FF_IMPACT.get(str(e.get("impact", "")).lower())
        currency = str(e.get("country", "")).upper()
        if impact is None or len(currency) != 3 or not e.get("date"):
            return None
        ts = datetime.fromisoformat(str(e["date"])).astimezone(UTC)
        title = str(e.get("title", "")).strip()
        key = hashlib.sha1(f"{currency}|{title}|{ts.isoformat()}".encode()).hexdigest()[:16]
        return EconomicEvent(
            event_id=f"ff-{key}",
            currency=currency,
            name=title,
            scheduled_at=ts,
            impact=impact,
            provider=self.name,
            origin=EventOrigin.PROVIDER,
            forecast=e.get("forecast") or None,
            previous=e.get("previous") or None,
            actual=e.get("actual") or None,
            fetched_at=fetched_at,
        )

    def _refresh_if_due(self) -> None:
        now = self._clock()
        with self._lock:
            if self.last_fetch is not None and now - self.last_fetch < self.refresh:
                return
            try:
                raw = self._fetch(self.url)
            except Exception as exc:  # noqa: BLE001 - keep serving the last good copy
                self.last_error = f"{type(exc).__name__}: {exc}"
                if self.last_fetch is None:
                    raise CalendarUnavailable(f"calendar feed unavailable: {self.last_error}") from exc
                return
            parsed = [self._parse(e, now) for e in raw if isinstance(e, dict)]
            self._events = [e for e in parsed if e is not None]
            self.last_fetch, self.last_error = now, None

    def events(self, start: datetime, end: datetime) -> list[EconomicEvent]:
        self._refresh_if_due()
        return [e for e in self._events if start <= e.scheduled_at < end]

    def health(self, now: datetime) -> CalendarHealth:
        try:
            self._refresh_if_due()
        except CalendarUnavailable as exc:
            return CalendarHealth(False, None, str(exc))
        high = sum(1 for e in self._events if e.impact is Impact.HIGH)
        detail = f"Forex Factory: {len(self._events)} events this week ({high} high-impact)"
        if self.last_error:
            detail += (
                f"; last refresh failed ({self.last_error}), using copy from {self.last_fetch:%H:%M} UTC"
            )
        return CalendarHealth(True, self.last_fetch, detail)


class UnconfiguredCalendarProvider:
    name = "unconfigured"
    origin = EventOrigin.PROVIDER

    def events(self, start: datetime, end: datetime) -> list[EconomicEvent]:
        raise CalendarUnavailable("no economic-calendar provider is configured")

    def health(self, now: datetime) -> CalendarHealth:
        return CalendarHealth(False, None, "no economic-calendar provider is configured")
