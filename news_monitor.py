"""
Economic news monitoring.

Design note: economic calendar data isn't something Anthropic gives Claude
network access to verify live, so this is built as a pluggable provider
interface with ONE concrete implementation (Finnhub's economic calendar,
which has a free tier and clear docs at https://finnhub.io/docs/api/economic-calendar).
Swap in a different provider (TradingEconomics, ForexFactory via a paid feed,
etc.) by writing a class with the same fetch_upcoming_events() signature.

You will need to get your own free API key from https://finnhub.io/register
and set FINNHUB_API_KEY in your .env - see .env.example.
"""
import os
from abc import ABC, abstractmethod
from datetime import datetime, timedelta, timezone
from typing import List, Optional
import json
import urllib.request
import urllib.error

from . import config
from .risk_manager import NewsEvent


class NewsProvider(ABC):
    @abstractmethod
    def fetch_upcoming_events(self, hours_ahead: int = 48) -> List[NewsEvent]:
        ...


class FinnhubNewsProvider(NewsProvider):
    BASE_URL = "https://finnhub.io/api/v1/calendar/economic"

    def __init__(self, api_key: Optional[str] = None):
        self.api_key = api_key or os.getenv("FINNHUB_API_KEY")

    def fetch_upcoming_events(self, hours_ahead: int = 48) -> List[NewsEvent]:
        if not self.api_key:
            raise RuntimeError(
                "FINNHUB_API_KEY not set. Get a free key at https://finnhub.io/register "
                "and add it to your .env file."
            )
        now = datetime.now(timezone.utc)
        end = now + timedelta(hours=hours_ahead)
        url = (f"{self.BASE_URL}?from={now.date()}&to={end.date()}&token={self.api_key}")

        try:
            with urllib.request.urlopen(url, timeout=10) as resp:
                data = json.loads(resp.read().decode())
        except urllib.error.URLError as e:
            raise RuntimeError(f"Could not reach Finnhub calendar API: {e}") from e

        events = []
        for item in data.get("economicCalendar", []):
            try:
                impact = _normalize_impact(item.get("impact"))
                event_time = datetime.fromisoformat(item["time"]).replace(tzinfo=timezone.utc) \
                    if "T" in item.get("time", "") else \
                    datetime.strptime(item["time"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
                if now <= event_time <= end:
                    events.append(NewsEvent(
                        name=item.get("event", "Economic release"),
                        time_utc=event_time,
                        impact=impact,
                        currency=item.get("country", ""),
                    ))
            except (KeyError, ValueError):
                continue  # skip malformed entries rather than crash the whole fetch
        return sorted(events, key=lambda e: e.time_utc)


def _normalize_impact(raw) -> str:
    if raw is None:
        return "low"
    s = str(raw).lower()
    if s in ("3", "high"):
        return "high"
    if s in ("2", "medium"):
        return "medium"
    return "low"


class StaticNewsProvider(NewsProvider):
    """Fallback/testing provider - lets you hand-feed events (e.g. from a
    manually-updated list) if you don't want to wire up a paid/free API
    right away. Useful for testing the notification and buffer-window
    logic without any network dependency."""

    def __init__(self, events: Optional[List[NewsEvent]] = None):
        self._events = events or []

    def fetch_upcoming_events(self, hours_ahead: int = 48) -> List[NewsEvent]:
        now = datetime.now(timezone.utc)
        cutoff = now + timedelta(hours=hours_ahead)
        return [e for e in self._events if now <= e.time_utc <= cutoff]


def build_notification_text(event: NewsEvent, minutes_until: int) -> str:
    """Jarvis-voiced heads-up, matching the app's established tone."""
    local_str = event.time_utc.strftime("%H:%M UTC")
    if minutes_until <= 15:
        return (f"{event.name} lands in {minutes_until} minutes, sir ({local_str}). "
                f"I've paused new entries and tightened stops on anything open.")
    return f"Heads up, sir — {event.name} is scheduled for {local_str}, about {minutes_until} minutes out."


def get_provider() -> NewsProvider:
    """Returns FinnhubNewsProvider if an API key is configured, else the
    static fallback (empty by default) so the rest of the system never
    crashes just because news isn't wired up yet."""
    if os.getenv("FINNHUB_API_KEY"):
        return FinnhubNewsProvider()
    return StaticNewsProvider()
