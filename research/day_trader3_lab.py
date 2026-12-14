"""Round 2 of day_trader2_lab.py (Adrian, 2026-12-14, "5 new day-trading bots, no market limit").
Round 1 (day_trader2_lab.py's 5 archetypes x 28 exotic + 15 core markets, M15) scored 0/172 train+test
passes -- same pattern as every prior round (power_of_2_lab 0/277+0/209, hf_lab 0/24, m1 rounds 0/30+
0/15, edge_lab rounds all rejected). This file tries 3 MORE archetypes, genuinely distinct mechanics
from every one tried anywhere in this repo so far:

  round_number_bounce : price approaches a static psychological round level (not a historical swing
                         level like sr_bounce/liquidity_sweep_reversal) and reverses. FX: .00/.50;
                         indices/commodities: nearest 50-point round number. A totally different S/R
                         definition from anything tried before (static price grid, not price history).
  gap_continuation     : the MIRROR of gap_bot's rule -- gap_bot fades LARGE overnight gaps; this trades
                         WITH small-to-moderate gaps (0.15-0.5x ATR%, i.e. NOT large enough to fade) if
                         the first M15 bar after the session's daily open continues in the gap direction.
  momentum_persistence : 3+ consecutive M15 bars, same direction, each with an ABOVE-AVERAGE body size
                         (not just higher closes like ema_ribbon/three_bar_reversal) -> enter immediately
                         WITH the run (continuation on strength, no pullback wait -- the opposite
                         philosophy from every pullback/retest archetype tried so far).

Same harness as day_trader2_lab.py (reuses its cost functions and ALL_MARKETS/NEW_MARKETS, and
strategy_lab.simulate/Result/atr).

    poetry run python research/day_trader3_lab.py run --universe core --tf M15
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

ROUND_STEP: dict[str, float] = {
    "default_fx": 0.0050,  # .00/.50 handles via step=0.005 on a quote scaled 0-2 (e.g. EURUSD 1.0500)
}


def _round_step(key: str) -> float:
    if key.endswith("JPY") or key in ("USDJPY",):
        return 0.50
    if key in ("EURUSD", "GBPUSD", "AUDUSD", "NZDUSD", "USDCAD", "USDCHF", "EURGBP", "EURAUD", "CADJPY"):
        return 0.0050
    if key in ("BTCUSD",):
        return 500.0
    if key in ("ETHUSD", "SOLUSD", "XRPUSD", "LTCUSD", "DOGEUSD", "ADAUSD"):
        return 5.0 if key != "DOGEUSD" else 0.01
    return 50.0  # indices/metals/energy/stocks: nearest 50-point/50-unit round number


# ---------------------------------------------------------------- archetypes
def sig_round_number_bounce(df: pd.DataFrame, p: dict, key: str) -> np.ndarray:
    step = _round_step(key)
    tol = p["tol_frac"] * step
    nearest = (df.close / step).round() * step
    dist = df.close - nearest
    near = dist.abs() <= tol
    # reject: touched near a round level and closed back away from it (same-bar rejection)
    up = near & (df.low <= nearest) & (df.close > nearest) & (df.close > df.open)
    dn = near & (df.high >= nearest) & (df.close < nearest) & (df.close < df.open)
    return np.where(up, 1, np.where(dn, -1, 0))


def sig_gap_continuation(df: pd.DataFrame, p: dict) -> np.ndarray:
    day = df.time.dt.date
    is_first = day.ne(day.shift())
    day_open = df.open.where(is_first).groupby(day).transform("first")
    prev_close = df.close.groupby(day).transform("last").shift().where(is_first).ffill()
    a = atr(df, 14)
    gap_pct = (day_open - prev_close).abs() / a.replace(0, np.nan)
    small_gap = (gap_pct >= p["lo"]) & (gap_pct <= p["hi"])
    gap_up = day_open > prev_close
    second_bar = is_first.shift().fillna(False)  # first bar AFTER the day's opening bar
    cont_up = second_bar & small_gap.shift().fillna(False) & gap_up.shift().fillna(False) & (df.close > df.open)
    cont_dn = (
        second_bar
        & small_gap.shift().fillna(False)
        & (~gap_up).shift().fillna(False)
        & (df.close < df.open)
    )
    return np.where(cont_up, 1, np.where(cont_dn, -1, 0))


def sig_momentum_persistence(df: pd.DataFrame, p: dict) -> np.ndarray:
    n = p["n"]
    body = (df.close - df.open).abs()
    avg_body = body.rolling(20).mean()
    big = body > p["mult"] * avg_body
    up_bar = df.close > df.open
    dn_bar = df.close < df.open
    up_run = up_bar & big
    dn_run = dn_bar & big
    up_streak = up_run.rolling(n).sum() == n
    dn_streak = dn_run.rolling(n).sum() == n
    return np.where(up_streak, 1, np.where(dn_streak, -1, 0))


ARCHETYPES: dict[str, tuple] = {
    "round_number_bounce": (None, {"tol_frac": [0.15, 0.25]}, 16),
    "gap_continuation": (sig_gap_continuation, {"lo": [0.15, 0.25], "hi": [0.5, 0.75]}, 8),
    "momentum_persistence": (sig_momentum_persistence, {"n": [3, 4], "mult": [1.3, 1.6]}, 16),
}
SL_GRID, RR_GRID = [1.0, 1.5, 2.0], [1.0, 1.5, 2.0]


def _signal(name: str, fn, df: pd.DataFrame, p: dict, key: str) -> np.ndarray:
    if name == "round_number_bounce":
        return sig_round_number_bounce(df, p, key)
    return fn(df, p)


def run(test_frac: float, only: list[str] | None, tf: str, universe: str) -> None:
    rows = []
    univ = NEW_MARKETS if universe == "new" else ALL_MARKETS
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
                s_tr = _signal(name, fn, train, p, key)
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
            res_te = simulate(test, _signal(name, fn, test, p, key), sl, rr, sp_te, max_hold)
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
                f"{name:22s} {key:8s} {tf:4s} train {st_tr} | TEST {st_te} | {trades_per_day}/day",
                flush=True,
            )
    LAB.mkdir(parents=True, exist_ok=True)
    out = LAB / f"day_trader3_results_{tf}_{universe}.json"
    out.write_text(json.dumps(rows, indent=1, default=str))
    print(f"\nwrote {out}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["run"])
    ap.add_argument("--test-frac", type=float, default=0.3)
    ap.add_argument("--only", nargs="*")
    ap.add_argument("--tf", default="M15")
    ap.add_argument("--universe", choices=["new", "core"], default="core")
    a = ap.parse_args()
    run(a.test_frac, a.only, a.tf, a.universe)
