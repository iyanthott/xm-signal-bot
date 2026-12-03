from __future__ import annotations

import pandas as pd


def bullish_fvg_present(high: pd.Series, low: pd.Series, lookback: int = 20) -> bool:
    """True if an unfilled bullish Fair Value Gap (candle[i-2].high < candle[i].low) formed within
    the last `lookback` closed bars."""
    n = len(high)
    if n < 3:
        return False
    start = max(2, n - lookback)
    for i in range(start, n):
        gap_low = float(high.iloc[i - 2])
        gap_high = float(low.iloc[i])
        if gap_low < gap_high:
            filled = bool((low.iloc[i + 1 :] <= gap_low).any()) if i + 1 < n else False
            if not filled:
                return True
    return False


def bearish_fvg_present(high: pd.Series, low: pd.Series, lookback: int = 20) -> bool:
    """True if an unfilled bearish Fair Value Gap (candle[i-2].low > candle[i].high) formed within
    the last `lookback` closed bars."""
    n = len(low)
    if n < 3:
        return False
    start = max(2, n - lookback)
    for i in range(start, n):
        gap_high = float(low.iloc[i - 2])
        gap_low = float(high.iloc[i])
        if gap_high > gap_low:
            filled = bool((high.iloc[i + 1 :] >= gap_high).any()) if i + 1 < n else False
            if not filled:
                return True
    return False
