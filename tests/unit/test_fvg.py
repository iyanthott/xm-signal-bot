from __future__ import annotations

import pandas as pd

from trading_signal_bot.indicators.fvg import bearish_fvg_present, bullish_fvg_present


def test_bullish_fvg_present_true() -> None:
    high = pd.Series([5, 10, 6, 7, 8], dtype=float)
    low = pd.Series([4, 9, 5, 10, 9], dtype=float)
    assert bullish_fvg_present(high, low, lookback=10) is True


def test_bullish_fvg_present_false_no_gap() -> None:
    high = pd.Series([5, 6, 5, 6, 5], dtype=float)
    low = pd.Series([3, 4, 3, 4, 3], dtype=float)
    assert bullish_fvg_present(high, low, lookback=10) is False


def test_bullish_fvg_present_false_when_filled() -> None:
    high = pd.Series([5, 10, 6, 7, 8, 3], dtype=float)
    low = pd.Series([4, 9, 5, 10, 9, 2], dtype=float)
    assert bullish_fvg_present(high, low, lookback=10) is False


def test_bearish_fvg_present_true() -> None:
    high = pd.Series([8, 7, 9, 6, 3], dtype=float)
    low = pd.Series([9, 5, 10, 7, 6], dtype=float)
    assert bearish_fvg_present(high, low, lookback=10) is True


def test_bearish_fvg_present_false_no_gap() -> None:
    high = pd.Series([5, 4, 5, 4, 5], dtype=float)
    low = pd.Series([3, 2, 3, 2, 3], dtype=float)
    assert bearish_fvg_present(high, low, lookback=10) is False


def test_bearish_fvg_present_false_when_filled() -> None:
    high = pd.Series([8, 7, 9, 6, 3, 11], dtype=float)
    low = pd.Series([9, 5, 10, 7, 6, 2], dtype=float)
    assert bearish_fvg_present(high, low, lookback=10) is False
