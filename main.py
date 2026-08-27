"""
Main engine. Run standalone with: python -m engine.main
(from the project root, with your .env configured - see .env.example)

Structured as a class (PantherEngine) rather than a bare loop so
backend/main.py can construct ONE instance, run it in a background thread,
and have the API endpoints read/act on the exact same live state (pending
setups, MT5 connection, executor) rather than a second, disconnected copy.

Loop, roughly every 30s:
  1. Refresh news calendar periodically; send heads-up notifications.
  2. For each configured symbol x timeframe: pull candles, run confluence
     analysis, apply every risk-manager gate, and if everything clears,
     hand the setup to the executor (which notifies + starts the
     approve-or-auto-execute timer).
  3. Poll the executor's timers so expired/invalidated setups auto-fire.
"""
import time
import logging
import threading
from datetime import datetime, timezone
from typing import Optional, Callable, List

from . import config
from .mt5_client import MT5Client
from .analysis import confluence
from . import risk_manager as rm
from . import news_monitor
from . import journal
from .executor import Executor

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
log = logging.getLogger("panther-ai")

SCAN_INTERVAL_SECONDS = 30
NEWS_REFRESH_INTERVAL_SECONDS = 900  # 15 min


class EngineState:
    def __init__(self):
        self.daily_pnl_pct = 0.0
        self.weekly_pnl_pct = 0.0
        self.upcoming_news: List[news_monitor.NewsEvent] = []
        self.last_news_refresh: Optional[datetime] = None
        self.notified_news_marks = set()


class PantherEngine:
    def __init__(self, notification_sink: Optional[Callable[[str], None]] = None):
        """notification_sink(text) is called for every notification the
        engine wants to send (setup alerts, news heads-up). Wire this to
        backend/notifications.py's push sender; defaults to logging so the
        engine is runnable standalone without a backend attached."""
        self.client = MT5Client()
        self.state = EngineState()
        self._notify_sink = notification_sink or (lambda text: log.info(f"[NOTIFY] {text}"))
        self.executor = Executor(mt5_client=self.client, notify_fn=self._on_setup_ready)
        self._symbols: List[str] = []
        self._running = False

    # ------------------------------------------------------------------
    def connect(self):
        self.client.connect()
        log.info(f"Connected to MT5 ({'DEMO' if config.ACCOUNT_IS_DEMO else 'LIVE'} account).")
        self._symbols = self._build_symbol_universe()
        log.info(f"Trading universe ({len(self._symbols)} symbols): {self._symbols}")

    def _build_symbol_universe(self) -> List[str]:
        symbols = list(config.ALL_CONFIGURED_SYMBOLS)
        try:
            symbols += self.client.list_index_symbols()
        except Exception as e:
            log.warning(f"Could not fetch broker index list, continuing without indices: {e}")
        return symbols

    def _on_setup_ready(self, pending):
        minutes = int((pending.expires_at - pending.created_at).total_seconds() // 60)
        self._notify_sink(
            f"{pending.setup.symbol} {pending.setup.direction.upper()} setup, "
            f"{int(pending.setup.confidence * 100)}% confidence. {pending.setup.reasoning} "
            f"Auto-executing in {minutes} min unless you say otherwise, sir."
        )

    def _refresh_news(self):
        provider = news_monitor.get_provider()
        try:
            self.state.upcoming_news = provider.fetch_upcoming_events(hours_ahead=48)
        except Exception as e:
            log.warning(f"News fetch failed, continuing with stale/empty calendar: {e}")
            return
        self.state.last_news_refresh = datetime.now(timezone.utc)

        now = datetime.now(timezone.utc)
        for event in self.state.upcoming_news:
            if event.impact != "high":
                continue
            minutes_until = (event.time_utc - now).total_seconds() / 60
            for mark in config.NEWS_NOTIFY_MINUTES_AHEAD:
                key = (event.name, event.time_utc.isoformat(), mark)
                if mark - 2 <= minutes_until <= mark + 2 and key not in self.state.notified_news_marks:
                    self._notify_sink(news_monitor.build_notification_text(event, int(minutes_until)))
                    self.state.notified_news_marks.add(key)

    def _minutes_to_next_high_impact(self) -> Optional[float]:
        now = datetime.now(timezone.utc)
        highs = [e for e in self.state.upcoming_news if e.impact == "high" and e.time_utc > now]
        if not highs:
            return None
        return (min(e.time_utc for e in highs) - now).total_seconds() / 60

    # ------------------------------------------------------------------
    def tick(self):
        """Runs exactly one scan cycle. run_forever() just calls this in a
        loop - splitting it out makes the cycle independently testable."""
        refresh_needed = (self.state.last_news_refresh is None or
                           (datetime.now(timezone.utc) - self.state.last_news_refresh).total_seconds()
                           >= NEWS_REFRESH_INTERVAL_SECONDS)
        if refresh_needed:
            self._refresh_news()

        account = self.client.get_account_info()
        open_positions = self.client.get_open_positions()
        open_symbols = [p.symbol for p in open_positions]

        news_block = rm.in_news_buffer(datetime.now(timezone.utc), self.state.upcoming_news)

        for symbol in self._symbols:
            if news_block is not None:
                continue
            if not rm.can_open_new_trade(self.state.daily_pnl_pct, self.state.weekly_pnl_pct,
                                          open_symbols, symbol):
                continue

            for timeframe in config.TIMEFRAMES:
                try:
                    df = self.client.get_ohlcv(symbol, timeframe, count=300)
                except Exception as e:
                    log.debug(f"Skipping {symbol}/{timeframe}: {e}")
                    continue

                now_hour = datetime.now(timezone.utc).hour
                setup = confluence.evaluate_symbol(df, symbol, timeframe, now_hour_utc=now_hour)
                if setup is None:
                    continue
                if journal.should_skip_repeat_loss(symbol, setup.factors):
                    log.info(f"Skipping {symbol} {setup.direction} - repeat-loss guard triggered.")
                    continue

                symbol_info = self.client.get_symbol_info(symbol)
                lot = rm.position_size(
                    account_balance=account["balance"], confidence=setup.confidence,
                    entry=setup.entry, stop_loss=setup.stop_loss,
                    point_value_per_lot=symbol_info.get("trade_tick_value", 1.0),
                    point_size=symbol_info.get("point", 0.0001),
                )
                self.executor.submit_setup(
                    setup, lot_size=lot,
                    minutes_to_next_high_impact_news=self._minutes_to_next_high_impact(),
                )

        self.executor.poll_timers()

    def run_forever(self):
        self._running = True
        while self._running:
            try:
                self.tick()
            except Exception as e:
                log.exception(f"Scan cycle error (continuing): {e}")
            time.sleep(SCAN_INTERVAL_SECONDS)

    def start_background(self) -> threading.Thread:
        """For use from backend/main.py: connects and starts the scan loop
        on a daemon thread, returning immediately so FastAPI can keep
        serving requests on the main thread."""
        self.connect()
        thread = threading.Thread(target=self.run_forever, daemon=True)
        thread.start()
        return thread

    def stop(self):
        self._running = False


if __name__ == "__main__":
    engine = PantherEngine()
    engine.connect()
    engine.run_forever()
