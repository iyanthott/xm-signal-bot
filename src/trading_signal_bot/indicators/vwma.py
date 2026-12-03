from __future__ import annotations

import numpy as np
import pandas as pd


def calculate_vwma(close: pd.Series, volume: pd.Series, period: int) -> pd.Series:
    if period <= 0:
        raise ValueError("period must be positive")
    if len(close) == 0:
        return pd.Series(dtype=float)
    close_f = close.astype(float)
    volume_f = volume.astype(float)
    pv_sum = (close_f * volume_f).rolling(period).sum()
    v_sum = volume_f.rolling(period).sum()
    return pv_sum / v_sum.replace(0, np.nan)


def vwma_trend(vwma: pd.Series, lookback: int = 10, flat_pct: float = 0.0005) -> str:
    """"rising" / "falling" / "flat" over the last `lookback` closed bars."""
    if len(vwma) < lookback + 1:
        return "flat"
    window = vwma.iloc[-(lookback + 1) :]
    if window.isna().any():
        return "flat"
    start, end = float(window.iloc[0]), float(window.iloc[-1])
    if start == 0:
        return "flat"
    change_pct = (end - start) / abs(start)
    if change_pct > flat_pct:
        return "rising"
    if change_pct < -flat_pct:
        return "falling"
    return "flat"


def vwma_allows_buy(trend: str) -> bool:
    return trend in ("rising", "flat")


def vwma_allows_sell(trend: str) -> bool:
    return trend in ("falling", "flat")
