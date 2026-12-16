"""Goldmine (Bot 9, VWMA200+RSI-divergence) backtest harness.

Replicates vwma_div_bot.py's exact signal cascade - 1H VWMA200 bias -> 15M confirmations
(MSS/FVG/channel rejection) -> 5M core setup (VWMA200+RSI regular divergence) -> 1M precision
entry trigger - plus the fleet-wide TP/SL ratchet (trading_signal_bot.ratchet) and the
tier-0 reversal-protection exit, run bar-by-bar over cached data/lab/ history. Imports the
live cascade functions directly (core_5m_signal, h1_bias, confirmations_15m, swing_stop,
VwmaDivConfig) rather than reimplementing them, so this is a faithful replay of the same code
that runs live - not a lookalike.

Read-only research: does NOT touch vwma_div_bot.py, its config, state, or magic number
(570039) - that bot is Jay's and stays exactly as deployed. This script only asks whether
the SAME archetype clears the bar on new markets, as the basis for a possible separate
"Platinum" bot.

GOLD is included only as a validation check (does this harness reproduce vwma_div_bot.py's
own documented real-signal-history result: ~78 setups Aug-Nov 2026, baseline PF 0.81 /
with-reversal-check PF 2.17) - it is NOT a candidate, since Jay's bot already trades it live.

Window sizes passed to the cascade functions mirror the live bot's own MT5 fetch counts
exactly (see vwma_div_bot.VwmaDivBot.step: 1H/5M fetch cfg.vwma_period+60=260 bars, 15M fetch
max(channel_period, mss_max_lookback, fvg_lookback)+10=70 bars) so indicator warm-up behaves
identically to production, not like a backtest with the full history available.

Costs: spread (1.5x live spread, charged once at entry) and the broker's actual swap for the
holding direction (charges only; credits ignored), same convention as research/daily_lab.py.

Usage:
    poetry run python research/goldmine_lab.py                      # all candidates + GOLD check
    poetry run python research/goldmine_lab.py --symbols EURUSD,GER40
"""
from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from strategy_lab import Result  # noqa: E402

from trading_signal_bot import ratchet  # noqa: E402
from trading_signal_bot.indicators.market_structure import bearish_mss, bullish_mss  # noqa: E402
from trading_signal_bot.vwma_div_bot import (  # noqa: E402
    VwmaDivConfig,
    confirmations_15m,
    core_5m_signal,
    h1_bias,
    swing_stop,
)

LAB = ROOT / "data" / "lab"

# tag -> broker symbol actually traded; only EURUSD/GER40/NAS100/US30/US500 are candidates -
# GOLD is the validation check against vwma_div_bot.py's own documented backtest.
CANDIDATES = ["EURUSD", "GER40", "NAS100", "US30", "US500"]
VALIDATION_ONLY = ["GOLD"]

# Exactly the live bot's own MT5 fetch sizes (see VwmaDivBot.step) - NOT "give the backtest
# more history than live has" window sizes.
H1_WINDOW = VwmaDivConfig().vwma_period + 60  # 260
M5_WINDOW = VwmaDivConfig().vwma_period + 60  # 260
M15_WINDOW = max(VwmaDivConfig().channel_period, VwmaDivConfig().mss_max_lookback, VwmaDivConfig().fvg_lookback) + 10  # 70
PRECOMPUTE_BUFFER_DAYS = 3  # extra lead-in before the M1 window so trades armed right at its start still have bias/mss history


@dataclass
class Trade:
    symbol: str
    direction: str
    entry_time: pd.Timestamp
    exit_time: pd.Timestamp
    entry_price: float
    risk_distance: float
    r_multiple: float
    exit_reason: str
    tier_reached: int


def load_frames(tag: str) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    h1 = pd.read_csv(LAB / f"{tag}_H1_vol.csv", parse_dates=["time"])
    m15 = pd.read_csv(LAB / f"{tag}_M15.csv", parse_dates=["time"])
    m5_path = LAB / f"{tag}_M5_vol.csv"
    m5 = pd.read_csv(m5_path if m5_path.exists() else LAB / f"{tag}_M5.csv", parse_dates=["time"])
    m1 = pd.read_csv(LAB / f"{tag}_M1.csv", parse_dates=["time"])
    for df in (h1, m15, m5, m1):
        df.sort_values("time", inplace=True, ignore_index=True)
        df.drop_duplicates(subset="time", inplace=True, ignore_index=True)
    return h1, m15, m5, m1


def _range_idx(times: pd.Series, start: pd.Timestamp, end: pd.Timestamp) -> tuple[int, int]:
    arr = times.to_numpy()
    lo = int(np.searchsorted(arr, np.datetime64(start), side="left"))
    hi = int(np.searchsorted(arr, np.datetime64(end), side="right")) - 1
    return lo, hi


def precompute_bias(h1: pd.DataFrame, cfg: VwmaDivConfig, lo: int, hi: int) -> np.ndarray:
    out = np.full(len(h1), "NEUTRAL", dtype=object)
    for i in range(lo, hi + 1):
        window = h1.iloc[max(0, i - H1_WINDOW + 1) : i + 1]
        out[i] = h1_bias(window, cfg)
    return out


def precompute_mss(m15: pd.DataFrame, cfg: VwmaDivConfig, lo: int, hi: int) -> tuple[np.ndarray, np.ndarray]:
    bearish = np.zeros(len(m15), dtype=bool)
    bullish = np.zeros(len(m15), dtype=bool)
    for i in range(lo, hi + 1):
        window = m15.iloc[max(0, i - M15_WINDOW + 1) : i + 1]
        bearish[i] = bearish_mss(window.low, window.close, cfg.mss_left, cfg.mss_right, cfg.mss_max_lookback)
        bullish[i] = bullish_mss(window.high, window.close, cfg.mss_left, cfg.mss_right, cfg.mss_max_lookback)
    return bearish, bullish


def make_asof(close_times: np.ndarray, values: np.ndarray, default):
    def f(t: np.datetime64):
        idx = int(np.searchsorted(close_times, t, side="right")) - 1
        if idx < 0:
            return default
        return values[idx]

    return f


@dataclass
class ArmEvent:
    time: pd.Timestamp
    direction: str
    sl: float


def scan_arm_events(m5: pd.DataFrame, m15: pd.DataFrame, cfg: VwmaDivConfig, bias_at, lo: int, hi: int) -> list[ArmEvent]:
    m15_close = (m15.time + pd.Timedelta(minutes=15)).to_numpy()
    events: list[ArmEvent] = []
    for i in range(lo, hi + 1):
        window5 = m5.iloc[max(0, i - M5_WINDOW + 1) : i + 1]
        if len(window5) < cfg.vwma_period + cfg.vwma_slope_lookback + 1:
            continue
        direction, details = core_5m_signal(window5, cfg)
        if direction is None:
            continue
        close_time = m5.time.iloc[i] + pd.Timedelta(minutes=5)
        bias = bias_at(np.datetime64(close_time))
        if bias not in (direction, "NEUTRAL"):
            continue
        j15 = int(np.searchsorted(m15_close, np.datetime64(close_time), side="right")) - 1
        if j15 < 0:
            continue
        window15 = m15.iloc[max(0, j15 - M15_WINDOW + 1) : j15 + 1]
        extra = int(details.get(f"engulfing_{direction}", False))
        extra += confirmations_15m(window15, direction, cfg)
        if extra < cfg.min_additional_confirmations:
            continue
        sl = swing_stop(window5, direction, cfg)
        events.append(ArmEvent(time=close_time, direction=direction, sl=sl))
    return events


@dataclass
class SymbolCtx:
    tag: str
    arm_events: list[ArmEvent]
    bias_at: object
    mss_bearish_at: object
    mss_bullish_at: object
    m1_time: np.ndarray
    m1_open: np.ndarray
    m1_high: np.ndarray
    m1_low: np.ndarray
    m1_close: np.ndarray


def prepare_symbol(tag: str, cfg: VwmaDivConfig) -> SymbolCtx | None:
    """Precompute bias/structure arrays and scan for setup-arm events once per symbol - shared
    by both the baseline and with-reversal-protection runs, which only differ in exit logic."""
    h1, m15, m5, m1 = load_frames(tag)
    if len(m1) < 100:
        print(f"{tag}: not enough M1 history, skipping")
        return None
    m1_start, m1_end = m1.time.iloc[0], m1.time.iloc[-1]
    lead_start = m1_start - pd.Timedelta(days=PRECOMPUTE_BUFFER_DAYS)

    h1_lo, h1_hi = _range_idx(h1.time, lead_start, m1_end)
    m15_lo, m15_hi = _range_idx(m15.time, lead_start, m1_end)
    m5_lo, m5_hi = _range_idx(m5.time, lead_start, m1_end)
    if min(h1_hi - h1_lo, m15_hi - m15_lo, m5_hi - m5_lo) < M5_WINDOW:
        print(f"{tag}: insufficient overlapping H1/M15/M5 history around the M1 window, skipping")
        return None

    bias_after = precompute_bias(h1, cfg, h1_lo, h1_hi)
    h1_close = (h1.time + pd.Timedelta(hours=1)).to_numpy()
    bias_at = make_asof(h1_close, bias_after, "NEUTRAL")

    mss_bearish, mss_bullish = precompute_mss(m15, cfg, m15_lo, m15_hi)
    m15_close = (m15.time + pd.Timedelta(minutes=15)).to_numpy()
    mss_bearish_at = make_asof(m15_close, mss_bearish, False)
    mss_bullish_at = make_asof(m15_close, mss_bullish, False)

    print(f"{tag}: scanning {m5_hi - m5_lo + 1} 5M bars for setups "
          f"({m5.time.iloc[m5_lo]} -> {m5.time.iloc[m5_hi]}) ...")
    arm_events = scan_arm_events(m5, m15, cfg, bias_at, m5_lo, m5_hi)
    print(f"{tag}: {len(arm_events)} setup(s) armed")

    return SymbolCtx(
        tag=tag, arm_events=arm_events, bias_at=bias_at,
        mss_bearish_at=mss_bearish_at, mss_bullish_at=mss_bullish_at,
        m1_time=m1.time.to_numpy(), m1_open=m1.open.to_numpy(),
        m1_high=m1.high.to_numpy(), m1_low=m1.low.to_numpy(), m1_close=m1.close.to_numpy(),
    )


def simulate_trades(ctx: SymbolCtx, cfg: VwmaDivConfig, use_reversal_protection: bool) -> list[Trade]:
    arm_events = ctx.arm_events
    bias_at, mss_bearish_at, mss_bullish_at = ctx.bias_at, ctx.mss_bearish_at, ctx.mss_bullish_at
    m1_time, m1_open, m1_high, m1_low, m1_close = (
        ctx.m1_time, ctx.m1_open, ctx.m1_high, ctx.m1_low, ctx.m1_close,
    )

    trades: list[Trade] = []
    pending: dict | None = None
    i_arm = 0
    i_m1 = 0
    n_m1 = len(m1_time)
    timeout = pd.Timedelta(minutes=cfg.pending_timeout_minutes)

    while i_m1 < n_m1:
        t = m1_time[i_m1]
        just_armed = False
        while i_arm < len(arm_events) and np.datetime64(arm_events[i_arm].time) <= t:
            ev = arm_events[i_arm]
            pending = {"direction": ev.direction, "armed_at": np.datetime64(ev.time), "sl": ev.sl}
            i_arm += 1
            just_armed = True

        if pending is not None and not just_armed:
            if t - pending["armed_at"] > np.timedelta64(timeout):
                pending = None
            else:
                is_buy = pending["direction"] == "BUY"
                triggered = (m1_close[i_m1] > m1_open[i_m1]) if is_buy else (m1_close[i_m1] < m1_open[i_m1])
                if triggered:
                    entry_price = float(m1_close[i_m1])
                    sl = float(pending["sl"])
                    risk_distance = abs(entry_price - sl)
                    pending = None
                    if risk_distance > 0:
                        trade = _simulate_trade_lifecycle(
                            is_buy, entry_price, pd.Timestamp(t), risk_distance,
                            m1_time, m1_high, m1_low, m1_close, i_m1 + 1,
                            bias_at, mss_bearish_at, mss_bullish_at, use_reversal_protection,
                        )
                        trades.append(
                            Trade(
                                symbol=ctx.tag, direction="BUY" if is_buy else "SELL",
                                entry_time=pd.Timestamp(t), exit_time=trade.exit_time, entry_price=entry_price,
                                risk_distance=risk_distance, r_multiple=trade.r_multiple,
                                exit_reason=trade.exit_reason, tier_reached=trade.tier_reached,
                            )
                        )
                        exit_idx = int(np.searchsorted(m1_time, np.datetime64(trade.exit_time), side="right"))
                        i_m1 = max(i_m1 + 1, exit_idx)
                        continue
        i_m1 += 1
    return trades


@dataclass
class _RawExit:
    exit_time: pd.Timestamp
    r_multiple: float  # gross, pre-cost
    exit_reason: str
    tier_reached: int


def _simulate_trade_lifecycle(
    is_buy: bool, entry_price: float, entry_time: pd.Timestamp, risk_distance: float,
    m1_time: np.ndarray, m1_high: np.ndarray, m1_low: np.ndarray, m1_close: np.ndarray,
    start_idx: int, bias_at, mss_bearish_at, mss_bullish_at, use_reversal_protection: bool,
) -> _RawExit:
    sign = 1.0 if is_buy else -1.0
    sl = entry_price - sign * risk_distance
    tier = 0
    remaining = 1.0
    partials_done: set[int] = set()
    pnl_price = 0.0
    n = len(m1_time)
    direction = "BUY" if is_buy else "SELL"

    for k in range(start_idx, n):
        fav = m1_high[k] if is_buy else m1_low[k]
        r_fav = (fav - entry_price) * sign / risk_distance
        new_tier = tier
        while ratchet.tier_trigger_r(new_tier + 1) <= r_fav:
            new_tier += 1
        for level in ratchet.PARTIAL_CLOSE_TIERS:
            if level <= new_tier and level not in partials_done:
                exit_px = entry_price + sign * ratchet.tier_trigger_r(level) * risk_distance
                pnl_price += (exit_px - entry_price) * sign * ratchet.PARTIAL_CLOSE_FRACTION
                remaining -= ratchet.PARTIAL_CLOSE_FRACTION
                partials_done.add(level)
        if new_tier > tier:
            tier = new_tier
            sl = entry_price + sign * ratchet.tier_sl_r(tier) * risk_distance

        adv = m1_low[k] if is_buy else m1_high[k]
        hit = (adv <= sl) if is_buy else (adv >= sl)
        if hit:
            pnl_price += (sl - entry_price) * sign * remaining
            r_gross = pnl_price / risk_distance
            return _RawExit(pd.Timestamp(m1_time[k]), r_gross, "SL", tier)

        if use_reversal_protection and tier == 0:
            t = m1_time[k]
            bias = bias_at(t)
            against_bias = bias not in (direction, "NEUTRAL")
            structure_against = mss_bearish_at(t) if is_buy else mss_bullish_at(t)
            if against_bias or structure_against:
                exit_px = m1_close[k]
                pnl_price += (exit_px - entry_price) * sign * remaining
                r_gross = pnl_price / risk_distance
                return _RawExit(pd.Timestamp(m1_time[k]), r_gross, "REVERSAL", tier)

    exit_px = m1_close[-1]
    pnl_price += (exit_px - entry_price) * sign * remaining
    r_gross = pnl_price / risk_distance
    return _RawExit(pd.Timestamp(m1_time[-1]), r_gross, "CENSORED", tier)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbols", default=",".join(CANDIDATES))
    ap.add_argument("--test-frac", type=float, default=0.3)
    ap.add_argument("--skip-validation", action="store_true")
    args = ap.parse_args()

    cost_meta_all = json.loads((LAB / "goldmine_cost_meta.json").read_text())
    cfg = VwmaDivConfig()  # same defaults vwma_div_bot.py ships with live (sr/crt off, min_conf=1)

    tags = [s.strip() for s in args.symbols.split(",") if s.strip()]
    if not args.skip_validation:
        tags = tags + [t for t in VALIDATION_ONLY if t not in tags]

    rows = []
    for tag in tags:
        if tag not in cost_meta_all:
            print(f"{tag}: no cost metadata, skipping")
            continue
        meta = cost_meta_all[tag]
        is_validation = tag in VALIDATION_ONLY

        ctx = prepare_symbol(tag, cfg)
        if ctx is None:
            rows.append({"symbol": tag, "variant": "baseline", "validation_only": is_validation, "n": 0})
            rows.append({"symbol": tag, "variant": "with_reversal", "validation_only": is_validation, "n": 0})
            continue

        for label, use_reversal in (("baseline", False), ("with_reversal", True)):
            trades = simulate_trades(ctx, cfg, use_reversal)
            if not trades:
                rows.append({"symbol": tag, "variant": label, "validation_only": is_validation, "n": 0})
                continue
            df = pd.DataFrame([t.__dict__ for t in trades]).sort_values("entry_time")
            # cost: spread once at entry + swap per night held, both in R terms
            nights = (df.exit_time - df.entry_time).dt.total_seconds() / 86400.0
            swap_frac = np.where(df.direction == "BUY", meta["swap_long_frac"], meta["swap_short_frac"])
            cost_r = (meta["spread_frac"] * df.entry_price + swap_frac * df.entry_price * nights.clip(lower=0)) / df.risk_distance
            net_r = df.r_multiple - cost_r
            r = net_r.to_numpy()
            t_idx = np.arange(len(r))
            res = Result(r, t_idx)
            split_time = df.entry_time.iloc[int(len(df) * (1 - args.test_frac))] if len(df) > 1 else df.entry_time.iloc[-1]
            is_test = (df.entry_time >= split_time).to_numpy()
            tr = Result(r[~is_test], t_idx[~is_test]).stats()
            te = Result(r[is_test], t_idx[is_test]).stats()
            al = res.stats()
            rows.append({
                "symbol": tag, "variant": label, "validation_only": is_validation,
                "n": al.get("n", 0), "win%": al.get("win%"), "PF": al.get("PF"),
                "expR": al.get("expR"), "totR": al.get("totR"), "maxDD_R": al.get("maxDD_R"),
                "train_n": tr.get("n", 0), "train_PF": tr.get("PF"), "train_expR": tr.get("expR"),
                "test_n": te.get("n", 0), "test_PF": te.get("PF"), "test_expR": te.get("expR"),
                "exit_reasons": df.exit_reason.value_counts().to_dict(),
            })
            out_csv = LAB / f"_goldmine_lab_{tag}_{label}.csv"
            df.assign(net_r=net_r).to_csv(out_csv, index=False)

    out = pd.DataFrame(rows)
    pd.set_option("display.width", 240)
    pd.set_option("display.max_columns", 30)
    print("\n=== Goldmine archetype backtest (candidates + GOLD validation) ===")
    print(out.to_string(index=False))
    out.to_csv(LAB / "goldmine_lab_results.csv", index=False)

    ok = out[(~out.validation_only) & (out.variant == "with_reversal") & (out.n >= 15)
             & (out.train_expR > 0) & (out.test_expR > 0) & (out.train_PF >= 1.1) & (out.test_PF >= 1.2)]
    print("\n=== PASSED (candidates only, with-reversal variant, train+test positive, train PF>=1.1, test PF>=1.2) ===")
    print(ok.to_string(index=False) if len(ok) else "(none)")


if __name__ == "__main__":
    main()
