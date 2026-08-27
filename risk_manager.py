"""
Risk manager: every rule agreed on during planning lives here as a small,
independently-testable function. main.py calls these in sequence before
ever notifying about (let alone executing) a setup.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Dict, List, Optional
import math

from . import config


# ---------------------------------------------------------------------------
# POSITION SIZING
# ---------------------------------------------------------------------------
def confidence_to_risk_pct(confidence: float) -> float:
    """Scales risk between BASE_RISK_PCT and MAX_RISK_PCT based on confidence."""
    floor, ceil = config.RISK_SCALING_CONFIDENCE_FLOOR, config.RISK_SCALING_CONFIDENCE_CEIL
    span = max(ceil - floor, 1e-6)
    norm = min(max((confidence - floor) / span, 0), 1)
    return config.BASE_RISK_PCT + norm * (config.MAX_RISK_PCT - config.BASE_RISK_PCT)


def position_size(account_balance: float, confidence: float, entry: float, stop_loss: float,
                   point_value_per_lot: float, point_size: float) -> float:
    """
    point_value_per_lot: account-currency value of a 1.0-lot move of one
        `point_size` (pull this from mt5.symbol_info(symbol) - it varies by
        symbol and is NOT the same for XAUUSD vs EURUSD vs a crypto CFD).
    point_size: the symbol's point size (e.g. 0.01 for XAUUSD, 0.0001 for EURUSD).
    """
    risk_pct = confidence_to_risk_pct(confidence)
    risk_amount = account_balance * risk_pct
    stop_distance = abs(entry - stop_loss)
    if stop_distance <= 0 or point_value_per_lot <= 0:
        return config.LOT_SIZE_MIN

    points_at_risk = stop_distance / point_size
    raw_lots = risk_amount / (points_at_risk * point_value_per_lot)

    # snap to LOT_SIZE_STEP and clamp to configured bounds
    stepped = math.floor(raw_lots / config.LOT_SIZE_STEP) * config.LOT_SIZE_STEP
    clamped = min(max(stepped, config.LOT_SIZE_MIN), config.LOT_SIZE_MAX)
    return round(clamped, 2)


# ---------------------------------------------------------------------------
# CORRELATION CAP
# ---------------------------------------------------------------------------
def currencies_in_symbol(symbol: str) -> List[str]:
    s = symbol.upper()
    return [c for c in config.CURRENCY_CODES if c in s]


def correlation_cap_allows(open_symbols: List[str], candidate_symbol: str,
                            max_per_currency: int = None) -> bool:
    """
    Blocks a new trade if opening it would push any shared currency's
    concurrent-trade count past the cap. This is the fix for the "6-7
    trades that are really the same EUR bet" problem flagged during review.
    """
    max_per_currency = max_per_currency or config.MAX_CONCURRENT_PER_CURRENCY
    candidate_currencies = currencies_in_symbol(candidate_symbol)
    for currency in candidate_currencies:
        count = sum(1 for s in open_symbols if currency in currencies_in_symbol(s))
        if count >= max_per_currency:
            return False
    return True


# ---------------------------------------------------------------------------
# DRAWDOWN CIRCUIT BREAKER
# ---------------------------------------------------------------------------
def drawdown_breaker_allows(daily_pnl_pct: float, weekly_pnl_pct: float) -> Dict[str, bool]:
    return {
        "daily_ok": daily_pnl_pct > config.DAILY_DRAWDOWN_LIMIT_PCT,
        "weekly_ok": weekly_pnl_pct > config.WEEKLY_DRAWDOWN_LIMIT_PCT,
    }


def can_open_new_trade(daily_pnl_pct: float, weekly_pnl_pct: float,
                        open_symbols: List[str], candidate_symbol: str) -> bool:
    dd = drawdown_breaker_allows(daily_pnl_pct, weekly_pnl_pct)
    if not (dd["daily_ok"] and dd["weekly_ok"]):
        return False
    if len(open_symbols) >= config.MAX_OPEN_TRADES:
        return False
    if not correlation_cap_allows(open_symbols, candidate_symbol):
        return False
    return True


# ---------------------------------------------------------------------------
# NEWS WINDOW
# ---------------------------------------------------------------------------
@dataclass
class NewsEvent:
    name: str
    time_utc: datetime
    impact: str  # "high" | "medium" | "low"
    currency: str = ""


def in_news_buffer(now: datetime, events: List[NewsEvent],
                    before_minutes: int = None, after_minutes: int = None,
                    high_impact_only: bool = None) -> Optional[NewsEvent]:
    """Returns the blocking event if `now` falls inside any event's buffer window, else None."""
    before_minutes = before_minutes if before_minutes is not None else config.NEWS_BUFFER_MINUTES_BEFORE
    after_minutes = after_minutes if after_minutes is not None else config.NEWS_BUFFER_MINUTES_AFTER
    high_impact_only = config.NEWS_HIGH_IMPACT_ONLY if high_impact_only is None else high_impact_only

    for ev in events:
        if high_impact_only and ev.impact != "high":
            continue
        window_start = ev.time_utc - timedelta(minutes=before_minutes)
        window_end = ev.time_utc + timedelta(minutes=after_minutes)
        if window_start <= now <= window_end:
            return ev
    return None


# ---------------------------------------------------------------------------
# WEEKEND GAP GUARD (indices & metals)
# ---------------------------------------------------------------------------
def weekend_guard_active(now: datetime, market_close_utc: datetime) -> bool:
    """True when we're within the configured window before Friday's close."""
    guard_start = market_close_utc - timedelta(hours=config.WEEKEND_GUARD_HOURS_BEFORE_CLOSE)
    return guard_start <= now < market_close_utc


# ---------------------------------------------------------------------------
# AUTO-EXECUTE TIMER
# ---------------------------------------------------------------------------
def auto_execute_delay_minutes(confidence: float, minutes_to_next_high_impact_news: Optional[float]) -> int:
    """
    Base delay scales down slightly as confidence rises (higher conviction
    -> shorter grace period is reasonable, but we keep it modest since the
    real goal is "don't let a good setup expire", not "rush the user").
    If high-impact news lands inside what would be the window, compress
    toward the minimum so a stale approval can't fire into a volatility spike.
    """
    span = config.AUTO_EXECUTE_MAX_MINUTES - config.AUTO_EXECUTE_MIN_MINUTES
    base = config.AUTO_EXECUTE_MAX_MINUTES - span * min(max(confidence, 0), 1) * 0.5
    if minutes_to_next_high_impact_news is not None and minutes_to_next_high_impact_news < base:
        base = max(config.AUTO_EXECUTE_MIN_MINUTES, minutes_to_next_high_impact_news - 1)
    return int(round(min(max(base, config.AUTO_EXECUTE_MIN_MINUTES), config.AUTO_EXECUTE_MAX_MINUTES)))
