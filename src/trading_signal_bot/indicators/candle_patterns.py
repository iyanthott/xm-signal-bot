from __future__ import annotations

import pandas as pd


def bullish_engulfing(open_: pd.Series, close: pd.Series) -> bool:
    if len(close) < 2:
        return False
    prev_open, prev_close = float(open_.iloc[-2]), float(close.iloc[-2])
    curr_open, curr_close = float(open_.iloc[-1]), float(close.iloc[-1])
    prev_bearish = prev_close < prev_open
    curr_bullish = curr_close > curr_open
    engulfs = curr_open <= prev_close and curr_close >= prev_open
    return bool(prev_bearish and curr_bullish and engulfs)


def bearish_engulfing(open_: pd.Series, close: pd.Series) -> bool:
    if len(close) < 2:
        return False
    prev_open, prev_close = float(open_.iloc[-2]), float(close.iloc[-2])
    curr_open, curr_close = float(open_.iloc[-1]), float(close.iloc[-1])
    prev_bullish = prev_close > prev_open
    curr_bearish = curr_close < curr_open
    engulfs = curr_open >= prev_close and curr_close <= prev_open
    return bool(prev_bullish and curr_bearish and engulfs)


def closes_above_prior_high(high: pd.Series, close: pd.Series) -> bool:
    if len(close) < 2:
        return False
    return bool(float(close.iloc[-1]) > float(high.iloc[-2]))


def closes_below_prior_low(low: pd.Series, close: pd.Series) -> bool:
    if len(close) < 2:
        return False
    return bool(float(close.iloc[-1]) < float(low.iloc[-2]))
