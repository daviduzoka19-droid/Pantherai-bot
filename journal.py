"""
Trade journal: every decision (taken or skipped) gets logged. main.py reads
recent history back before finalizing a new decision - this is the
"reads its own journal before deciding" behaviour from the original spec,
implemented here as a simple, inspectable rule (avoid repeating a setup type
that just lost N times in a row on the same symbol) rather than a black-box
model. It's intentionally simple to start; the schema has room to grow.
"""
import sqlite3
import json
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from typing import Optional, List

from . import config


SCHEMA = """
CREATE TABLE IF NOT EXISTS trades (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    symbol TEXT NOT NULL,
    direction TEXT NOT NULL,
    entry REAL NOT NULL,
    stop_loss REAL NOT NULL,
    take_profit REAL NOT NULL,
    lot_size REAL NOT NULL,
    confidence REAL NOT NULL,
    rr REAL NOT NULL,
    factors_json TEXT,
    reasoning TEXT,
    opened_at TEXT NOT NULL,
    closed_at TEXT,
    outcome TEXT,              -- 'win' | 'loss' | 'breakeven' | NULL (still open)
    pnl REAL,
    auto_executed INTEGER NOT NULL DEFAULT 0,
    setup_type TEXT            -- a short tag, e.g. "grab+ob+fvg", used for the repeat-loss heuristic
);
CREATE INDEX IF NOT EXISTS idx_trades_symbol ON trades(symbol);
CREATE INDEX IF NOT EXISTS idx_trades_opened_at ON trades(opened_at);
"""


def _connect(db_path: Optional[str] = None) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path or config.JOURNAL_DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


def setup_type_tag(factors: dict) -> str:
    """Short fingerprint of which confluence factors fired, used to spot
    'this exact combination keeps losing on this symbol' patterns."""
    return "+".join(sorted(k for k in factors.keys()))


def log_trade_opened(symbol: str, direction: str, entry: float, stop_loss: float,
                      take_profit: float, lot_size: float, confidence: float, rr: float,
                      factors: dict, reasoning: str, auto_executed: bool,
                      db_path: Optional[str] = None) -> int:
    conn = _connect(db_path)
    with conn:
        cur = conn.execute(
            """INSERT INTO trades
               (symbol, direction, entry, stop_loss, take_profit, lot_size, confidence, rr,
                factors_json, reasoning, opened_at, auto_executed, setup_type)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (symbol, direction, entry, stop_loss, take_profit, lot_size, confidence, rr,
             json.dumps(factors), reasoning, datetime.now(timezone.utc).isoformat(),
             int(auto_executed), setup_type_tag(factors)),
        )
        trade_id = cur.lastrowid
    conn.close()
    return trade_id


def log_trade_closed(trade_id: int, outcome: str, pnl: float, db_path: Optional[str] = None) -> None:
    conn = _connect(db_path)
    with conn:
        conn.execute(
            "UPDATE trades SET closed_at=?, outcome=?, pnl=? WHERE id=?",
            (datetime.now(timezone.utc).isoformat(), outcome, pnl, trade_id),
        )
    conn.close()


def recent_trades(symbol: Optional[str] = None, limit: int = 20,
                   db_path: Optional[str] = None) -> List[sqlite3.Row]:
    conn = _connect(db_path)
    if symbol:
        rows = conn.execute(
            "SELECT * FROM trades WHERE symbol=? ORDER BY opened_at DESC LIMIT ?",
            (symbol, limit),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM trades ORDER BY opened_at DESC LIMIT ?", (limit,)
        ).fetchall()
    conn.close()
    return rows


def recent_losing_streak(symbol: str, setup_type: str, db_path: Optional[str] = None) -> int:
    """Counts how many of the MOST RECENT closed trades for this exact
    symbol+setup_type combination were losses, stopping at the first
    non-loss. Used by should_skip_repeat_loss()."""
    conn = _connect(db_path)
    rows = conn.execute(
        """SELECT outcome FROM trades
           WHERE symbol=? AND setup_type=? AND outcome IS NOT NULL
           ORDER BY closed_at DESC LIMIT ?""",
        (symbol, setup_type, config.AVOID_REPEAT_LOSS_WINDOW),
    ).fetchall()
    conn.close()
    streak = 0
    for row in rows:
        if row["outcome"] == "loss":
            streak += 1
        else:
            break
    return streak


def should_skip_repeat_loss(symbol: str, factors: dict, db_path: Optional[str] = None) -> bool:
    tag = setup_type_tag(factors)
    streak = recent_losing_streak(symbol, tag, db_path)
    return streak >= config.AVOID_REPEAT_LOSS_WINDOW


def summarize_for_context(symbol: str, db_path: Optional[str] = None) -> str:
    """A short, human-readable digest fed back to the decision layer / shown
    in the app - NOT a full data dump, just enough recent context."""
    rows = recent_trades(symbol=symbol, limit=10, db_path=db_path)
    closed = [r for r in rows if r["outcome"] is not None]
    if not closed:
        return f"No completed trade history yet for {symbol}."
    wins = sum(1 for r in closed if r["outcome"] == "win")
    total = len(closed)
    return f"Last {total} {symbol} trades: {wins} win{'s' if wins != 1 else ''}, {total - wins} other."
