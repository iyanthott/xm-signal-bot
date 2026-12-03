from __future__ import annotations

import pandas as pd


def donchian_channel(high: pd.Series, low: pd.Series, period: int = 20) -> tuple[pd.Series, pd.Series]:
    """Upper/lower channel from the `period` bars BEFORE each bar (shifted), so a bar is tested
    against a channel that does not include itself."""
    upper = high.rolling(period).max().shift()
    lower = low.rolling(period).min().shift()
    return upper, lower


def rejected_from_lower_channel(
    low: pd.Series, close: pd.Series, lower: pd.Series, tolerance_pct: float = 0.0015
) -> bool:
    """True when the latest closed bar wicked into (or near) the lower channel but closed back above it."""
    if len(low) == 0 or pd.isna(lower.iloc[-1]):
        return False
    level = float(lower.iloc[-1])
    touched = float(low.iloc[-1]) <= level * (1 + tolerance_pct)
    closed_back_above = float(close.iloc[-1]) > level
    return touched and closed_back_above


def rejected_from_upper_channel(
    high: pd.Series, close: pd.Series, upper: pd.Series, tolerance_pct: float = 0.0015
) -> bool:
    """True when the latest closed bar wicked into (or near) the upper channel but closed back below it."""
    if len(high) == 0 or pd.isna(upper.iloc[-1]):
        return False
    level = float(upper.iloc[-1])
    touched = float(high.iloc[-1]) >= level * (1 - tolerance_pct)
    closed_back_below = float(close.iloc[-1]) < level
    return touched and closed_back_below
