from __future__ import annotations

import pandas as pd

from trading_signal_bot.indicators.market_structure import bearish_mss, bullish_mss


def test_bullish_mss_true() -> None:
    high = pd.Series([5, 6, 5, 4, 3, 4, 5, 8], dtype=float)
    close = pd.Series([5, 6, 5, 4, 3, 4, 5, 8], dtype=float)
    assert bullish_mss(high, close, left=1, right=1, max_lookback=20) is True


def test_bullish_mss_false_no_pivot() -> None:
    high = pd.Series([5.0, 5.0, 5.0])
    close = pd.Series([5.0, 5.0, 5.0])
    assert bullish_mss(high, close, left=1, right=1, max_lookback=20) is False


def test_bullish_mss_false_close_below_swing_high() -> None:
    high = pd.Series([5, 6, 5, 4, 3, 4, 5, 5.5], dtype=float)
    close = pd.Series([5, 6, 5, 4, 3, 4, 5, 5.5], dtype=float)
    assert bullish_mss(high, close, left=1, right=1, max_lookback=20) is False


def test_bearish_mss_true() -> None:
    low = pd.Series([5, 4, 5, 6, 7, 6, 5, 2], dtype=float)
    close = pd.Series([5, 4, 5, 6, 7, 6, 5, 2], dtype=float)
    assert bearish_mss(low, close, left=1, right=1, max_lookback=20) is True


def test_bearish_mss_false_close_above_swing_low() -> None:
    low = pd.Series([5, 4, 5, 6, 7, 6, 5, 4.5], dtype=float)
    close = pd.Series([5, 4, 5, 6, 7, 6, 5, 4.5], dtype=float)
    assert bearish_mss(low, close, left=1, right=1, max_lookback=20) is False
