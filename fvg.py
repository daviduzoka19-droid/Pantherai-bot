"""
Fair Value Gap (FVG) detection.

A bullish FVG exists where candle[i-1].high < candle[i+1].low (a gap the
market left behind during an impulsive move) - price often returns to
"fill" part of this gap before continuing. Bearish FVG is the mirror case.
"""
from dataclasses import dataclass
from typing import List, Optional
import pandas as pd


@dataclass
class FVG:
    index: int          # index of the middle candle (the impulsive one)
    top: float
    bottom: float
    direction: str       # "bullish" | "bearish"
    filled_pct: float = 0.0   # how much of the gap current price has retraced into


def detect_fvgs(df: pd.DataFrame) -> List[FVG]:
    gaps: List[FVG] = []
    for i in range(1, len(df) - 1):
        prev_candle = df.iloc[i - 1]
        next_candle = df.iloc[i + 1]

        if prev_candle["high"] < next_candle["low"]:
            gaps.append(FVG(index=i, top=float(next_candle["low"]), bottom=float(prev_candle["high"]),
                             direction="bullish"))
        elif prev_candle["low"] > next_candle["high"]:
            gaps.append(FVG(index=i, top=float(prev_candle["low"]), bottom=float(next_candle["high"]),
                             direction="bearish"))
    return gaps


def update_fill_pct(fvg: FVG, current_price: float) -> FVG:
    span = fvg.top - fvg.bottom
    if span <= 0:
        fvg.filled_pct = 1.0
        return fvg
    if fvg.direction == "bullish":
        # filled from the top down
        penetration = max(0.0, fvg.top - current_price)
    else:
        penetration = max(0.0, current_price - fvg.bottom)
    fvg.filled_pct = min(1.0, penetration / span)
    return fvg


def price_inside_fvg(fvg: FVG, price: float) -> bool:
    return fvg.bottom <= price <= fvg.top


def most_relevant_unfilled_fvg(fvgs: List[FVG], current_price: float,
                                direction: Optional[str] = None,
                                max_fill_pct: float = 0.5) -> Optional[FVG]:
    """
    Picks the most recent FVG matching `direction` (if given) that isn't
    already mostly filled - this is the retrace zone the confluence engine
    looks for as an entry trigger.
    """
    candidates = [f for f in fvgs if direction is None or f.direction == direction]
    for f in candidates:
        update_fill_pct(f, current_price)
    candidates = [f for f in candidates if f.filled_pct < max_fill_pct]
    if not candidates:
        return None
    return max(candidates, key=lambda f: f.index)
