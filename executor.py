"""
Executor: owns the lifecycle of a detected setup from "notify" through to
either user-approval, user-rejection, or timer-expiry auto-execution.
Also owns close-all-positions (called only after the app's confirmation
step has already happened - this layer trusts the caller).
"""
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Callable, Dict, Optional
import uuid

from .analysis.confluence import Setup
from . import risk_manager as rm
from . import journal
from . import config


@dataclass
class PendingSetup:
    id: str
    setup: Setup
    lot_size: float
    created_at: datetime
    expires_at: datetime
    status: str = "pending"   # "pending" | "approved" | "rejected" | "auto_executed" | "invalidated"


class Executor:
    """
    `mt5_client` must expose place_order()/close_all_positions() (see
    mt5_client.MT5Client). `notify_fn` is called with (PendingSetup) whenever
    a new setup needs to reach the user - wire this to backend/notifications.py.
    `invalidated_fn(setup) -> bool` lets you plug in a live check (e.g. "has
    price already blown past the stop-loss level") to fire early instead of
    waiting out the full timer.
    """

    def __init__(self, mt5_client, notify_fn: Callable[[PendingSetup], None],
                 invalidated_fn: Optional[Callable[[Setup], bool]] = None):
        self.mt5_client = mt5_client
        self.notify_fn = notify_fn
        self.invalidated_fn = invalidated_fn
        self.pending: Dict[str, PendingSetup] = {}
        self._lock = threading.Lock()
        self._stop = False

    # ------------------------------------------------------------------
    def submit_setup(self, setup: Setup, lot_size: float,
                      minutes_to_next_high_impact_news: Optional[float] = None) -> PendingSetup:
        delay = rm.auto_execute_delay_minutes(setup.confidence, minutes_to_next_high_impact_news)
        now = datetime.now(timezone.utc)
        pending = PendingSetup(
            id=str(uuid.uuid4()), setup=setup, lot_size=lot_size,
            created_at=now, expires_at=now + timedelta(minutes=delay),
        )
        with self._lock:
            self.pending[pending.id] = pending
        self.notify_fn(pending)
        return pending

    def approve(self, pending_id: str) -> dict:
        with self._lock:
            pending = self.pending.get(pending_id)
            if pending is None or pending.status != "pending":
                raise ValueError("Setup not found or already resolved")
            pending.status = "approved"
        return self._execute(pending, auto=False)

    def reject(self, pending_id: str) -> None:
        with self._lock:
            pending = self.pending.get(pending_id)
            if pending is None or pending.status != "pending":
                raise ValueError("Setup not found or already resolved")
            pending.status = "rejected"

    def _execute(self, pending: PendingSetup, auto: bool) -> dict:
        s = pending.setup
        result = self.mt5_client.place_order(
            symbol=s.symbol, direction=s.direction, lot_size=pending.lot_size,
            stop_loss=s.stop_loss, take_profit=s.take_profit,
            comment="panther-ai-auto" if auto else "panther-ai-manual",
        )
        journal.log_trade_opened(
            symbol=s.symbol, direction=s.direction, entry=s.entry, stop_loss=s.stop_loss,
            take_profit=s.take_profit, lot_size=pending.lot_size, confidence=s.confidence,
            rr=s.rr, factors=s.factors, reasoning=s.reasoning, auto_executed=auto,
        )
        return result

    # ------------------------------------------------------------------
    def poll_timers(self) -> None:
        """Call this on a short interval (e.g. every 10-15s) from main.py's
        loop. Auto-executes anything past its expiry or flagged invalid,
        skips anything the journal says has been losing repeatedly with
        this exact setup fingerprint."""
        now = datetime.now(timezone.utc)
        with self._lock:
            due = [p for p in self.pending.values() if p.status == "pending" and
                   (now >= p.expires_at or (self.invalidated_fn and self.invalidated_fn(p.setup)))]

        for pending in due:
            if journal.should_skip_repeat_loss(pending.setup.symbol, pending.setup.factors):
                with self._lock:
                    pending.status = "invalidated"
                continue
            try:
                with self._lock:
                    pending.status = "auto_executed"
                self._execute(pending, auto=True)
            except Exception as e:
                with self._lock:
                    pending.status = "invalidated"
                # in production, log this properly - swallowing here only to
                # keep the polling loop alive for other pending setups
                print(f"[executor] auto-execute failed for {pending.id}: {e}")

    def close_all(self) -> list:
        """Called by the backend's /positions/close-all endpoint, which is
        itself only reachable after the app's confirmation modal has fired.
        This method does not ask for confirmation again."""
        return self.mt5_client.close_all_positions()
