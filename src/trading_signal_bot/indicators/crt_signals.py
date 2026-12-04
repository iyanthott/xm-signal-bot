from __future__ import annotations

import pandas as pd

from trading_signal_bot.indicators.pivots import pivot_highs, pivot_lows


def _window(series: pd.Series, max_lookback: int) -> pd.Series:
    n = len(series)
    start = max(0, n - max_lookback)
    return series.iloc[start:].reset_index(drop=True)


def bullish_sr_rejection(
    low: pd.Series, close: pd.Series, left: int = 3, right: int = 3, max_lookback: int = 60,
    tolerance_pct: float = 0.0015,
) -> bool:
    """Support/resistance rejection: the latest closed bar wicks into (or near) the most recent
    confirmed swing low but closes back above it."""
    lw = _window(low, max_lookback)
    idx = pivot_lows(lw, left, right)
    if not idx:
        return False
    level = float(lw.iloc[idx[-1]])
    touched = float(low.iloc[-1]) <= level * (1 + tolerance_pct)
    closed_back_above = float(close.iloc[-1]) > level
    return bool(touched and closed_back_above)


def bearish_sr_rejection(
    high: pd.Series, close: pd.Series, left: int = 3, right: int = 3, max_lookback: int = 60,
    tolerance_pct: float = 0.0015,
) -> bool:
    """Support/resistance rejection: the latest closed bar wicks into (or near) the most recent
    confirmed swing high but closes back below it."""
    hw = _window(high, max_lookback)
    idx = pivot_highs(hw, left, right)
    if not idx:
        return False
    level = float(hw.iloc[idx[-1]])
    touched = float(high.iloc[-1]) >= level * (1 - tolerance_pct)
    closed_back_below = float(close.iloc[-1]) < level
    return bool(touched and closed_back_below)


def bullish_crt_sweep_reclaim(
    low: pd.Series, close: pd.Series, left: int = 3, right: int = 3, max_lookback: int = 60,
    sweep_bars: int = 3,
) -> bool:
    """CRT liquidity sweep: within the `sweep_bars` closed bars before the latest one, price swept
    below the most recent confirmed swing low (support); the latest closed bar reclaims back above
    it."""
    lw = _window(low, max_lookback)
    idx = pivot_lows(lw, left, right)
    if not idx or len(low) < sweep_bars + 1:
        return False
    level = float(lw.iloc[idx[-1]])
    swept = bool((low.iloc[-(sweep_bars + 1) : -1] < level).any())
    reclaimed = float(close.iloc[-1]) > level
    return swept and reclaimed


def bearish_crt_sweep_reclaim(
    high: pd.Series, close: pd.Series, left: int = 3, right: int = 3, max_lookback: int = 60,
    sweep_bars: int = 3,
) -> bool:
    """CRT liquidity sweep: within the `sweep_bars` closed bars before the latest one, price swept
    above the most recent confirmed swing high (resistance); the latest closed bar reclaims back
    below it."""
    hw = _window(high, max_lookback)
    idx = pivot_highs(hw, left, right)
    if not idx or len(high) < sweep_bars + 1:
        return False
    level = float(hw.iloc[idx[-1]])
    swept = bool((high.iloc[-(sweep_bars + 1) : -1] > level).any())
    reclaimed = float(close.iloc[-1]) < level
    return swept and reclaimed
