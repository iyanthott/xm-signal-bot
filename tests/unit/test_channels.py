from __future__ import annotations

import math

import pandas as pd

from trading_signal_bot.indicators.channels import (
    donchian_channel,
    rejected_from_lower_channel,
    rejected_from_upper_channel,
)


def test_donchian_channel_shifted_so_bar_excludes_itself() -> None:
    high = pd.Series([1.0, 2.0, 3.0, 4.0, 5.0])
    low = pd.Series([1.0, 2.0, 3.0, 4.0, 5.0])
    upper, lower = donchian_channel(high, low, period=2)
    assert math.isnan(upper.iloc[1])
    assert upper.iloc[2] == 2.0
    assert upper.iloc[3] == 3.0
    assert upper.iloc[4] == 4.0
    assert math.isnan(lower.iloc[1])
    assert lower.iloc[2] == 1.0
    assert lower.iloc[3] == 2.0
    assert lower.iloc[4] == 3.0


def test_rejected_from_lower_channel_true() -> None:
    lower = pd.Series([1.0, 1.0, 1.0])
    low = pd.Series([2.0, 2.0, 0.9995])
    close = pd.Series([2.0, 2.0, 1.2])
    assert rejected_from_lower_channel(low, close, lower, tolerance_pct=0.0015) is True


def test_rejected_from_lower_channel_false_when_closed_below() -> None:
    lower = pd.Series([1.0, 1.0, 1.0])
    low = pd.Series([2.0, 2.0, 0.95])
    close = pd.Series([2.0, 2.0, 0.9])
    assert rejected_from_lower_channel(low, close, lower) is False


def test_rejected_from_lower_channel_false_when_not_touched() -> None:
    lower = pd.Series([1.0, 1.0, 1.0])
    low = pd.Series([2.0, 2.0, 1.5])
    close = pd.Series([2.0, 2.0, 1.6])
    assert rejected_from_lower_channel(low, close, lower) is False


def test_rejected_from_upper_channel_true() -> None:
    upper = pd.Series([10.0, 10.0, 10.0])
    high = pd.Series([9.0, 9.0, 10.0005])
    close = pd.Series([9.0, 9.0, 9.5])
    assert rejected_from_upper_channel(high, close, upper, tolerance_pct=0.0015) is True


def test_rejected_from_upper_channel_false_when_closed_above() -> None:
    upper = pd.Series([10.0, 10.0, 10.0])
    high = pd.Series([9.0, 9.0, 10.5])
    close = pd.Series([9.0, 9.0, 10.8])
    assert rejected_from_upper_channel(high, close, upper) is False
