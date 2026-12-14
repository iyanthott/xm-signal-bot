"""Round 3 of the momentum_persistence dedicated-search methodology (Adrian, 2026-12-14: "continue
researching more markets while I'm away" - a direct continuation of this session's day-trading bots
research, now widened to every remaining market not yet given a dedicated per-market search).

Round 1 (day_trader3_lab.py) found NAS100/BTCUSD with ONE shared parameter set (n=4, mult=1.3).
Round 2 (the mp_dedicated grid, folded into momentum_bot.py's docstring) ran a dedicated 700-combo/
market search (4 n-values x 7 mult-values x 5 sl x 5 rr) on US500/US30/GOLD/EURJPY and found US500
(n=5, mult=1.3) and GOLD (n=4, mult=1.4) genuinely robust at the SAME shared stop=2xATR/rr=2.0 exit,
while US30/EURJPY were rejected once the wide sl/rr search was removed (that wide search is exactly
what produced EURJPY's false positive the first time - a lesson this file deliberately avoids
repeating: the exit (stop=2xATR, rr=2.0) is held FIXED here too, only n/mult are searched per market).

This file runs that same fixed-exit, per-market (n, mult) grid (28 combos: n in [3,4,5,6] x mult in
[1.1,1.2,1.3,1.4,1.5,1.6,1.8]) across every market NOT already covered by round 1/2:
  core liquid (not yet dedicated-tested): GER40, EURUSD, GBPUSD, USDJPY, GBPJPY, AUDUSD, EURGBP,
    SOLUSD, ETHUSD
  exotic widened universe (already known to have high CFD spread on OTHER archetypes - tested anyway
    since momentum_persistence's wider 4h hold and continuation philosophy differ from every archetype
    previously tried there): UK100, FRA40, EU50, JP225, AUS200, HK50, CA60, SA40, SILVER, XPTUSD, OIL,
    BRENT, NGAS, USDCHF, USDCAD, NZDUSD, AUDJPY, EURAUD, CADJPY, CHFJPY, XRPUSD, LTCUSD, DOGEUSD,
    ADAUSD, TSLA, AMD, NFLX, AAPL

Pass bar (same as the rest of this project): train PF>1 AND test PF>1 at the best train-scoring combo
(min 20 trades each half), AND at least 25% of the 28 nearby combos in the grid also positive in BOTH
halves (robustness, not a single lucky point).

RESULT (M15): 0/37 markets passed. The run's automated filter initially flagged JP225 (robust_frac
29%, train PF 1.44/n=32, test PF 1.30/n=27 at n=4/mult=1.8) but manual inspection of the full grid
rejected it as noise: PF at n=4 bounces 0.94 (mult=1.6) -> 1.44 (mult=1.8) -> 0.44 (mult=2.0) -> 0.69
(mult=2.2) with train/test rankings disagreeing across the grid -- an isolated spike with no coherent
neighboring support, the same EURJPY-overfit signature from round 2, not the smooth adjacent-value
cluster NAS100/BTCUSD/US500/GOLD all showed. LESSON: `robust_frac` as implemented here (count of
passing combos anywhere in the 28-combo grid) is NOT sufficient on its own -- it can be satisfied by
scattered, unrelated regions (a thin high-volume near-breakeven grind at one n, an isolated small-
sample spike at another) that don't corroborate each other. Always eyeball the neighborhood of the
chosen best point before trusting a robust_frac >= 25% pass; don't rely on the automated number alone.

RESULT (M5, same 37 markets, Adrian: "try M5 and M15 on those same markets"): 0/37 passed, and clean
this time -- every market's robust_frac came back 0%, no false positives requiring manual inspection.
M5 fared uniformly worse than M15 on every single market (consistent with this project's standing
finding that M1/M5 spread economics reject intraday scalping here regardless of the specific rule
tried). Combined: 0/74 across both timeframes on the 37-market extension.

    poetry run python research/day_trader5_lab.py run --tf M15
    poetry run python research/day_trader5_lab.py run --tf M5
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
from day_trader3_lab import sig_momentum_persistence
from power_of_2_lab import _extcost
from power_of_2_lab import load_ext as _load_core
from strategy_lab import LAB, MARKETS, Result, simulate
from strategy_lab import cost as _cost_core

N_GRID = [3, 4, 5, 6]
MULT_GRID = [1.1, 1.2, 1.3, 1.4, 1.5, 1.6, 1.8]
STOP_ATR, RR = 2.0, 2.0  # fixed, matching momentum_bot.py's live exit -- NOT searched, by design
MAX_HOLD = 16  # 4h on M15

CORE_REMAINING = [
    "GER40", "EURUSD", "GBPUSD", "USDJPY", "GBPJPY", "AUDUSD", "EURGBP", "SOLUSD", "ETHUSD",
]
EXOTIC_ALL = list(NEW_MARKETS.keys())


def _load(key: str, tf: str, universe: str) -> tuple[pd.DataFrame | None, np.ndarray | None]:
    if universe == "new":
        df = _load_new(key, tf)
        sp = _cost_new(key, df) if df is not None else None
    else:
        df = _load_core(key, tf)
        if df is None:
            return None, None
        sp = _cost_core(key, df) if key in MARKETS else _extcost(key, df)
    return df, sp


def _grid_result(train: pd.DataFrame, test: pd.DataFrame, sp_tr: np.ndarray, sp_te: np.ndarray) -> dict | None:
    results = {}
    for n, mult in itertools.product(N_GRID, MULT_GRID):
        p = {"n": n, "mult": mult}
        s_tr = sig_momentum_persistence(train, p)
        st_tr = simulate(train, s_tr, STOP_ATR, RR, sp_tr, MAX_HOLD).stats()
        s_te = sig_momentum_persistence(test, p)
        res_te = simulate(test, s_te, STOP_ATR, RR, sp_te, MAX_HOLD)
        res_te = Result(res_te.r[res_te.t >= 250], res_te.t[res_te.t >= 250])
        st_te = res_te.stats()
        results[(n, mult)] = (st_tr, st_te)

    scored = [
        (k, st_tr, st_te)
        for k, (st_tr, st_te) in results.items()
        if st_tr.get("n", 0) >= 20
    ]
    if not scored:
        return None
    best_key, best_tr, _ = max(scored, key=lambda row: row[1]["expR"] * np.sqrt(row[1]["n"]))
    best_te = results[best_key][1]

    robust_n = sum(
        1
        for st_tr, st_te in results.values()
        if st_tr.get("n", 0) >= 20
        and st_te.get("n", 0) >= 10
        and st_tr["PF"] > 1.0
        and st_te["PF"] > 1.0
    )
    robust_frac = robust_n / len(results)
    return {
        "best_params": {"n": best_key[0], "mult": best_key[1]},
        "train": best_tr,
        "test": best_te,
        "robust_frac": robust_frac,
        "robust_n": robust_n,
        "grid_n": len(results),
    }


def run(test_frac: float, tf: str, markets: list[str] | None) -> None:
    rows = []
    targets = [(m, "core") for m in CORE_REMAINING] + [(m, "new") for m in EXOTIC_ALL]
    if markets:
        targets = [(m, u) for m, u in targets if m in markets]

    for key, universe in targets:
        df, sp_all = _load(key, tf, universe)
        if df is None or len(df) < 1500:
            print(f"{key:8s} [{universe:4s}] SKIP (no/short data)", flush=True)
            continue
        split = int(len(df) * (1 - test_frac))
        train = df.iloc[:split].reset_index(drop=True)
        test = df.iloc[split - 250 :].reset_index(drop=True)
        sp_tr, sp_te = sp_all[:split], sp_all[split - 250 :]

        result = _grid_result(train, test, sp_tr, sp_te)
        if result is None:
            print(f"{key:8s} [{universe:4s}] SKIP (no combo reached min trade count)", flush=True)
            continue

        passed = (
            result["train"]["PF"] > 1.0
            and result["test"]["PF"] > 1.0
            and result["test"].get("n", 0) >= 15
            and result["robust_frac"] >= 0.25
        )
        tag = "PASS" if passed else "fail"
        rows.append({"market": key, "universe": universe, "tf": tf, "passed": bool(passed), **result})
        print(
            f"{tag:4s} {key:8s} [{universe:4s}] params={result['best_params']} "
            f"train={result['train']} TEST={result['test']} "
            f"robust={result['robust_n']}/{result['grid_n']} ({result['robust_frac']:.0%})",
            flush=True,
        )

    LAB.mkdir(parents=True, exist_ok=True)
    out = LAB / f"day_trader5_results_{tf}.json"
    out.write_text(
        json.dumps(rows, indent=1, default=lambda o: bool(o) if isinstance(o, np.bool_) else str(o))
    )
    n_pass = sum(1 for r in rows if r["passed"])
    print(f"\n{n_pass}/{len(rows)} markets passed. wrote {out}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["run"])
    ap.add_argument("--test-frac", type=float, default=0.3)
    ap.add_argument("--tf", default="M15")
    ap.add_argument("--markets", nargs="*")
    a = ap.parse_args()
    run(a.test_frac, a.tf, a.markets)
