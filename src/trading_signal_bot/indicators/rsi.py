from __future__ import annotations

import pandas as pd


def calculate_rsi(close: pd.Series, period: int = 14) -> pd.Series:
    if period <= 0:
        raise ValueError("period must be positive")
    if len(close) == 0:
        return pd.Series(dtype=float)
    delta = close.astype(float).diff()
    up = delta.clip(lower=0).ewm(alpha=1 / period, adjust=False).mean()
    down = (-delta.clip(upper=0)).ewm(alpha=1 / period, adjust=False).mean()
    return 100 - 100 / (1 + up / down.replace(0, float("nan")))


def recovered_from_oversold(rsi: pd.Series, oversold: float = 40.0, lookback: int = 10) -> bool:
    """True if RSI dipped below `oversold` within the last `lookback` bars and is now ticking up."""
    if len(rsi) < 2:
        return False
    window = rsi.iloc[-lookback:] if len(rsi) >= lookback else rsi
    if window.isna().any():
        return False
    dipped = bool((window.iloc[:-1] < oversold).any())
    rising = float(rsi.iloc[-1]) > float(rsi.iloc[-2])
    return dipped and rising


def declined_from_overbought(rsi: pd.Series, overbought: float = 60.0, lookback: int = 10) -> bool:
    """True if RSI rose above `overbought` within the last `lookback` bars and is now ticking down."""
    if len(rsi) < 2:
        return False
    window = rsi.iloc[-lookback:] if len(rsi) >= lookback else rsi
    if window.isna().any():
        return False
    peaked = bool((window.iloc[:-1] > overbought).any())
    falling = float(rsi.iloc[-1]) < float(rsi.iloc[-2])
    return peaked and falling


def crossed_above(rsi: pd.Series, level: float = 50.0) -> bool:
    if len(rsi) < 2:
        return False
    prev, curr = float(rsi.iloc[-2]), float(rsi.iloc[-1])
    if pd.isna(prev) or pd.isna(curr):
        return False
    return prev <= level < curr


def crossed_below(rsi: pd.Series, level: float = 50.0) -> bool:
    if len(rsi) < 2:
        return False
    prev, curr = float(rsi.iloc[-2]), float(rsi.iloc[-1])
    if pd.isna(prev) or pd.isna(curr):
        return False
    return prev >= level > curr
