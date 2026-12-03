from __future__ import annotations

import pandas as pd

from trading_signal_bot.indicators.pivots import pivot_highs, pivot_lows


def _windowed(series: pd.Series, max_lookback: int) -> pd.Series:
    n = len(series)
    start = max(0, n - max_lookback)
    return series.iloc[start:].reset_index(drop=True)


def bullish_mss(
    high: pd.Series, close: pd.Series, left: int = 3, right: int = 3, max_lookback: int = 60
) -> bool:
    """Minor market-structure shift: the latest closed bar's close breaks above the most recent
    confirmed swing high."""
    h = _windowed(high, max_lookback)
    c = _windowed(close, max_lookback)
    highs = pivot_highs(h, left, right)
    if not highs:
        return False
    last_swing_high = float(h.iloc[highs[-1]])
    return bool(float(c.iloc[-1]) > last_swing_high)


def bearish_mss(
    low: pd.Series, close: pd.Series, left: int = 3, right: int = 3, max_lookback: int = 60
) -> bool:
    """Minor market-structure shift: the latest closed bar's close breaks below the most recent
    confirmed swing low."""
    low_w = _windowed(low, max_lookback)
    c = _windowed(close, max_lookback)
    lows = pivot_lows(low_w, left, right)
    if not lows:
        return False
    last_swing_low = float(low_w.iloc[lows[-1]])
    return bool(float(c.iloc[-1]) < last_swing_low)
