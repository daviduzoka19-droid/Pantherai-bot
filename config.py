"""
Panther AI - central configuration.

Almost every tunable in this file was a specific decision made during
planning. Where a value depends on your broker (symbol names, suffixes),
that's called out explicitly - confirm it against your MT5 "Market Watch"
list before running live.
"""
import os
from dataclasses import dataclass, field

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass  # python-dotenv not installed - fall back to real environment variables only

# ---------------------------------------------------------------------------
# BROKER SYMBOL MAPPING
# ---------------------------------------------------------------------------
# Brokers append prefixes/suffixes to raw symbol names (e.g. "XAUUSDm",
# "EURUSD.a", "GBPUSDpro"). Set this once to match your broker's convention
# and every symbol below is built from it automatically. Check your MT5
# Market Watch (right-click -> Show All) to find your broker's exact suffix.
SYMBOL_SUFFIX = os.getenv("MT5_SYMBOL_SUFFIX", "")   # e.g. "m" for many Exness-style accounts
SYMBOL_PREFIX = os.getenv("MT5_SYMBOL_PREFIX", "")


def sym(base: str) -> str:
    return f"{SYMBOL_PREFIX}{base}{SYMBOL_SUFFIX}"


# ---------------------------------------------------------------------------
# INSTRUMENTS
# ---------------------------------------------------------------------------
FOREX_PAIRS = [sym(s) for s in ["EURUSD", "GBPUSD", "AUDUSD", "NZDUSD", "EURJPY", "GBPJPY"]]

METALS = [sym(s) for s in ["XAUUSD", "XAGUSD", "XAUEUR", "XAUJPY", "XAUGBP"]]

CRYPTO = [sym(s) for s in ["BTCUSD"]]

# Indices: broker symbol *names* for indices vary enormously (e.g. "US30",
# "US30.cash", "DJ30"). Rather than hardcode names that will likely be wrong
# for your broker, INDEX_EXCLUDE_KEYWORDS is used against the live symbol
# list pulled from MT5 at startup (see mt5_client.list_index_symbols) so
# Boom/Crash synthetics are filtered out regardless of naming.
INDEX_EXCLUDE_KEYWORDS = ["boom", "crash"]

ALL_CONFIGURED_SYMBOLS = FOREX_PAIRS + METALS + CRYPTO  # indices added dynamically at runtime

TIMEFRAMES = ["M3", "M5", "H4"]

# ---------------------------------------------------------------------------
# CURRENCY CORRELATION GROUPS (for correlation-risk cap)
# ---------------------------------------------------------------------------
# Built automatically: any symbol containing the currency code counts toward
# that currency's exposure count. XAU is treated as its own "currency" too,
# since XAUUSD/XAUEUR/XAUJPY/XAUGBP all share gold-price risk.
CURRENCY_CODES = ["USD", "EUR", "GBP", "JPY", "AUD", "NZD", "XAU", "XAG", "BTC"]
MAX_CONCURRENT_PER_CURRENCY = 3   # e.g. no more than 3 open trades all touching EUR

# ---------------------------------------------------------------------------
# RISK MANAGEMENT
# ---------------------------------------------------------------------------
BASE_RISK_PCT = 0.01          # 1% base risk per trade
MAX_RISK_PCT = 0.02           # ceiling even for very high-confidence setups
RISK_SCALING_CONFIDENCE_FLOOR = 0.70   # below this, setups aren't taken at all
RISK_SCALING_CONFIDENCE_CEIL = 0.95    # confidence at/above this gets MAX_RISK_PCT

TP_RR_MIN = 2.0                # take-profit floor, in R-multiples
TP_RR_MAX = 10.0               # take-profit ceiling, in R-multiples

MAX_OPEN_TRADES = 10
MIN_CONCURRENT_CAPACITY = 2    # bot must be *able* to hold >=2 at once, not forced to

LOT_SIZE_MIN = 0.02
LOT_SIZE_MAX = 100.0
LOT_SIZE_STEP = 0.01

DAILY_DRAWDOWN_LIMIT_PCT = -0.05     # stop opening new trades past -5% for the day
WEEKLY_DRAWDOWN_LIMIT_PCT = -0.10    # -10% for the week

FVG_MIN_CONFIDENCE = 0.70

# ---------------------------------------------------------------------------
# NEWS
# ---------------------------------------------------------------------------
NEWS_BUFFER_MINUTES_BEFORE = 15
NEWS_BUFFER_MINUTES_AFTER = 15
NEWS_HIGH_IMPACT_ONLY = True
NEWS_NOTIFY_MINUTES_AHEAD = [60, 15]   # send a heads-up at both marks

# ---------------------------------------------------------------------------
# EXECUTION TIMER (notify -> auto-execute window)
# ---------------------------------------------------------------------------
AUTO_EXECUTE_MAX_MINUTES = 15
AUTO_EXECUTE_MIN_MINUTES = 5
# When high-impact news lands inside what would normally be the auto-execute
# window, the window is compressed toward AUTO_EXECUTE_MIN_MINUTES so a stale
# approval can't fire into a volatility spike.

# ---------------------------------------------------------------------------
# WEEKEND GAP PROTECTION (indices & metals)
# ---------------------------------------------------------------------------
WEEKEND_GUARD_HOURS_BEFORE_CLOSE = 3   # no new index/metal entries in the last 3h before weekly close
WEEKEND_GUARD_SIZE_MULTIPLIER = 0.5    # if a position is already open into that window, treat size as half-weight for risk purposes

# ---------------------------------------------------------------------------
# KILLZONES (UTC hours) - used as a confluence factor, not a hard filter
# ---------------------------------------------------------------------------
LONDON_KILLZONE_UTC = (7, 10)
NEWYORK_KILLZONE_UTC = (12, 15)

# ---------------------------------------------------------------------------
# JOURNAL / LEARNING
# ---------------------------------------------------------------------------
JOURNAL_DB_PATH = os.getenv("PANTHER_JOURNAL_DB", "panther_journal.sqlite3")
AVOID_REPEAT_LOSS_WINDOW = 3    # if the same symbol+setup-type lost N times in a row recently, skip it once

# ---------------------------------------------------------------------------
# MT5 CONNECTION (filled from environment / .env - see .env.example)
# ---------------------------------------------------------------------------
MT5_LOGIN = os.getenv("MT5_LOGIN")
MT5_PASSWORD = os.getenv("MT5_PASSWORD")
MT5_SERVER = os.getenv("MT5_SERVER")
MT5_TERMINAL_PATH = os.getenv("MT5_TERMINAL_PATH")  # optional, only needed if MT5 isn't found automatically

ACCOUNT_IS_DEMO = os.getenv("PANTHER_DEMO", "true").lower() == "true"


@dataclass
class RiskState:
    """Runtime risk tracking, reset daily/weekly by the scheduler in main.py."""
    daily_pnl_pct: float = 0.0
    weekly_pnl_pct: float = 0.0
    trading_halted_today: bool = False
    trading_halted_week: bool = False
    open_positions_by_currency: dict = field(default_factory=dict)
