"""
Confluence engine: combines SMC, candlesticks, S/R, and FVG analysis into a
single scored Setup. This is the "brain" the rest of the system consumes -
main.py calls evaluate_symbol() once per symbol/timeframe per scan cycle.

Confidence weighting (sums to 1.0):
  structure break (BOS/CHoCH) aligned .......... 0.22
  liquidity grab aligned ........................ 0.18
  order block confluence ........................ 0.15
  unfilled FVG in direction ..................... 0.15
  premium/discount alignment .................... 0.10
  S/R level confluence .......................... 0.10
  candlestick confirmation ...................... 0.05
  killzone timing ............................... 0.05

Only setups scoring >= config.FVG_MIN_CONFIDENCE are returned.
"""
from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional, List
import pandas as pd
import numpy as np

from . import smc, candlesticks, support_resistance as sr, fvg as fvg_mod
from .. import config


@dataclass
class Setup:
    symbol: str
    timeframe: str
    direction: str          # "bullish" (buy) | "bearish" (sell)
    entry: float
    stop_loss: float
    take_profit: float
    confidence: float
    rr: float
    reasoning: str
    factors: dict = field(default_factory=dict)
    generated_at: Optional[datetime] = None


def _atr(df: pd.DataFrame, period: int = 14) -> float:
    high, low, close = df["high"], df["low"], df["close"]
    prev_close = close.shift(1)
    tr = pd.concat([
        (high - low),
        (high - prev_close).abs(),
        (low - prev_close).abs(),
    ], axis=1).max(axis=1)
    return float(tr.rolling(period).mean().iloc[-1])


def evaluate_symbol(df: pd.DataFrame, symbol: str, timeframe: str,
                     now_hour_utc: Optional[int] = None) -> Optional[Setup]:
    """
    df must have columns: open, high, low, close (oldest -> newest, integer index).
    Returns None if no setup clears the confidence floor.
    """
    if len(df) < 30:
        return None

    swings = smc.find_swing_points(df)
    breaks = smc.detect_bos_choch(df, swings)
    grabs = smc.detect_liquidity_grab(df, swings)
    obs = smc.detect_order_blocks(df, breaks)
    zone = smc.premium_discount_zone(df)
    levels = sr.find_levels(df)
    gaps = fvg_mod.detect_fvgs(df)
    patterns = candlesticks.scan_patterns(df.tail(3))

    current_price = float(df["close"].iloc[-1])
    atr = _atr(df) or (current_price * 0.001)

    # Determine candidate direction from the most recent structure break / grab
    last_break = breaks[-1] if breaks else None
    last_grab = grabs[-1] if grabs and grabs[-1].index >= len(df) - 5 else None

    direction = None
    if last_grab is not None:
        direction = last_grab.direction
    elif last_break is not None:
        direction = last_break.direction
    if direction is None:
        return None

    factors = {}
    score = 0.0

    # 1. structure break aligned
    if last_break is not None and last_break.direction == direction:
        score += 0.22
        factors["structure_break"] = f"{last_break.kind} confirming {direction} structure"

    # 2. liquidity grab aligned
    if last_grab is not None and last_grab.direction == direction:
        score += 0.18
        factors["liquidity_grab"] = f"swept liquidity at {last_grab.swept_level:.5f} then rejected"

    # 3. order block confluence - price currently inside/near a same-direction OB
    relevant_obs = [ob for ob in obs if ob.direction == direction]
    ob_hit = None
    for ob in reversed(relevant_obs):
        if ob.bottom - atr * 0.25 <= current_price <= ob.top + atr * 0.25:
            ob_hit = ob
            break
    if ob_hit is not None:
        score += 0.15
        factors["order_block"] = f"price reacting inside {direction} order block"

    # 4. unfilled FVG in direction
    fvg_direction = "bullish" if direction == "bullish" else "bearish"
    fvg_hit = fvg_mod.most_relevant_unfilled_fvg(gaps, current_price, direction=fvg_direction)
    if fvg_hit is not None:
        score += 0.15
        factors["fvg"] = f"entry inside {fvg_direction} FVG retrace"

    # 5. premium/discount alignment (longs from discount, shorts from premium)
    if (direction == "bullish" and zone["zone"] == "discount") or \
       (direction == "bearish" and zone["zone"] == "premium"):
        score += 0.10
        factors["zone"] = f"price in {zone['zone']} of recent range"

    # 6. S/R confluence
    level = sr.nearest_level(levels, current_price)
    if level is not None and sr.distance_to_level_pct(level, current_price) <= 0.002:
        score += 0.10
        factors["support_resistance"] = f"{level.touches}-touch level nearby ({level.kind})"

    # 7. candlestick confirmation on the most recent candle
    last_pattern_row = patterns.iloc[-1]
    bullish_patterns = ["dragonfly_doji", "pin_bar_bullish", "bullish_engulfing"]
    bearish_patterns = ["gravestone_doji", "pin_bar_bearish", "bearish_engulfing"]
    check_list = bullish_patterns if direction == "bullish" else bearish_patterns
    matched = [p for p in check_list if p in last_pattern_row and bool(last_pattern_row[p])]
    if matched:
        score += 0.05
        factors["candlestick"] = f"{matched[0].replace('_', ' ')} on trigger candle"

    # 8. killzone timing (bonus only, never disqualifying)
    if now_hour_utc is not None:
        in_zone = smc.is_in_killzone(now_hour_utc, config.LONDON_KILLZONE_UTC) or \
                  smc.is_in_killzone(now_hour_utc, config.NEWYORK_KILLZONE_UTC)
        if in_zone:
            score += 0.05
            factors["timing"] = "inside London/NY killzone"

    score = round(min(score, 1.0), 3)
    if score < config.FVG_MIN_CONFIDENCE:
        return None

    # --- Entry / SL / TP construction ---
    entry = current_price
    buffer = atr * 0.15

    if direction == "bullish":
        base_low = ob_hit.bottom if ob_hit else (last_grab.swept_level if last_grab else entry - atr)
        stop_loss = base_low - buffer
        risk = entry - stop_loss
    else:
        base_high = ob_hit.top if ob_hit else (last_grab.swept_level if last_grab else entry + atr)
        stop_loss = base_high + buffer
        risk = stop_loss - entry

    if risk <= 0:
        return None

    # RR scales with confidence between configured min/max
    conf_span = max(config.RISK_SCALING_CONFIDENCE_CEIL - config.RISK_SCALING_CONFIDENCE_FLOOR, 1e-6)
    conf_norm = min(max((score - config.RISK_SCALING_CONFIDENCE_FLOOR) / conf_span, 0), 1)
    rr = config.TP_RR_MIN + conf_norm * (config.TP_RR_MAX - config.TP_RR_MIN)
    rr = round(rr, 2)

    take_profit = entry + risk * rr if direction == "bullish" else entry - risk * rr

    reasoning = _build_reasoning(direction, factors)

    return Setup(
        symbol=symbol, timeframe=timeframe, direction=direction,
        entry=round(entry, 5), stop_loss=round(stop_loss, 5), take_profit=round(take_profit, 5),
        confidence=score, rr=rr, reasoning=reasoning, factors=factors,
    )


def _build_reasoning(direction: str, factors: dict) -> str:
    """Jarvis-toned, first-person, one or two sentences - this is the text
    that flows straight into the app's setup card and push notification."""
    bias = "bullish" if direction == "bullish" else "bearish"
    pieces = list(factors.values())
    if not pieces:
        return f"Confluence forming toward a {bias} bias, sir."
    lead = pieces[0][0].upper() + pieces[0][1:]
    rest = pieces[1:3]  # keep it readable - don't list every factor
    tail = f" — {'; '.join(rest)}." if rest else "."
    return f"{lead}{tail}"
