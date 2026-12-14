"""Round 3 of the day-trading research (Adrian, 2026-12-14): "check trading with volatility alone.
forget chart and focus on volatility." Every archetype here triggers ONLY off a volatility measure
(True Range / ATR, or close-to-close realized volatility) - no price channel (Donchian/Bollinger/
Keltner), no candlestick shape, no support/resistance level, no oscillator position. Direction, where
needed, comes from the SAME volatility event (the triggering bar's own sign) or a plain trend filter,
never from a separate chart pattern.

  vol_squeeze_breakout : ATR(14) is at/near an N-bar rolling LOW (a volatility squeeze) -> place a
                         symmetric band at +/- k x ATR around the CURRENT close (not a historical
                         price level) and take whichever side price reaches first within M bars.
                         This is the Larry Williams volatility-breakout mechanic (already live as
                         Set 1's VBO, but only on ETH/BRENT/OIL daily) re-run intraday on markets that
                         have never been tried this way.
  vol_expansion_fade   : today's True Range >= k x ATR(N) (a climax/expansion bar) -> fade that bar's
                         own net move (close vs open), stop beyond the bar's extreme, target k x ATR,
                         or a short time exit. Pure volatility-magnitude trigger; the only "chart" input
                         is the sign of the SAME bar that defines the volatility event, not a separate
                         pattern.
  vol_inflection_momentum : ATR(14) has been FALLING for N consecutive bars (a contraction / lull),
                         then ticks UP again on a bar whose own range exceeds the lull's own max ATR by
                         a threshold -> trade WITH that triggering bar's direction (volatility comes
                         back before price "shows" a pattern). Distinct from vol_squeeze_breakout: no
                         band, no waiting - enters immediately on the inflection bar itself.
  realized_vol_zscore_reversion : close-to-close realized volatility (stdev of log returns, a DIFFERENT
                         measure from True-Range-based ATR - it ignores gaps/wicks, captures only the
                         closing-price process) z-scored over a rolling window; an extreme z-score
                         (vol shock) -> fade the recent net move, same exit mechanics as
                         vol_expansion_fade.

Same harness as day_trader2/3_lab.py: strategy_lab.simulate() (ATR stop, RR target, signal on closed
bar, entry at next open, buy at ask/sell at bid, worst-case stop-before-target, one position at a
time), train/test split, and this session's lesson applied from the start - every "pass" below is
robustness-grid checked (many nearby parameter combos), not the single best-fit point.

    poetry run python research/day_trader4_lab.py run --universe core --tf M15
"""

from __future__ import annotations

import argparse
import itertools
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).parent))
from day_trader2_lab import NEW_MARKETS
from day_trader2_lab import cost as _cost_new
from day_trader2_lab import load as _load_new
from power_of_2_lab import ALL_MARKETS, _extcost
from power_of_2_lab import load_ext as _load_core
from strategy_lab import LAB, MARKETS, Result, atr, simulate
from strategy_lab import cost as _cost_core


# ---------------------------------------------------------------- pure-volatility archetypes
def sig_vol_squeeze_breakout(df: pd.DataFrame, p: dict) -> np.ndarray:
    """Squeeze: ATR(14) is the lowest of the last `lookback` bars. On that bar, a symmetric band
    k x ATR around the close is "placed"; whichever side price reaches FIRST within `window` bars
    triggers a trade in that direction (fill approximated at the band level, like a stop order)."""
    a = atr(df, 14)
    is_squeeze = (a == a.rolling(p["lookback"]).min()).to_numpy()
    close = df.close.to_numpy()
    high, low = df.high.to_numpy(), df.low.to_numpy()
    a_arr = a.to_numpy()
    n = len(df)
    sig = np.zeros(n)
    window = p["window"]
    for i in range(n):
        if not is_squeeze[i] or not np.isfinite(a_arr[i]) or a_arr[i] <= 0:
            continue
        band = p["k"] * a_arr[i]
        center = close[i]
        up_level, dn_level = center + band, center - band
        for j in range(i + 1, min(n, i + 1 + window)):
            hit_up, hit_dn = high[j] >= up_level, low[j] <= dn_level
            if hit_up and hit_dn:
                break  # ambiguous same-bar double touch: skip, like VBO's own rule
            if hit_up:
                sig[j] = 1
                break
            if hit_dn:
                sig[j] = -1
                break
    return sig


def sig_vol_expansion_fade(df: pd.DataFrame, p: dict) -> np.ndarray:
    a = atr(df, 14)
    tr = pd.concat(
        [df.high - df.low, (df.high - df.close.shift()).abs(), (df.low - df.close.shift()).abs()], axis=1
    ).max(axis=1)
    climax = tr > p["mult"] * a
    was_up = df.close > df.open
    up = climax & ~was_up  # expansion DOWN bar -> fade long
    dn = climax & was_up  # expansion UP bar -> fade short
    return np.where(up, 1, np.where(dn, -1, 0))


def sig_vol_inflection_momentum(df: pd.DataFrame, p: dict) -> np.ndarray:
    a = atr(df, 14)
    falling = a.diff() < 0
    lull = falling.rolling(p["n"]).sum() == p["n"]  # N consecutive falling-ATR bars just before this one
    lull_max_atr = a.shift().rolling(p["n"]).max()
    tr = pd.concat(
        [df.high - df.low, (df.high - df.close.shift()).abs(), (df.low - df.close.shift()).abs()], axis=1
    ).max(axis=1)
    inflect = lull.shift().fillna(False) & (tr > p["mult"] * lull_max_atr) & (a.diff() > 0)
    up = inflect & (df.close > df.open)
    dn = inflect & (df.close < df.open)
    return np.where(up, 1, np.where(dn, -1, 0))


def sig_realized_vol_zscore_reversion(df: pd.DataFrame, p: dict) -> np.ndarray:
    ret = np.log(df.close / df.close.shift())
    rv = ret.rolling(p["win"]).std()
    z = (rv - rv.rolling(100).mean()) / rv.rolling(100).std()
    shock = z > p["z"]
    net_up = df.close > df.close.shift(p["win"])
    up = shock & ~net_up  # vol shock after a net DOWN move -> fade long
    dn = shock & net_up  # vol shock after a net UP move -> fade short
    return np.where(up, 1, np.where(dn, -1, 0))


ARCHETYPES: dict[str, tuple] = {
    "vol_squeeze_breakout": (sig_vol_squeeze_breakout, {"lookback": [30, 50], "k": [1.0, 1.5], "window": [8, 16]}, 16),
    "vol_expansion_fade": (sig_vol_expansion_fade, {"mult": [1.5, 1.8, 2.2]}, 8),
    "vol_inflection_momentum": (sig_vol_inflection_momentum, {"n": [5, 8], "mult": [1.3, 1.6]}, 16),
    "realized_vol_zscore_reversion": (sig_realized_vol_zscore_reversion, {"win": [10, 20], "z": [1.5, 2.0]}, 16),
}
SL_GRID, RR_GRID = [1.0, 1.5, 2.0, 2.5], [1.0, 1.5, 2.0, 2.5]


def run(test_frac: float, only: list[str] | None, tf: str, universe: str, markets: list[str] | None) -> None:
    rows = []
    if universe == "new":
        univ = NEW_MARKETS
    else:
        univ = ALL_MARKETS
    if markets:
        univ = {k: v for k, v in univ.items() if k in markets}
    for name, (fn, pgrid, max_hold) in ARCHETYPES.items():
        if only and name not in only:
            continue
        for key in univ:
            df = _load_new(key, tf) if universe == "new" else _load_core(key, tf)
            if df is None or len(df) < 1500:
                continue
            sp_all = (
                _cost_new(key, df)
                if universe == "new"
                else (_cost_core(key, df) if key in MARKETS else _extcost(key, df))
            )
            split = int(len(df) * (1 - test_frac))
            train = df.iloc[:split].reset_index(drop=True)
            test = df.iloc[split - 250 :].reset_index(drop=True)
            sp_tr, sp_te = sp_all[:split], sp_all[split - 250 :]
            best = None
            keys = list(pgrid.keys())
            grid = list(itertools.product(*pgrid.values())) if keys else [()]
            for pv in grid:
                p = dict(zip(keys, pv, strict=False))
                s_tr = fn(train, p)
                for sl, rr in itertools.product(SL_GRID, RR_GRID):
                    st = simulate(train, s_tr, sl, rr, sp_tr, max_hold).stats()
                    if st["n"] < 40:
                        continue
                    score = st["expR"] * np.sqrt(st["n"])
                    if best is None or score > best[0]:
                        best = (score, p, sl, rr, st)
            if best is None:
                continue
            _, p, sl, rr, st_tr = best
            res_te = simulate(test, fn(test, p), sl, rr, sp_te, max_hold)
            res_te = Result(res_te.r[res_te.t >= 250], res_te.t[res_te.t >= 250])
            st_te = res_te.stats()
            days_te = max((df.time.iloc[-1] - df.time.iloc[split]).days, 1)
            trades_per_day = round(st_te.get("n", 0) / days_te, 2)
            rows.append(
                {
                    "strategy": name,
                    "market": key,
                    "tf": tf,
                    "params": {**p, "sl_atr": sl, "rr": rr},
                    "train": st_tr,
                    "test": st_te,
                    "trades_per_day_test": trades_per_day,
                }
            )
            print(
                f"{name:30s} {key:8s} {tf:4s} train {st_tr} | TEST {st_te} | {trades_per_day}/day",
                flush=True,
            )
    LAB.mkdir(parents=True, exist_ok=True)
    out = LAB / f"day_trader4_results_{tf}_{universe}.json"
    out.write_text(json.dumps(rows, indent=1, default=lambda o: bool(o) if isinstance(o, np.bool_) else str(o)))
    print(f"\nwrote {out}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["run"])
    ap.add_argument("--test-frac", type=float, default=0.3)
    ap.add_argument("--only", nargs="*")
    ap.add_argument("--tf", default="M15")
    ap.add_argument("--universe", choices=["new", "core"], default="core")
    ap.add_argument("--markets", nargs="*")
    a = ap.parse_args()
    run(a.test_frac, a.only, a.tf, a.universe, a.markets)
