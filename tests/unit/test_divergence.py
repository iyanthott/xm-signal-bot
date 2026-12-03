from __future__ import annotations

import pandas as pd

from trading_signal_bot.indicators.divergence import bearish_divergence, bullish_divergence


def test_bullish_divergence_detected() -> None:
    close = pd.Series([10, 8, 10, 10, 7, 10, 10, 10, 10], dtype=float)
    rsi = pd.Series([50, 30, 50, 50, 35, 50, 50, 50, 50], dtype=float)
    assert bullish_divergence(close, rsi, left=1, right=1, max_lookback=20) is True


def test_bullish_divergence_false_when_rsi_also_lower() -> None:
    close = pd.Series([10, 8, 10, 10, 7, 10, 10, 10, 10], dtype=float)
    rsi = pd.Series([50, 30, 50, 50, 25, 50, 50, 50, 50], dtype=float)
    assert bullish_divergence(close, rsi, left=1, right=1, max_lookback=20) is False


def test_bullish_divergence_false_with_one_pivot() -> None:
    close = pd.Series([10, 9, 10, 10, 10], dtype=float)
    rsi = pd.Series([50, 40, 50, 50, 50], dtype=float)
    assert bullish_divergence(close, rsi, left=1, right=1, max_lookback=20) is False


def test_bearish_divergence_detected() -> None:
    close = pd.Series([10, 12, 10, 10, 13, 10, 10, 10, 10], dtype=float)
    rsi = pd.Series([50, 70, 50, 50, 60, 50, 50, 50, 50], dtype=float)
    assert bearish_divergence(close, rsi, left=1, right=1, max_lookback=20) is True


def test_bearish_divergence_false_when_rsi_also_higher() -> None:
    close = pd.Series([10, 12, 10, 10, 13, 10, 10, 10, 10], dtype=float)
    rsi = pd.Series([50, 70, 50, 50, 80, 50, 50, 50, 50], dtype=float)
    assert bearish_divergence(close, rsi, left=1, right=1, max_lookback=20) is False
