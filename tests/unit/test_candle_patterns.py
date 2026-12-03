from __future__ import annotations

import pandas as pd

from trading_signal_bot.indicators.candle_patterns import (
    bearish_engulfing,
    bullish_engulfing,
    closes_above_prior_high,
    closes_below_prior_low,
)


def test_bullish_engulfing_true() -> None:
    open_ = pd.Series([10.0, 9.0])
    close = pd.Series([9.0, 10.5])
    assert bullish_engulfing(open_, close) is True


def test_bullish_engulfing_false_prev_not_bearish() -> None:
    open_ = pd.Series([9.0, 9.0])
    close = pd.Series([10.0, 10.5])
    assert bullish_engulfing(open_, close) is False


def test_bullish_engulfing_false_no_engulf() -> None:
    open_ = pd.Series([10.0, 9.5])
    close = pd.Series([9.0, 9.8])
    assert bullish_engulfing(open_, close) is False


def test_bearish_engulfing_true() -> None:
    open_ = pd.Series([9.0, 10.5])
    close = pd.Series([10.0, 9.0])
    assert bearish_engulfing(open_, close) is True


def test_bearish_engulfing_false_prev_not_bullish() -> None:
    open_ = pd.Series([10.0, 10.0])
    close = pd.Series([9.0, 8.5])
    assert bearish_engulfing(open_, close) is False


def test_closes_above_prior_high_true() -> None:
    high = pd.Series([10.0, 10.0])
    close = pd.Series([9.0, 10.5])
    assert closes_above_prior_high(high, close) is True


def test_closes_above_prior_high_false() -> None:
    high = pd.Series([10.0, 10.0])
    close = pd.Series([9.0, 9.5])
    assert closes_above_prior_high(high, close) is False


def test_closes_below_prior_low_true() -> None:
    low = pd.Series([10.0, 10.0])
    close = pd.Series([11.0, 9.5])
    assert closes_below_prior_low(low, close) is True


def test_closes_below_prior_low_false() -> None:
    low = pd.Series([10.0, 10.0])
    close = pd.Series([11.0, 10.5])
    assert closes_below_prior_low(low, close) is False
