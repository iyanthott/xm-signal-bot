from __future__ import annotations

import pandas as pd

from trading_signal_bot.indicators.pivots import pivot_highs, pivot_lows


def test_pivot_lows_basic() -> None:
    s = pd.Series([5, 4, 3, 4, 5, 6, 5, 4, 3, 4, 5], dtype=float)
    assert pivot_lows(s, left=2, right=2) == [2, 8]


def test_pivot_highs_basic() -> None:
    s = pd.Series([5, 4, 3, 4, 5, 6, 5, 4, 3, 4, 5], dtype=float)
    assert pivot_highs(s, left=2, right=2) == [5]


def test_pivot_lows_empty_when_too_short() -> None:
    s = pd.Series([1, 2, 3], dtype=float)
    assert pivot_lows(s, left=3, right=3) == []


def test_pivot_lows_none_on_flat_series() -> None:
    s = pd.Series([1.0] * 7)
    assert pivot_lows(s, left=2, right=2) == []


def test_pivot_highs_none_on_flat_series() -> None:
    s = pd.Series([1.0] * 7)
    assert pivot_highs(s, left=2, right=2) == []
