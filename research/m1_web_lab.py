"""M1 web-sourced strategy lab (Adrian, 2026-12-10: "look for winning trades online using M1,
research and test").

Web search turned up plenty of published M1 scalping rule sets, but no independently verified,
out-of-sample backtest behind any of them - nearly every source is a broker/vendor/education blog
making an unsourced claim. Three were specific enough to actually test (exact indicator + exact
trigger, not just "use RSI and Bollinger Bands"):

  bb_rsi_reversal    - Bollinger(20, 2sd) + RSI(9) reversal, entry only once price closes back
                        inside the band (the "rejection candle" version, not a blind band touch).
                        https://www.be4tradingforex.com/bollinger-band-scalping-systems/
  bb_squeeze_breakout- BandWidth contracts to a 100-bar low ("squeeze"), then trade the breakout
                        through either band in the squeeze's direction.
                        https://www.be4tradingforex.com/bollinger-band-scalping-systems/
  rsi_extreme_reversal- RSI(9) > 70 / < 30, blind counter-trend, no higher-timeframe filter - the
                        "RSI extremes" TradingView template.
                        https://www.tradingview.com/script/0DLK91nb-XAUUSD-1-Minute-Scalping-Strategy-Advanced-Strategy-for-Exits/

Two other published setups (EMA-ribbon with a conditional "no progress in 5-8 candles" time stop;
pullback-then-breakout with a 50%-giveback trailing exit) use exit mechanics this harness's fixed
SL/TP/hold `simulate()` can't express - held back rather than approximated; worth a bespoke
simulator only if these three show something real.

Reuses hf_lab/m1_lab's own data (data/lab/<KEY>_M1.csv, refreshed 2026-12-10: ~90k bars, the
terminal's current max-bars cap, ~3 months per market, 2026-08-26..2026-12-10), the same cost/fill
model (strategy_lab.simulate: signal on a closed bar, entry next bar's open, spread per bar =
max(1.2 x that bar's own spread, the typical active-hours spread x 1.2)), and the same discipline:
SL/TP/hold chosen by grid search on the first 70% of bars only, reported on the untouched last 30%.

    poetry run python research/m1_web_lab.py
"""

from __future__ import annotations

import itertools
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).parent))
from strategy_lab import Result, cost, point, rsi, simulate

LAB = Path("data/lab")
SESSION = {"GOLD": (10, 22), "NAS100": (16.5, 22.5), "US500": (16.5, 22.5), "US30": (16.5, 22.5), "GER40": (10, 18)}
GRID = {"sl_atr": [1.5, 3.0], "rr": [1.0, 2.0], "hold": [5, 15, 30, 60]}
FAMILIES = ["bb_rsi_reversal", "bb_squeeze_breakout", "rsi_extreme_reversal"]


def load_m1(key: str) -> pd.DataFrame:
    return pd.read_csv(LAB / f"{key}_M1.csv", parse_dates=["time"])


def signals(df: pd.DataFrame, name: str) -> np.ndarray:
    c = df.close
    m, sd = c.rolling(20).mean(), c.rolling(20).std()
    lower, upper = m - 2 * sd, m + 2 * sd
    if name == "bb_rsi_reversal":
        r9 = rsi(c, 9)
        touch_dn = (c <= lower) & (r9 < 30)
        touch_up = (c >= upper) & (r9 > 70)
        up = touch_dn.shift(fill_value=False) & (c > lower)  # confirmed back inside -> long
        dn = touch_up.shift(fill_value=False) & (c < upper)  # confirmed back inside -> short
    elif name == "bb_squeeze_breakout":
        width = (upper - lower) / m
        squeezed = width < width.rolling(100).quantile(0.10)
        up = squeezed.shift(fill_value=False) & (c > upper)
        dn = squeezed.shift(fill_value=False) & (c < lower)
    elif name == "rsi_extreme_reversal":
        r9 = rsi(c, 9)
        up, dn = r9 < 30, r9 > 70
    else:
        raise ValueError(name)
    return np.where(up, 1, np.where(dn, -1, 0))


def run() -> pd.DataFrame:
    rows = []
    for key in SESSION:
        df = load_m1(key)
        spreads = np.maximum(1.2 * df.spread.to_numpy() * point(key), cost(key, df))
        h = df.time.dt.hour + df.time.dt.minute / 60
        a, b = SESSION[key]
        sess = ((h >= a) & (h < b)).to_numpy()
        split = int(len(df) * 0.7)
        days_te = df.time.iloc[split:].dt.date.nunique()
        for fam in FAMILIES:
            sig = np.where(sess, signals(df, fam), 0)
            best = None
            for sl, rr, hold in itertools.product(*GRID.values()):
                res = simulate(df, sig, sl, rr, spreads, hold)
                tr = Result(res.r[res.t < split], res.t[res.t < split]).stats()
                if tr.get("n", 0) < 50:
                    continue
                score = tr["expR"] * np.sqrt(tr["n"])
                if best is None or score > best[0]:
                    best = (score, sl, rr, hold, res, tr)
            if best is None:
                print(f"  {key:6s} {fam:20s} <50 train signals, skipped")
                continue
            _, sl, rr, hold, res, tr = best
            te = Result(res.r[res.t >= split], res.t[res.t >= split]).stats()
            rows.append({"market": key, "family": fam, "sl_atr": sl, "rr": rr, "hold": hold,
                         "trades/day": round(te.get("n", 0) / max(days_te, 1), 1),
                         "train_n": tr["n"], "train_PF": tr["PF"], "train_expR": tr["expR"],
                         "test_n": te.get("n", 0), "test_PF": te.get("PF"), "test_expR": te.get("expR")})
            r = rows[-1]
            print(f"  {key:6s} {fam:20s} sl{sl} rr{rr} hold{hold:2d} | {r['trades/day']:4.1f}/day | TRAIN n{tr['n']} "
                  f"PF{tr['PF']} expR{tr['expR']} | TEST n{r['test_n']} PF{r['test_PF']} expR{r['test_expR']}",
                  flush=True)
    out = pd.DataFrame(rows)
    out.to_csv(LAB / "m1_web_lab.csv", index=False)
    return out


if __name__ == "__main__":
    out = run()
    ok = out[(out.train_PF > 1) & (out.test_PF > 1)]
    print(f"\n{len(out)} rows; positive in train AND test: {len(ok)}")
    if len(ok):
        print(ok.sort_values("test_PF", ascending=False).to_string(index=False))
