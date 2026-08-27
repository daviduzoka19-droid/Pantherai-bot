"""
Candlestick pattern detection. Each function takes a single-row Series
(one candle: open/high/low/close) and returns bool, plus a scan_patterns()
helper that labels a whole DataFrame at once.
"""
import pandas as pd


def _body(c) -> float:
    return abs(c["close"] - c["open"])


def _range(c) -> float:
    return c["high"] - c["low"]


def _upper_wick(c) -> float:
    return c["high"] - max(c["open"], c["close"])


def _lower_wick(c) -> float:
    return min(c["open"], c["close"]) - c["low"]


def is_dragonfly_doji(c, body_ratio_max: float = 0.1) -> bool:
    """Tiny body at the TOP of the range, long lower wick, negligible upper wick.
    Bullish reversal signal, especially at support / after a downtrend."""
    r = _range(c)
    if r == 0:
        return False
    return (_body(c) / r <= body_ratio_max) and (_lower_wick(c) / r >= 0.6) and (_upper_wick(c) / r <= 0.1)


def is_gravestone_doji(c, body_ratio_max: float = 0.1) -> bool:
    """Tiny body at the BOTTOM of the range, long upper wick. Bearish reversal
    signal, especially at resistance / after an uptrend."""
    r = _range(c)
    if r == 0:
        return False
    return (_body(c) / r <= body_ratio_max) and (_upper_wick(c) / r >= 0.6) and (_lower_wick(c) / r <= 0.1)


def is_pin_bar_bullish(c, wick_ratio: float = 0.66) -> bool:
    r = _range(c)
    if r == 0:
        return False
    return _lower_wick(c) / r >= wick_ratio and c["close"] > c["open"]


def is_pin_bar_bearish(c, wick_ratio: float = 0.66) -> bool:
    r = _range(c)
    if r == 0:
        return False
    return _upper_wick(c) / r >= wick_ratio and c["close"] < c["open"]


def is_bullish_engulfing(prev, curr) -> bool:
    return (prev["close"] < prev["open"] and curr["close"] > curr["open"]
            and curr["close"] >= prev["open"] and curr["open"] <= prev["close"])


def is_bearish_engulfing(prev, curr) -> bool:
    return (prev["close"] > prev["open"] and curr["close"] < curr["open"]
            and curr["close"] <= prev["open"] and curr["open"] >= prev["close"])


def is_inside_bar(prev, curr) -> bool:
    """Consolidation / indecision candle - useful as a 'wait' signal rather
    than a trade trigger on its own."""
    return curr["high"] <= prev["high"] and curr["low"] >= prev["low"]


PATTERN_FUNCS_SINGLE = {
    "dragonfly_doji": is_dragonfly_doji,
    "gravestone_doji": is_gravestone_doji,
    "pin_bar_bullish": is_pin_bar_bullish,
    "pin_bar_bearish": is_pin_bar_bearish,
}
PATTERN_FUNCS_PAIR = {
    "bullish_engulfing": is_bullish_engulfing,
    "bearish_engulfing": is_bearish_engulfing,
    "inside_bar": is_inside_bar,
}


def scan_patterns(df: pd.DataFrame) -> pd.DataFrame:
    """Returns a copy of df with one boolean column per pattern."""
    out = df.copy()
    for name, fn in PATTERN_FUNCS_SINGLE.items():
        out[name] = out.apply(fn, axis=1)
    for name in PATTERN_FUNCS_PAIR:
        out[name] = False
    for i in range(1, len(out)):
        prev, curr = out.iloc[i - 1], out.iloc[i]
        for name, fn in PATTERN_FUNCS_PAIR.items():
            if fn(prev, curr):
                out.iat[i, out.columns.get_loc(name)] = True
    return out
