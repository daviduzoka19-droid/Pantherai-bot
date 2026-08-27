"""
Smart Money Concepts analysis: swing structure, BOS/CHoCH, order blocks,
premium/discount zones, and liquidity-grab (stop hunt) detection.

Expects a pandas DataFrame with columns: open, high, low, close, time
(time as a tz-aware or naive datetime64 column), indexed 0..n-1 oldest->newest.
"""
from dataclasses import dataclass
from typing import List, Optional, Literal
import pandas as pd
import numpy as np

Direction = Literal["bullish", "bearish"]


@dataclass
class SwingPoint:
    index: int
    price: float
    kind: Literal["high", "low"]


@dataclass
class StructureBreak:
    index: int
    kind: Literal["BOS", "CHoCH"]
    direction: Direction
    broken_level: float


@dataclass
class OrderBlock:
    start_index: int
    end_index: int
    top: float
    bottom: float
    direction: Direction  # bullish OB = demand, bearish OB = supply


@dataclass
class LiquidityGrab:
    index: int
    swept_level: float
    direction: Direction  # direction of the REVERSAL after the sweep (i.e. the trade direction)


def find_swing_points(df: pd.DataFrame, lookback: int = 3) -> List[SwingPoint]:
    """A swing high/low is a bar whose high/low is the extreme within +/-lookback bars."""
    points: List[SwingPoint] = []
    n = len(df)
    for i in range(lookback, n - lookback):
        window_high = df["high"].iloc[i - lookback: i + lookback + 1]
        window_low = df["low"].iloc[i - lookback: i + lookback + 1]
        if df["high"].iloc[i] == window_high.max() and df["high"].iloc[i] > df["high"].iloc[i - 1]:
            points.append(SwingPoint(index=i, price=df["high"].iloc[i], kind="high"))
        if df["low"].iloc[i] == window_low.min() and df["low"].iloc[i] < df["low"].iloc[i - 1]:
            points.append(SwingPoint(index=i, price=df["low"].iloc[i], kind="low"))
    return points


def detect_bos_choch(df: pd.DataFrame, swings: Optional[List[SwingPoint]] = None,
                      lookback: int = 3) -> List[StructureBreak]:
    """
    Walks swing points in order and flags:
      - BOS (Break of Structure): price breaks a swing in the direction of
        the prevailing trend -> trend continuation.
      - CHoCH (Change of Character): price breaks a swing AGAINST the
        prevailing trend -> possible reversal.
    """
    if swings is None:
        swings = find_swing_points(df, lookback)
    highs = sorted([s for s in swings if s.kind == "high"], key=lambda s: s.index)
    lows = sorted([s for s in swings if s.kind == "low"], key=lambda s: s.index)

    breaks: List[StructureBreak] = []
    trend: Optional[Direction] = None
    last_high = None
    last_low = None

    # Merge highs/lows into one time-ordered stream and replay structure
    all_swings = sorted(swings, key=lambda s: s.index)
    for s in all_swings:
        if s.kind == "high":
            if last_high is not None and s.price > last_high.price:
                # took out a prior high
                kind = "BOS" if trend == "bullish" else "CHoCH"
                breaks.append(StructureBreak(index=s.index, kind=kind, direction="bullish",
                                              broken_level=last_high.price))
                trend = "bullish"
            last_high = s
        else:
            if last_low is not None and s.price < last_low.price:
                kind = "BOS" if trend == "bearish" else "CHoCH"
                breaks.append(StructureBreak(index=s.index, kind=kind, direction="bearish",
                                              broken_level=last_low.price))
                trend = "bearish"
            last_low = s
    return breaks


def detect_order_blocks(df: pd.DataFrame, breaks: Optional[List[StructureBreak]] = None,
                         lookback: int = 3) -> List[OrderBlock]:
    """
    A simple, widely-used definition: the last opposite-colour candle before
    an impulsive move that causes a BOS/CHoCH is the order block.
    """
    if breaks is None:
        breaks = detect_bos_choch(df, lookback=lookback)

    blocks: List[OrderBlock] = []
    for b in breaks:
        # look backwards from the break for the last candle opposite to the break direction
        search_start = max(0, b.index - 15)
        segment = df.iloc[search_start:b.index]
        if segment.empty:
            continue
        if b.direction == "bullish":
            opposite = segment[segment["close"] < segment["open"]]  # last bearish candle
        else:
            opposite = segment[segment["close"] > segment["open"]]  # last bullish candle
        if opposite.empty:
            continue
        ob_idx = opposite.index[-1]
        candle = df.loc[ob_idx]
        blocks.append(OrderBlock(
            start_index=int(ob_idx), end_index=int(ob_idx),
            top=float(max(candle["open"], candle["close"])),
            bottom=float(min(candle["open"], candle["close"])),
            direction=b.direction,
        ))
    return blocks


def premium_discount_zone(df: pd.DataFrame, lookback: int = 50) -> dict:
    """
    Splits the recent range into premium (top 50%) / equilibrium / discount
    (bottom 50%) and reports where current price sits. SMC convention: look
    for longs in discount, shorts in premium.
    """
    recent = df.iloc[-lookback:]
    high, low = recent["high"].max(), recent["low"].min()
    current = df["close"].iloc[-1]
    if high == low:
        pct = 0.5
    else:
        pct = (current - low) / (high - low)
    zone = "premium" if pct > 0.6 else "discount" if pct < 0.4 else "equilibrium"
    return {"zone": zone, "pct_of_range": round(float(pct), 3), "range_high": float(high), "range_low": float(low)}


def detect_liquidity_grab(df: pd.DataFrame, swings: Optional[List[SwingPoint]] = None,
                           lookback: int = 3, wick_reject_ratio: float = 0.5) -> List[LiquidityGrab]:
    """
    Stop-hunt / fakeout detection: price wicks beyond a prior swing high/low
    (sweeping resting liquidity) then CLOSES back on the other side, with the
    wick making up a meaningful share of the candle's range.

    Only the NEAREST still-unresolved swing point is tested per side at any
    time - once price has traded through a swing high/low (whether as a
    clean break or a grab-and-reject), that level is "resolved" and is not
    re-tested against later candles. Without this, every candle whose high
    happens to exceed some old, already-surpassed swing high in a trending
    market would spuriously register as a fresh "grab".
    """
    if swings is None:
        swings = find_swing_points(df, lookback)
    grabs: List[LiquidityGrab] = []

    recent_highs = sorted([s for s in swings if s.kind == "high"], key=lambda s: s.index)
    recent_lows = sorted([s for s in swings if s.kind == "low"], key=lambda s: s.index)
    resolved_highs, resolved_lows = set(), set()

    for i in range(len(df)):
        candle = df.iloc[i]
        candle_range = candle["high"] - candle["low"]
        if candle_range <= 0:
            continue

        candidate_highs = [s for s in recent_highs if s.index < i and s.index not in resolved_highs]
        if candidate_highs:
            sh = candidate_highs[-1]
            if candle["high"] > sh.price:
                if candle["close"] < sh.price:
                    upper_wick = candle["high"] - max(candle["open"], candle["close"])
                    if upper_wick / candle_range >= wick_reject_ratio:
                        grabs.append(LiquidityGrab(index=i, swept_level=sh.price, direction="bearish"))
                resolved_highs.add(sh.index)  # resolved either way: swept-and-held, or cleanly broken

        candidate_lows = [s for s in recent_lows if s.index < i and s.index not in resolved_lows]
        if candidate_lows:
            sl = candidate_lows[-1]
            if candle["low"] < sl.price:
                if candle["close"] > sl.price:
                    lower_wick = min(candle["open"], candle["close"]) - candle["low"]
                    if lower_wick / candle_range >= wick_reject_ratio:
                        grabs.append(LiquidityGrab(index=i, swept_level=sl.price, direction="bullish"))
                resolved_lows.add(sl.index)

    return grabs


def is_in_killzone(hour_utc: int, killzone: tuple) -> bool:
    start, end = killzone
    return start <= hour_utc < end
