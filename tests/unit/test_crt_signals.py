from __future__ import annotations

import pandas as pd

from trading_signal_bot.indicators.crt_signals import (
    bearish_crt_sweep_reclaim,
    bearish_sr_rejection,
    bullish_crt_sweep_reclaim,
    bullish_sr_rejection,
)

# ---------------------------------------------------------------- S/R rejection


def test_bullish_sr_rejection_true() -> None:
    low = pd.Series([5, 4, 5, 6, 5, 3.995], dtype=float)  # pivot low at idx1 (4.0)
    close = pd.Series([5, 4, 5, 6, 5, 4.1], dtype=float)  # wicks near 4.0, closes back above it
    assert bullish_sr_rejection(low, close, left=1, right=1, max_lookback=20) is True


def test_bullish_sr_rejection_false_no_touch() -> None:
    low = pd.Series([5, 4, 5, 6, 5, 4.5], dtype=float)  # never comes back near the 4.0 pivot
    close = pd.Series([5, 4, 5, 6, 5, 4.6], dtype=float)
    assert bullish_sr_rejection(low, close, left=1, right=1, max_lookback=20) is False


def test_bullish_sr_rejection_false_closes_through() -> None:
    low = pd.Series([5, 4, 5, 6, 5, 3.9], dtype=float)
    close = pd.Series([5, 4, 5, 6, 5, 3.8], dtype=float)  # closes below the pivot, no reclaim
    assert bullish_sr_rejection(low, close, left=1, right=1, max_lookback=20) is False


def test_bullish_sr_rejection_false_no_pivot() -> None:
    low = pd.Series([5.0, 5.0, 5.0])
    close = pd.Series([5.0, 5.0, 5.0])
    assert bullish_sr_rejection(low, close, left=1, right=1, max_lookback=20) is False


def test_bearish_sr_rejection_true() -> None:
    high = pd.Series([5, 6, 5, 4, 5, 6.005], dtype=float)  # pivot high at idx1 (6.0)
    close = pd.Series([5, 6, 5, 4, 5, 5.9], dtype=float)  # wicks near 6.0, closes back below it
    assert bearish_sr_rejection(high, close, left=1, right=1, max_lookback=20) is True


def test_bearish_sr_rejection_false_no_touch() -> None:
    high = pd.Series([5, 6, 5, 4, 5, 5.5], dtype=float)
    close = pd.Series([5, 6, 5, 4, 5, 5.4], dtype=float)
    assert bearish_sr_rejection(high, close, left=1, right=1, max_lookback=20) is False


# ---------------------------------------------------------------- CRT liquidity sweep + reclaim


def test_bullish_crt_sweep_reclaim_true() -> None:
    low = pd.Series([5, 4, 5, 6, 5, 3.8, 4.0], dtype=float)  # support 4.0, swept at idx5, reclaim idx6
    close = pd.Series([5, 4, 5, 6, 5, 3.9, 4.05], dtype=float)
    assert bullish_crt_sweep_reclaim(low, close, left=1, right=2, max_lookback=20, sweep_bars=2) is True


def test_bullish_crt_sweep_reclaim_false_no_reclaim() -> None:
    low = pd.Series([5, 4, 5, 6, 5, 3.8, 3.9], dtype=float)
    close = pd.Series([5, 4, 5, 6, 5, 3.9, 3.95], dtype=float)  # stays below the 4.0 support
    assert bullish_crt_sweep_reclaim(low, close, left=1, right=2, max_lookback=20, sweep_bars=2) is False


def test_bullish_crt_sweep_reclaim_false_no_sweep() -> None:
    low = pd.Series([5, 4, 5, 6, 5, 4.5, 4.6], dtype=float)  # never dips back below support
    close = pd.Series([5, 4, 5, 6, 5, 4.6, 4.7], dtype=float)
    assert bullish_crt_sweep_reclaim(low, close, left=1, right=2, max_lookback=20, sweep_bars=2) is False


def test_bearish_crt_sweep_reclaim_true() -> None:
    high = pd.Series([5, 6, 5, 4, 5, 6.2, 5.95], dtype=float)  # resistance 6.0, swept idx5, reclaim idx6
    close = pd.Series([5, 6, 5, 4, 5, 6.1, 5.9], dtype=float)
    assert bearish_crt_sweep_reclaim(high, close, left=1, right=2, max_lookback=20, sweep_bars=2) is True


def test_bearish_crt_sweep_reclaim_false_no_sweep() -> None:
    high = pd.Series([5, 6, 5, 4, 5, 5.5, 5.4], dtype=float)
    close = pd.Series([5, 6, 5, 4, 5, 5.4, 5.3], dtype=float)
    assert bearish_crt_sweep_reclaim(high, close, left=1, right=2, max_lookback=20, sweep_bars=2) is False
