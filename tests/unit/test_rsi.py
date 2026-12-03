from __future__ import annotations

import pandas as pd
import pytest

from trading_signal_bot.indicators.rsi import (
    calculate_rsi,
    crossed_above,
    crossed_below,
    declined_from_overbought,
    recovered_from_oversold,
)


def test_calculate_rsi_bounded_and_length() -> None:
    close = pd.Series([10, 10.5, 10.2, 10.8, 11.0, 10.6, 10.9, 11.3, 11.1, 11.5], dtype=float)
    rsi = calculate_rsi(close, period=3)
    assert len(rsi) == len(close)
    valid = rsi.dropna()
    assert len(valid) > 0
    assert bool(valid.between(0, 100).all())


def test_calculate_rsi_empty() -> None:
    assert len(calculate_rsi(pd.Series(dtype=float))) == 0


def test_calculate_rsi_invalid_period() -> None:
    with pytest.raises(ValueError):
        calculate_rsi(pd.Series([1.0, 2.0]), period=0)


def test_recovered_from_oversold_true() -> None:
    rsi = pd.Series([55.0, 45.0, 35.0, 38.0, 42.0])
    assert recovered_from_oversold(rsi, oversold=40.0, lookback=5) is True


def test_recovered_from_oversold_false_no_dip() -> None:
    rsi = pd.Series([55.0, 54.0, 53.0, 52.0, 51.0])
    assert recovered_from_oversold(rsi, oversold=40.0, lookback=5) is False


def test_recovered_from_oversold_false_still_falling() -> None:
    rsi = pd.Series([55.0, 45.0, 35.0, 30.0, 25.0])
    assert recovered_from_oversold(rsi, oversold=40.0, lookback=5) is False


def test_declined_from_overbought_true() -> None:
    rsi = pd.Series([45.0, 55.0, 65.0, 62.0, 58.0])
    assert declined_from_overbought(rsi, overbought=60.0, lookback=5) is True


def test_declined_from_overbought_false_no_peak() -> None:
    rsi = pd.Series([45.0, 46.0, 47.0, 48.0, 49.0])
    assert declined_from_overbought(rsi, overbought=60.0, lookback=5) is False


def test_crossed_above_true() -> None:
    assert crossed_above(pd.Series([48.0, 52.0]), level=50.0) is True


def test_crossed_above_false() -> None:
    assert crossed_above(pd.Series([52.0, 54.0]), level=50.0) is False


def test_crossed_below_true() -> None:
    assert crossed_below(pd.Series([52.0, 48.0]), level=50.0) is True


def test_crossed_below_false() -> None:
    assert crossed_below(pd.Series([48.0, 46.0]), level=50.0) is False
