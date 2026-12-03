from __future__ import annotations

import pandas as pd

from trading_signal_bot.indicators.pivots import pivot_highs, pivot_lows


def _windowed(series: pd.Series, max_lookback: int) -> pd.Series:
    n = len(series)
    start = max(0, n - max_lookback)
    return series.iloc[start:].reset_index(drop=True)


def bullish_divergence(
    close: pd.Series, rsi: pd.Series, left: int = 3, right: int = 3, max_lookback: int = 60
) -> bool:
    """Regular bullish divergence: price's last two confirmed swing lows make a lower low while
    RSI makes a higher low at the same two points."""
    c = _windowed(close, max_lookback)
    r = _windowed(rsi, max_lookback)
    lows = pivot_lows(c, left, right)
    if len(lows) < 2:
        return False
    i1, i2 = lows[-2], lows[-1]
    r1, r2 = r.iloc[i1], r.iloc[i2]
    if pd.isna(r1) or pd.isna(r2):
        return False
    return bool(c.iloc[i2] < c.iloc[i1] and r2 > r1)


def bearish_divergence(
    close: pd.Series, rsi: pd.Series, left: int = 3, right: int = 3, max_lookback: int = 60
) -> bool:
    """Regular bearish divergence: price's last two confirmed swing highs make a higher high while
    RSI makes a lower high at the same two points."""
    c = _windowed(close, max_lookback)
    r = _windowed(rsi, max_lookback)
    highs = pivot_highs(c, left, right)
    if len(highs) < 2:
        return False
    i1, i2 = highs[-2], highs[-1]
    r1, r2 = r.iloc[i1], r.iloc[i2]
    if pd.isna(r1) or pd.isna(r2):
        return False
    return bool(c.iloc[i2] > c.iloc[i1] and r2 < r1)
