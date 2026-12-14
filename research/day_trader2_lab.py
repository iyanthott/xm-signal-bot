"""Research lab for Adrian's "5 new day-trading bots, no market limit" request (2026-12-14).

Five archetypes NOT already tried anywhere in this repo (power_of_2_lab.py's module docstring lists
everything rejected so far -- ORB, mean_reversion, trend_pullback, vwap_reversion, bb_breakout,
keltner_breakout, rsi2_intraday, ema_ribbon, three_bar_reversal, volume_breakout,
session_overlap_momentum, donchian_scalp, macd_cross, stoch_cross, inside_bar_breakout,
atr_expansion_fade, sr_bounce, plus the HF/M1 families and daily momentum_burst/episodic_pivot):

  breakout_retest       : N-bar Donchian breakout, but entry is NOT the breakout bar -- wait up to K
                           bars for price to pull back and touch the broken level, enter there. Cheaper
                           fill than buying the breakout bar itself (the thing every breakout archetype
                           tried so far has done).
  liquidity_sweep_reversal: TRUE stop-run -- high/low wicks *beyond* the N-bar swing level, then CLOSES
                           back inside it, same bar -> fade. Stricter than sr_bounce (which only needs
                           a 0.2% proximity touch, no actual sweep).
  volatility_regime_breakout: the already-rejected plain Donchian breakout, gated to fire only when
                           ATR(14) is above its own 50-bar rolling median (expanding-volatility regime).
                           Tests whether regime-filtering an already-dead archetype revives it.
  failed_breakout_fade  : price closes beyond an N-bar high/low (a breakout), then within K bars closes
                           back inside that same range -> trade the reversal. Exploits the fakeout
                           itself rather than filtering it out.
  double_confirmation_momentum: RSI(9) AND Stochastic(14,3,3) both turn out of the same extreme zone on
                           the same bar -> reversal. Confluence of two independent oscillators; every
                           prior oscillator archetype here used exactly one.

Market universe widened per Adrian's "no limit" -- indices/metals/energy/fx/crypto/stocks never tested
intraday in this repo before (names taken from daily_lab.py's UNIVERSE, so they're confirmed real XM
symbols). Spread/point come from a real MT5 symbol_info() snapshot at fetch time (meta.json sidecar),
not guessed -- more robust than strategy_lab.point()'s hardcoded per-symbol-class table.

Costs/fills/discipline: identical harness to strategy_lab.simulate() (ATR stop, RR target, signal on
closed bar, entry at next open except where noted, buy at ask/sell at bid, worst-case stop-before-target
on an ambiguous bar, one position at a time). train/test split, param grid fit on TRAIN ONLY.

    poetry run python research/day_trader2_lab.py fetch
    poetry run python research/day_trader2_lab.py run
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
from power_of_2_lab import ALL_MARKETS, _extcost
from power_of_2_lab import load_ext as _load_core
from strategy_lab import LAB, MARKETS, Result, atr, rsi, simulate
from strategy_lab import cost as _cost_core

META_PATH = LAB / "day_trader2_meta.json"

# key -> real MT5 symbol. Chosen from daily_lab.UNIVERSE (confirmed-real XM symbols), excluding
# everything already covered intraday by strategy_lab/power_of_2_lab's MARKETS/ALL_MARKETS.
NEW_MARKETS: dict[str, str] = {
    # indices
    "UK100": "UK100Cash",
    "FRA40": "FRA40Cash",
    "EU50": "EU50Cash",
    "JP225": "JP225Cash",
    "AUS200": "AUS200Cash",
    "HK50": "HK50Cash",
    "CA60": "CA60Cash",
    "SA40": "SA40Cash",
    # metals / energy
    "SILVER": "SILVER",
    "XPTUSD": "XPTUSD",
    "OIL": "OILCash",
    "BRENT": "BRENTCash",
    "NGAS": "NGASCash",
    # fx crosses not already tested
    "USDCHF": "USDCHF",
    "USDCAD": "USDCAD",
    "NZDUSD": "NZDUSD",
    "AUDJPY": "AUDJPY",
    "EURAUD": "EURAUD",
    "CADJPY": "CADJPY",
    "CHFJPY": "CHFJPY",
    # crypto beyond BTC/ETH/SOL
    "XRPUSD": "XRPUSD",
    "LTCUSD": "LTCUSD",
    "DOGEUSD": "DOGEUSD",
    "ADAUSD": "ADAUSD",
    # liquid single stocks, intraday (distinct from momentum_burst_lab's daily-only test)
    "TSLA": "Tesla",
    "AMD": "AdvMicroDev",
    "NFLX": "Netflix",
    "AAPL": "Apple",
}


# ---------------------------------------------------------------- data
def fetch(bars: int, tf_names: list[str]) -> None:
    import MetaTrader5 as mt5  # noqa: N813

    if not mt5.initialize():
        sys.exit(f"MT5 initialize failed: {mt5.last_error()}")
    LAB.mkdir(parents=True, exist_ok=True)
    tf_map = {"M15": mt5.TIMEFRAME_M15, "M5": mt5.TIMEFRAME_M5}
    meta: dict[str, dict] = json.loads(META_PATH.read_text()) if META_PATH.exists() else {}
    for key, sym in NEW_MARKETS.items():
        if not mt5.symbol_select(sym, True):
            print(f"{key} ({sym}): not selectable, skipping")
            continue
        info = mt5.symbol_info(sym)
        if info is None:
            print(f"{key}: no symbol_info")
            continue
        for tf_name in tf_names:
            p = LAB / f"{key}_{tf_name}.csv"
            if p.exists():
                continue
            r = mt5.copy_rates_from_pos(sym, tf_map[tf_name], 0, bars)
            if r is None or len(r) < 1500:
                print(f"{key} {tf_name}: too little history ({0 if r is None else len(r)})")
                continue
            df = pd.DataFrame(r)[["time", "open", "high", "low", "close", "spread"]]
            df["time"] = pd.to_datetime(df["time"], unit="s")
            df.to_csv(p, index=False)
            print(f"{key} {tf_name}: {len(df)} bars {df.time.iloc[0]} .. {df.time.iloc[-1]}")
        price = float(info.ask or info.bid or 1.0)
        recent_path = LAB / f"{key}_M15.csv"
        spread_pts = float(info.spread)
        if recent_path.exists():
            recent = pd.read_csv(recent_path, parse_dates=["time"])
            spread_pts = max(spread_pts, float(recent.spread.iloc[-500:].median()))
        meta[key] = {"point": info.point, "spread_frac": 1.2 * spread_pts * info.point / price}
    META_PATH.write_text(json.dumps(meta, indent=1))
    mt5.shutdown()


def load(key: str, tf: str) -> pd.DataFrame | None:
    p = LAB / f"{key}_{tf}.csv"
    if not p.exists():
        return None
    return pd.read_csv(p, parse_dates=["time"])


def cost(key: str, df: pd.DataFrame) -> np.ndarray:
    meta = json.loads(META_PATH.read_text())[key]
    return meta["spread_frac"] * df.close.to_numpy()


# ---------------------------------------------------------------- archetypes
def sig_breakout_retest(df: pd.DataFrame, p: dict) -> np.ndarray:
    n, k = p["n"], p["k"]
    hi_n = df.high.rolling(n).max().shift()
    lo_n = df.low.rolling(n).min().shift()
    brk_up = ((df.close > hi_n) & (df.close.shift() <= hi_n.shift())).to_numpy()
    brk_dn = ((df.close < lo_n) & (df.close.shift() >= lo_n.shift())).to_numpy()
    hi_arr, lo_arr = hi_n.to_numpy(), lo_n.to_numpy()
    high, low = df.high.to_numpy(), df.low.to_numpy()
    sig = np.zeros(len(df))
    pending = None  # (direction, level, expiry)
    for i in range(len(df)):
        if pending is not None:
            direction, level, expiry = pending
            touched = (direction == 1 and low[i] <= level) or (direction == -1 and high[i] >= level)
            if touched:
                sig[i] = direction
                pending = None
                continue
            if i >= expiry:
                pending = None
        if pending is None:
            if brk_up[i]:
                pending = (1, hi_arr[i], i + k)
            elif brk_dn[i]:
                pending = (-1, lo_arr[i], i + k)
    return sig


def sig_liquidity_sweep_reversal(df: pd.DataFrame, p: dict) -> np.ndarray:
    n = p["n"]
    sw_hi = df.high.rolling(n).max().shift()
    sw_lo = df.low.rolling(n).min().shift()
    up = (df.low < sw_lo) & (df.close > sw_lo)
    dn = (df.high > sw_hi) & (df.close < sw_hi)
    return np.where(up, 1, np.where(dn, -1, 0))


def sig_volatility_regime_breakout(df: pd.DataFrame, p: dict) -> np.ndarray:
    n = p["n"]
    hi_n = df.high.rolling(n).max().shift()
    lo_n = df.low.rolling(n).min().shift()
    a = atr(df, 14)
    expanding = a > a.rolling(50).median()
    up = (df.close > hi_n) & expanding
    dn = (df.close < lo_n) & expanding
    return np.where(up, 1, np.where(dn, -1, 0))


def sig_failed_breakout_fade(df: pd.DataFrame, p: dict) -> np.ndarray:
    n, k = p["n"], p["k"]
    hi_n = df.high.rolling(n).max().to_numpy()
    lo_n = df.low.rolling(n).min().to_numpy()
    close = df.close.to_numpy()
    brk_up = df.close.to_numpy() > hi_n
    brk_dn = df.close.to_numpy() < lo_n
    sig = np.zeros(len(df))
    pending = None  # (direction, level, expiry, start)
    for i in range(len(df)):
        if pending is not None:
            direction, level, expiry, start = pending
            failed = (direction == 1 and close[i] < level) or (direction == -1 and close[i] > level)
            if failed and i > start:
                sig[i] = -direction
                pending = None
                continue
            if i >= expiry:
                pending = None
        if pending is None:
            if brk_up[i]:
                pending = (1, hi_n[i], i + k, i)
            elif brk_dn[i]:
                pending = (-1, lo_n[i], i + k, i)
    return sig


def sig_double_confirmation_momentum(df: pd.DataFrame, p: dict) -> np.ndarray:
    lvl = p["lvl"]
    r = rsi(df.close, 9)
    low14 = df.low.rolling(14).min()
    high14 = df.high.rolling(14).max()
    kk = (100 * (df.close - low14) / (high14 - low14).replace(0, np.nan)).rolling(3).mean()
    dd = kk.rolling(3).mean()
    r_up = (r.shift() < lvl) & (r >= lvl)
    r_dn = (r.shift() > 100 - lvl) & (r <= 100 - lvl)
    k_up = (kk.shift() < dd.shift()) & (kk >= dd) & (dd < lvl)
    k_dn = (kk.shift() > dd.shift()) & (kk <= dd) & (dd > 100 - lvl)
    up = r_up & k_up
    dn = r_dn & k_dn
    return np.where(up, 1, np.where(dn, -1, 0))


ARCHETYPES: dict[str, tuple] = {
    "breakout_retest": (sig_breakout_retest, {"n": [20, 40], "k": [5, 10]}, 24),
    "liquidity_sweep_reversal": (sig_liquidity_sweep_reversal, {"n": [20, 40]}, 16),
    "volatility_regime_breakout": (sig_volatility_regime_breakout, {"n": [20, 40]}, 24),
    "failed_breakout_fade": (sig_failed_breakout_fade, {"n": [20, 40], "k": [3, 6]}, 16),
    "double_confirmation_momentum": (sig_double_confirmation_momentum, {"lvl": [20, 25]}, 16),
}
SL_GRID, RR_GRID = [1.0, 1.5, 2.0], [1.0, 1.5, 2.0]


def run(test_frac: float, only: list[str] | None, tf: str, universe: str) -> None:
    rows = []
    univ = NEW_MARKETS if universe == "new" else ALL_MARKETS
    for name, (fn, pgrid, max_hold) in ARCHETYPES.items():
        if only and name not in only:
            continue
        for key in univ:
            df = load(key, tf) if universe == "new" else _load_core(key, tf)
            if df is None or len(df) < 1500:
                continue
            sp_all = cost(key, df) if universe == "new" else (
                _cost_core(key, df) if key in MARKETS else _extcost(key, df)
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
    out = LAB / f"day_trader2_results_{tf}_{universe}.json"
    out.write_text(json.dumps(rows, indent=1, default=str))
    print(f"\nwrote {out}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["fetch", "run"])
    ap.add_argument("--bars", type=int, default=99_000)
    ap.add_argument("--test-frac", type=float, default=0.3)
    ap.add_argument("--only", nargs="*")
    ap.add_argument("--tf", default="M15")
    ap.add_argument("--tfs", nargs="*", default=["M15", "M5"])
    ap.add_argument("--universe", choices=["new", "core"], default="new")
    a = ap.parse_args()
    if a.cmd == "fetch":
        fetch(a.bars, a.tfs)
    else:
        run(a.test_frac, a.only, a.tf, a.universe)
