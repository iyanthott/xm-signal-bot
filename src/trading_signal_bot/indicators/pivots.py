from __future__ import annotations

import pandas as pd


def pivot_lows(series: pd.Series, left: int = 3, right: int = 3) -> list[int]:
    """Positions of confirmed swing lows: strictly the lowest value in a left+right bar window."""
    idx: list[int] = []
    n = len(series)
    for i in range(left, n - right):
        window = series.iloc[i - left : i + right + 1]
        if series.iloc[i] == window.min() and (window == series.iloc[i]).sum() == 1:
            idx.append(i)
    return idx


def pivot_highs(series: pd.Series, left: int = 3, right: int = 3) -> list[int]:
    """Positions of confirmed swing highs: strictly the highest value in a left+right bar window."""
    idx: list[int] = []
    n = len(series)
    for i in range(left, n - right):
        window = series.iloc[i - left : i + right + 1]
        if series.iloc[i] == window.max() and (window == series.iloc[i]).sum() == 1:
            idx.append(i)
    return idx
