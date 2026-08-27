"""
Support/Resistance detection via pivot clustering.

Finds pivot highs/lows, then clusters nearby pivots into "levels" that have
been touched multiple times - the more touches, the stronger the level.
"""
from dataclasses import dataclass
from typing import List
import pandas as pd
import numpy as np


@dataclass
class SRLevel:
    price: float
    touches: int
    kind: str  # "support" | "resistance" | "both" (flipped role over time)
    last_touch_index: int


def _find_pivots(df: pd.DataFrame, lookback: int = 2):
    highs, lows = [], []
    n = len(df)
    for i in range(lookback, n - lookback):
        h_window = df["high"].iloc[i - lookback: i + lookback + 1]
        l_window = df["low"].iloc[i - lookback: i + lookback + 1]
        if df["high"].iloc[i] == h_window.max():
            highs.append((i, df["high"].iloc[i]))
        if df["low"].iloc[i] == l_window.min():
            lows.append((i, df["low"].iloc[i]))
    return highs, lows


def find_levels(df: pd.DataFrame, lookback: int = 2, cluster_pct: float = 0.001,
                 min_touches: int = 2, max_cluster_spread_pct: float = 0.003) -> List[SRLevel]:
    """
    cluster_pct: a pivot within this fractional distance of the CURRENT
    cluster's mean gets merged into it (e.g. 0.001 = 0.1%).
    max_cluster_spread_pct: hard ceiling on how wide a merged cluster is
    allowed to get, measured end-to-end - without this, sequential
    near-neighbor merging can chain far-apart pivots into one artificially
    "strong" level. Tune both slightly wider for metals/indices than majors.
    """
    highs, lows = _find_pivots(df, lookback)
    all_pivots = [(i, p, "resistance") for i, p in highs] + [(i, p, "support") for i, p in lows]
    if not all_pivots:
        return []

    all_pivots.sort(key=lambda x: x[1])
    clusters: List[List[tuple]] = []
    current = [all_pivots[0]]
    for pivot in all_pivots[1:]:
        cluster_prices = [p[1] for p in current]
        cluster_mean = float(np.mean(cluster_prices))
        would_be_spread = (max(max(cluster_prices), pivot[1]) - min(min(cluster_prices), pivot[1]))
        spread_pct = (would_be_spread / cluster_mean) if cluster_mean else 0
        close_to_mean = cluster_mean != 0 and abs(pivot[1] - cluster_mean) / cluster_mean <= cluster_pct
        if close_to_mean and spread_pct <= max_cluster_spread_pct:
            current.append(pivot)
        else:
            clusters.append(current)
            current = [pivot]
    clusters.append(current)

    levels: List[SRLevel] = []
    for cluster in clusters:
        if len(cluster) < min_touches:
            continue
        avg_price = float(np.mean([p[1] for p in cluster]))
        kinds = set(p[2] for p in cluster)
        kind = kinds.pop() if len(kinds) == 1 else "both"
        last_idx = max(p[0] for p in cluster)
        levels.append(SRLevel(price=avg_price, touches=len(cluster), kind=kind, last_touch_index=last_idx))

    levels.sort(key=lambda l: l.touches, reverse=True)
    return levels


def nearest_level(levels: List[SRLevel], price: float) -> SRLevel | None:
    if not levels:
        return None
    return min(levels, key=lambda l: abs(l.price - price))


def distance_to_level_pct(level: SRLevel, price: float) -> float:
    if price == 0:
        return float("inf")
    return abs(level.price - price) / price
