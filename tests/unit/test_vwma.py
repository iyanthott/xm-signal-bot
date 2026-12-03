from __future__ import annotations

import math

import pandas as pd
import pytest

from trading_signal_bot.indicators.vwma import (
    calculate_vwma,
    vwma_allows_buy,
    vwma_allows_sell,
    vwma_trend,
)


def test_calculate_vwma_equal_volume_matches_sma() -> None:
    close = pd.Series([1.0, 2.0, 3.0])
    volume = pd.Series([1.0, 1.0, 1.0])
    result = calculate_vwma(close, volume, period=2)
    assert math.isnan(float(result.iloc[0]))
    assert result.iloc[1] == 1.5
    assert result.iloc[2] == 2.5


def test_calculate_vwma_weights_by_volume() -> None:
    close = pd.Series([1.0, 2.0])
    volume = pd.Series([1.0, 3.0])
    result = calculate_vwma(close, volume, period=2)
    assert result.iloc[1] == pytest.approx(7 / 4)


def test_calculate_vwma_invalid_period() -> None:
    with pytest.raises(ValueError):
        calculate_vwma(pd.Series([1.0]), pd.Series([1.0]), period=0)


def test_calculate_vwma_empty() -> None:
    assert len(calculate_vwma(pd.Series(dtype=float), pd.Series(dtype=float), period=5)) == 0


def test_vwma_trend_rising() -> None:
    vwma = pd.Series([100.0 + i for i in range(11)])
    assert vwma_trend(vwma, lookback=10, flat_pct=0.0005) == "rising"


def test_vwma_trend_falling() -> None:
    vwma = pd.Series([110.0 - i for i in range(11)])
    assert vwma_trend(vwma, lookback=10, flat_pct=0.0005) == "falling"


def test_vwma_trend_flat_when_unchanged() -> None:
    vwma = pd.Series([100.0] * 11)
    assert vwma_trend(vwma, lookback=10) == "flat"


def test_vwma_trend_flat_when_insufficient_data() -> None:
    vwma = pd.Series([100.0, 101.0])
    assert vwma_trend(vwma, lookback=10) == "flat"


def test_vwma_allows_buy_sell() -> None:
    assert vwma_allows_buy("rising") is True
    assert vwma_allows_buy("flat") is True
    assert vwma_allows_buy("falling") is False
    assert vwma_allows_sell("falling") is True
    assert vwma_allows_sell("flat") is True
    assert vwma_allows_sell("rising") is False
