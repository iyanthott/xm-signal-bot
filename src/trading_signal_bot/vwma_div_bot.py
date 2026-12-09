"""Bot 9 "Goldmine" - VWMA200 + RSI Divergence (Gold): Jay's multi-timeframe spec, forward-tested on XAUUSD.
Jay's own bot (owned by him on the XM Signals dashboard, not Adrian) - see CHECKLIST.md.

Rules (from Jay's PDF spec, plan approved 2026-12-03):
  bias   : 1H VWMA200 trend must not oppose the direction (flat/rising for BUY, flat/falling for SELL)
  setup  : on each closed 5M bar - close beyond VWMA200(5M) in the trade direction, VWMA200(5M) slope
           agrees, RSI(14) regular divergence confirmed, RSI recovering from oversold/overbought, and
           the candle closes through the prior bar's high/low
  confirm: at least `min_additional_confirmations` of {5M engulfing, 15M MSS, 15M FVG, 15M channel
           rejection, 15M support/resistance rejection, 15M CRT liquidity sweep} - the PDF lists
           these as a confluence menu, not a strict AND of all six. The last two (from Jay's
           2026-12-04 CRT/support-resistance follow-up) default OFF (`enable_sr_rejection` /
           `enable_crt_sweep`) so shipping them doesn't change live behavior until Jay turns them on
           from the website.
  entry  : the next closed 1M candle in the setup's direction (the "precision entry/execution"
           timeframe); the setup expires if none arrives within `pending_timeout_minutes`
  stop   : beyond the most recent `sl_lookback`-bar swing low/high on 5M, plus a small buffer
  exits  : Adrian's fleet-wide TP/SL ratchet (trading_signal_bot.ratchet, updated 2026-12-09, also
           flagged to Jay - applies to every live bot, not just this one): checkpoints at 1.5R,
           2.25R, 3.375R, 5.0625R, ... (each x1.5 of the last, unbounded). The first 3 checkpoints
           each take a 25% partial close of the ORIGINAL position size (75% total); the stop
           ratchets up to 80% of whichever checkpoint was just reached (1.2R, 1.8R, 2.7R, 4.05R,
           ...). There is no final take-profit - the remaining 25% runner just keeps trailing,
           checkpoint after checkpoint, until price reverses enough to hit the current stop.
           Replaces this bot's previous bot-managed 1R/2R/3R 50%-partial ladder.
  reversal protection (added 2026-12-09, not in Jay's original PDF - flagged to him): while the
           ratchet is still at tier 0 (no profit locked in yet), close the whole position
           immediately if the 1H bias flips against the trade or 15M market structure (MSS) breaks
           against it, instead of riding to the original swing stop. Backtested against Goldmine's
           real signal history (78 setups, Aug-Nov 2026): baseline PF 0.81 (net -$43.50, worst
           trade -$101) vs with this check PF 2.17 (net +$104.09, worst trade -$17.96). Once the
           ratchet reaches tier 1 the stop is already in profit, so this check no longer applies -
           see VwmaDivBot._manage_open_trades.
  one position at a time; forward-test/demo only (DemoTrader enforces it)

Dynamic channel defaults to a 20-bar Donchian channel on 15M - Jay's exact TradingView indicator/
period was not given in the PDF spec; flag Adrian if this should be something else.
    poetry run python -m trading_signal_bot.vwma_div_bot          (reads .env; see .env.example XM_VWMADIV_*)
Pause trading instantly: create data/vwma_div/TRADING_PAUSED
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import signal as os_signal
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pandas as pd

from trading_signal_bot import ratchet
from trading_signal_bot.indicators.candle_patterns import (
    bearish_engulfing,
    bullish_engulfing,
    closes_above_prior_high,
    closes_below_prior_low,
)
from trading_signal_bot.indicators.channels import (
    donchian_channel,
    rejected_from_lower_channel,
    rejected_from_upper_channel,
)
from trading_signal_bot.indicators.crt_signals import (
    bearish_crt_sweep_reclaim,
    bearish_sr_rejection,
    bullish_crt_sweep_reclaim,
    bullish_sr_rejection,
)
from trading_signal_bot.indicators.divergence import bearish_divergence, bullish_divergence
from trading_signal_bot.indicators.fvg import bearish_fvg_present, bullish_fvg_present
from trading_signal_bot.indicators.market_structure import bearish_mss, bullish_mss
from trading_signal_bot.indicators.rsi import (
    calculate_rsi,
    declined_from_overbought,
    recovered_from_oversold,
)
from trading_signal_bot.indicators.vwma import (
    calculate_vwma,
    vwma_allows_buy,
    vwma_allows_sell,
    vwma_trend,
)
from trading_signal_bot.models import Direction, Scenario, Signal
from trading_signal_bot.trader import DemoTrader, TradeConfig

VWMA_DIV_MAGIC = 570039
GOLDMINE_SCHEMA_VERSION = 1
GOLDMINE_REMOTE_SETTINGS_PATH = "/api/bot/goldmine-settings"
REMOTE_STATE_FILE = Path("data/vwma_div/remote_settings_state.json")
LOG = logging.getLogger("VwmaDivBot")


# ---------------------------------------------------------------- config
@dataclass(frozen=True)
class VwmaDivConfig:
    symbol: str = "XAUUSD"
    broker_symbol: str = "GOLD"
    vwma_period: int = 200
    vwma_slope_lookback: int = 10
    vwma_flat_pct: float = 0.0005
    rsi_period: int = 14
    rsi_oversold: float = 40.0
    rsi_overbought: float = 60.0
    rsi_lookback: int = 10
    divergence_left: int = 3
    divergence_right: int = 3
    divergence_max_lookback: int = 60
    channel_period: int = 20
    channel_tolerance_pct: float = 0.0015
    mss_left: int = 3
    mss_right: int = 3
    mss_max_lookback: int = 60
    fvg_lookback: int = 20
    enable_sr_rejection: bool = False
    enable_crt_sweep: bool = False
    crt_sweep_bars: int = 3
    min_additional_confirmations: int = 1
    sl_lookback: int = 20
    sl_buffer_pct: float = 0.0005
    pending_timeout_minutes: float = 15.0
    state_file: Path = Path("data/vwma_div/state.json")


def _flag(raw: str | None) -> bool:
    return str(raw or "").strip().lower() in {"1", "true", "yes", "on"}


# Website -> env-var-name mapping for the fields Jay can edit on the XM Signals dashboard
# (see xm-web lib/signals/goldmine-types.ts). Values already applied from a previous poll are cached
# in REMOTE_STATE_FILE and take priority over the raw env vars below - see _apply_remote_overrides.
_REMOTE_SETTINGS_ENV_MAP: dict[str, str] = {
    "enabled": "XM_VWMADIV_ENABLED",
    "riskPct": "XM_VWMADIV_RISK_PCT",
    "minAdditionalConfirmations": "XM_VWMADIV_MIN_CONFIRMATIONS",
    "pendingTimeoutMinutes": "XM_VWMADIV_PENDING_TIMEOUT_MIN",
    "dailyLossPct": "XM_VWMADIV_DAILY_LOSS_PCT",
    "enableSrRejectionConfirmation": "XM_VWMADIV_ENABLE_SR_REJECTION",
    "enableCrtSweepConfirmation": "XM_VWMADIV_ENABLE_CRT_SWEEP",
}


def _load_remote_state(path: Path = REMOTE_STATE_FILE) -> dict[str, Any]:
    try:
        return dict(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return {}


def _load_remote_overrides(path: Path = REMOTE_STATE_FILE) -> dict[str, Any]:
    return dict(_load_remote_state(path).get("settings", {}))


def _apply_remote_overrides(
    env: Mapping[str, str | None], overrides: Mapping[str, Any] | None = None
) -> dict[str, str | None]:
    resolved = overrides if overrides is not None else _load_remote_overrides()
    merged = dict(env)
    for remote_key, env_key in _REMOTE_SETTINGS_ENV_MAP.items():
        if remote_key not in resolved:
            continue
        value = resolved[remote_key]
        merged[env_key] = "1" if value is True else "0" if value is False else str(value)
    return merged


def validate_goldmine_remote_settings(raw: Any) -> dict[str, Any]:
    """Mirrors xm-web's parseGoldmineSettings bounds exactly. Raises ValueError on anything malformed."""
    if not isinstance(raw, dict):
        raise ValueError("settings payload is not an object")
    if raw.get("schemaVersion") != GOLDMINE_SCHEMA_VERSION:
        raise ValueError(
            f"unsupported schemaVersion {raw.get('schemaVersion')!r} (bot understands {GOLDMINE_SCHEMA_VERSION})"
        )

    def _bool(key: str) -> bool:
        value = raw.get(key)
        if not isinstance(value, bool):
            raise ValueError(f"{key} must be a boolean")
        return value

    def _bool_optional(key: str, default: bool) -> bool:
        # Additive v1 fields (2026-12-04 CRT/support-resistance follow-up): treated as optional so a
        # bot deploy and a website deploy can land in either order without rejecting every settings
        # poll in between.
        value = raw.get(key, default)
        if not isinstance(value, bool):
            raise ValueError(f"{key} must be a boolean")
        return value

    def _num(key: str, lo: float, hi: float) -> float:
        value = raw.get(key)
        if isinstance(value, bool) or not isinstance(value, int | float):
            raise ValueError(f"{key} must be a number")
        if not (lo <= value <= hi):
            raise ValueError(f"{key} must be between {lo} and {hi}")
        return float(value)

    return {
        "enabled": _bool("enabled"),
        "riskPct": _num("riskPct", 0.05, 2.0),
        "minAdditionalConfirmations": _num("minAdditionalConfirmations", 0, 6),
        "pendingTimeoutMinutes": _num("pendingTimeoutMinutes", 1.0, 120.0),
        "dailyLossPct": _num("dailyLossPct", 0.5, 10.0),
        "enableSrRejectionConfirmation": _bool_optional("enableSrRejectionConfirmation", False),
        "enableCrtSweepConfirmation": _bool_optional("enableCrtSweepConfirmation", False),
    }


def load_vwma_div_config(env: Mapping[str, str | None]) -> tuple[VwmaDivConfig, TradeConfig]:
    env = _apply_remote_overrides(env)
    def num(name: str, default: float, lo: float, hi: float) -> float:
        raw = env.get(name)
        if raw in (None, ""):
            return default
        try:
            value = float(str(raw))
        except ValueError as exc:
            raise ValueError(f"{name} must be a number") from exc
        if not (lo <= value <= hi):
            raise ValueError(f"{name} must be between {lo} and {hi}")
        return value

    cfg = VwmaDivConfig(
        symbol=(env.get("XM_VWMADIV_SYMBOL") or "XAUUSD").strip(),
        broker_symbol=(env.get("XM_VWMADIV_BROKER_SYMBOL") or "GOLD").strip(),
        enable_sr_rejection=_flag(env.get("XM_VWMADIV_ENABLE_SR_REJECTION")),
        enable_crt_sweep=_flag(env.get("XM_VWMADIV_ENABLE_CRT_SWEEP")),
        min_additional_confirmations=int(num("XM_VWMADIV_MIN_CONFIRMATIONS", 1, 0, 6)),
        pending_timeout_minutes=num("XM_VWMADIV_PENDING_TIMEOUT_MIN", 15.0, 1.0, 120.0),
        state_file=Path(env.get("XM_VWMADIV_STATE_FILE") or "data/vwma_div/state.json"),
    )
    trade = TradeConfig(
        enabled=_flag(env.get("XM_VWMADIV_ENABLED")),
        symbols=(cfg.symbol,),
        risk_pct=num("XM_VWMADIV_RISK_PCT", 0.75, 0.05, 2.0),
        rr=0.0,  # no broker take-profit: TP1/TP2/TP3 are managed by this bot
        daily_loss_pct=num("XM_VWMADIV_DAILY_LOSS_PCT", 2.0, 0.5, 10.0),
        kill_file=Path(env.get("XM_VWMADIV_KILL_FILE") or "data/vwma_div/TRADING_PAUSED"),
        state_file=Path(env.get("XM_VWMADIV_TRADE_STATE_FILE") or "data/vwma_div/trades.json"),
        magic=int(num("XM_VWMADIV_MAGIC", VWMA_DIV_MAGIC, 1, 2_000_000_000)),
        scenarios=frozenset({Scenario.VWMA_DIV_BUY, Scenario.VWMA_DIV_SELL}),
        label="[GOLDMINE]",
        risk_cap_pct=num("XM_RISK_CAP_PCT", 5.0, 0.0, 100.0),
    )
    return cfg, trade


# ---------------------------------------------------------------- pure signal logic
def core_5m_signal(closed: pd.DataFrame, cfg: VwmaDivConfig) -> tuple[str | None, dict[str, Any]]:
    """Core 6-condition BUY/SELL setup (PDF section 2/3) off the last closed 5M bar."""
    if len(closed) < cfg.vwma_period + cfg.vwma_slope_lookback + 1:
        return None, {}
    vwma = calculate_vwma(closed.close, closed.tick_volume, cfg.vwma_period)
    if bool(vwma.isna().iloc[-1]):
        return None, {}
    rsi = calculate_rsi(closed.close, cfg.rsi_period)
    trend = vwma_trend(vwma, cfg.vwma_slope_lookback, cfg.vwma_flat_pct)
    last_close = float(closed.close.iloc[-1])
    last_vwma = float(vwma.iloc[-1])
    details: dict[str, Any] = {
        "close": last_close,
        "vwma": last_vwma,
        "trend": trend,
        "rsi": None if bool(rsi.isna().iloc[-1]) else float(rsi.iloc[-1]),
        "engulfing_BUY": bullish_engulfing(closed.open, closed.close),
        "engulfing_SELL": bearish_engulfing(closed.open, closed.close),
    }
    buy = (
        last_close > last_vwma
        and vwma_allows_buy(trend)
        and bullish_divergence(
            closed.close, rsi, cfg.divergence_left, cfg.divergence_right, cfg.divergence_max_lookback
        )
        and recovered_from_oversold(rsi, cfg.rsi_oversold, cfg.rsi_lookback)
        and closes_above_prior_high(closed.high, closed.close)
    )
    if buy:
        return "BUY", details
    sell = (
        last_close < last_vwma
        and vwma_allows_sell(trend)
        and bearish_divergence(
            closed.close, rsi, cfg.divergence_left, cfg.divergence_right, cfg.divergence_max_lookback
        )
        and declined_from_overbought(rsi, cfg.rsi_overbought, cfg.rsi_lookback)
        and closes_below_prior_low(closed.low, closed.close)
    )
    if sell:
        return "SELL", details
    return None, details


def h1_bias(closed_1h: pd.DataFrame, cfg: VwmaDivConfig) -> str:
    """"BUY" / "SELL" / "NEUTRAL" major-trend bias (PDF section 7) from 1H VWMA200."""
    if len(closed_1h) < cfg.vwma_period + cfg.vwma_slope_lookback + 1:
        return "NEUTRAL"
    vwma = calculate_vwma(closed_1h.close, closed_1h.tick_volume, cfg.vwma_period)
    if bool(vwma.isna().iloc[-1]):
        return "NEUTRAL"
    trend = vwma_trend(vwma, cfg.vwma_slope_lookback, cfg.vwma_flat_pct)
    last_close = float(closed_1h.close.iloc[-1])
    last_vwma = float(vwma.iloc[-1])
    if last_close > last_vwma and vwma_allows_buy(trend):
        return "BUY"
    if last_close < last_vwma and vwma_allows_sell(trend):
        return "SELL"
    return "NEUTRAL"


def confirmations_15m(closed_15m: pd.DataFrame, direction: str, cfg: VwmaDivConfig) -> int:
    """Count of {MSS, FVG, channel rejection, S/R rejection, CRT liquidity sweep} agreeing with
    `direction` on 15M. The last two are opt-in (Jay's 2026-12-04 CRT/support-resistance follow-up)."""
    upper, lower = donchian_channel(closed_15m.high, closed_15m.low, cfg.channel_period)
    if direction == "BUY":
        mss = bullish_mss(closed_15m.high, closed_15m.close, cfg.mss_left, cfg.mss_right, cfg.mss_max_lookback)
        fvg = bullish_fvg_present(closed_15m.high, closed_15m.low, cfg.fvg_lookback)
        channel = rejected_from_lower_channel(
            closed_15m.low, closed_15m.close, lower, cfg.channel_tolerance_pct
        )
        sr_rejection = cfg.enable_sr_rejection and bullish_sr_rejection(
            closed_15m.low, closed_15m.close, cfg.mss_left, cfg.mss_right, cfg.mss_max_lookback,
            cfg.channel_tolerance_pct,
        )
        crt_sweep = cfg.enable_crt_sweep and bullish_crt_sweep_reclaim(
            closed_15m.low, closed_15m.close, cfg.mss_left, cfg.mss_right, cfg.mss_max_lookback,
            cfg.crt_sweep_bars,
        )
    else:
        mss = bearish_mss(closed_15m.low, closed_15m.close, cfg.mss_left, cfg.mss_right, cfg.mss_max_lookback)
        fvg = bearish_fvg_present(closed_15m.high, closed_15m.low, cfg.fvg_lookback)
        channel = rejected_from_upper_channel(
            closed_15m.high, closed_15m.close, upper, cfg.channel_tolerance_pct
        )
        sr_rejection = cfg.enable_sr_rejection and bearish_sr_rejection(
            closed_15m.high, closed_15m.close, cfg.mss_left, cfg.mss_right, cfg.mss_max_lookback,
            cfg.channel_tolerance_pct,
        )
        crt_sweep = cfg.enable_crt_sweep and bearish_crt_sweep_reclaim(
            closed_15m.high, closed_15m.close, cfg.mss_left, cfg.mss_right, cfg.mss_max_lookback,
            cfg.crt_sweep_bars,
        )
    return int(mss) + int(fvg) + int(channel) + int(sr_rejection) + int(crt_sweep)


def swing_stop(closed_5m: pd.DataFrame, direction: str, cfg: VwmaDivConfig) -> float:
    """Stop loss beyond the most recent `sl_lookback`-bar swing low/high (PDF section 4)."""
    window = closed_5m.tail(cfg.sl_lookback)
    if direction == "BUY":
        return float(window.low.min()) * (1 - cfg.sl_buffer_pct)
    return float(window.high.max()) * (1 + cfg.sl_buffer_pct)


# ---------------------------------------------------------------- bot
@dataclass
class VwmaDivBot:
    config: VwmaDivConfig
    trader: DemoTrader
    mt5: Any
    notify: Callable[[str], bool]
    _state: dict[str, Any] = field(default_factory=dict)
    _last_tick: int | None = None

    def __post_init__(self) -> None:
        try:
            self._state = json.loads(self.config.state_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self._state = {}
        self._state.setdefault("last_bar", {})  # timeframe -> last closed bar time, as str
        self._state.setdefault("pending", None)  # armed setup waiting for the 1M precision entry
        self._state.setdefault("bias", "NEUTRAL")  # cached 1H bias
        self._state.setdefault("trade_mgmt", {})  # ticket -> TP1/2/3 levels + flags

    def step(self) -> None:
        self.trader.poll_closed()
        self._manage_open_trades()
        broker = self.config.broker_symbol
        self.mt5.symbol_select(broker, True)
        tick = self.mt5.symbol_info_tick(broker)
        if tick is None:
            return
        prev_tick = self._last_tick
        self._last_tick = int(tick.time)
        if prev_tick is not None and int(tick.time) <= prev_tick:
            return

        cfg = self.config
        rates_1h = self._rates(broker, self.mt5.TIMEFRAME_H1, cfg.vwma_period + 60, volume=True)
        rates_15m = self._rates(
            broker,
            self.mt5.TIMEFRAME_M15,
            max(cfg.channel_period, cfg.mss_max_lookback, cfg.fvg_lookback) + 10,
            volume=False,
        )
        rates_5m = self._rates(broker, self.mt5.TIMEFRAME_M5, cfg.vwma_period + 60, volume=True)
        rates_1m = self._rates(broker, self.mt5.TIMEFRAME_M1, 5, volume=False)

        if rates_1h is not None and self._is_fresh("1H", rates_1h):
            self._state["bias"] = h1_bias(rates_1h.iloc[:-1], cfg)

        armed_this_poll = False
        if rates_5m is not None and rates_15m is not None and self._is_fresh("5M", rates_5m):
            armed_this_poll = self._evaluate_5m_setup(rates_5m.iloc[:-1], rates_15m.iloc[:-1])

        if not armed_this_poll and rates_1m is not None and self._is_fresh("1M", rates_1m):
            self._check_1m_trigger(rates_1m.iloc[:-1], tick)

        self._save()

    def _evaluate_5m_setup(self, closed_5m: pd.DataFrame, closed_15m: pd.DataFrame) -> bool:
        cfg = self.config
        direction, details = core_5m_signal(closed_5m, cfg)
        if direction is None:
            return False
        bias = self._state.get("bias", "NEUTRAL")
        if bias not in (direction, "NEUTRAL"):
            return False
        extra = int(details.get(f"engulfing_{direction}", False))
        extra += confirmations_15m(closed_15m, direction, cfg)
        if extra < cfg.min_additional_confirmations:
            return False
        sl = swing_stop(closed_5m, direction, cfg)
        self._state["pending"] = {
            "direction": direction,
            "armed_at": datetime.now(timezone.utc).isoformat(),
            "sl": sl,
        }
        self.notify(
            f"[GOLDMINE] SETUP ARMED {cfg.symbol} {direction}: VWMA200+RSI-divergence confirmed on 5M "
            f"({extra} extra confirmation(s), bias {bias}); waiting for a 1M precision entry."
        )
        return True

    def _check_1m_trigger(self, closed_1m: pd.DataFrame, tick: Any) -> None:
        pending = self._state.get("pending")
        if not pending:
            return
        armed_at = datetime.fromisoformat(pending["armed_at"])
        if datetime.now(timezone.utc) - armed_at > timedelta(minutes=self.config.pending_timeout_minutes):
            self._state["pending"] = None
            self.notify(
                f"[GOLDMINE] SETUP EXPIRED {self.config.symbol} {pending['direction']}: "
                "no 1M confirmation in time."
            )
            return
        if len(closed_1m) == 0:
            return
        last_open = float(closed_1m.open.iloc[-1])
        last_close = float(closed_1m.close.iloc[-1])
        direction = pending["direction"]
        triggered = last_close > last_open if direction == "BUY" else last_close < last_open
        if not triggered:
            return
        self._enter(direction, float(pending["sl"]), tick)
        self._state["pending"] = None

    def _enter(self, direction: str, sl: float, tick: Any) -> None:
        is_buy = direction == "BUY"
        entry_price = float(tick.ask if is_buy else tick.bid)
        dist = abs(entry_price - sl)
        if dist <= 0:
            LOG.warning("skipping %s entry: non-positive stop distance", direction)
            return
        now = datetime.now(timezone.utc)
        scenario = Scenario.VWMA_DIV_BUY if is_buy else Scenario.VWMA_DIV_SELL
        self.notify(
            f"[GOLDMINE] SIGNAL {self.config.symbol} {direction} (VWMA200+RSI-divergence, 1M precision entry)\n"
            f"Entry ~{entry_price:.2f} | SL {sl:.2f} ({dist:.2f} pts)\n"
            "Plan: TP/SL ratchet - 25% off at 1.5R/2.25R/3.375R, stop trails to 1.2R/1.8R/2.7R; "
            "remaining 25% rides with no cap, stop trailing to 80% of each new checkpoint."
        )
        before = {t.ticket for t in self.trader.open_trades()}
        self.trader.on_signal(
            Signal(
                id=Signal.new_id(),
                symbol=self.config.symbol,
                direction=Direction(direction),
                scenario=scenario,
                price=entry_price,
                created_at_utc=now,
                m1_bar_time_utc=now,
                risk_stop_distance=dist,
            )
        )
        for t in self.trader.open_trades():
            if t.ticket not in before:
                # "direction" is seeded here for the reversal-exit check below; ratchet.manage_open_trades
                # fills in "tier"/"risk"/"is_buy"/"entry_price" itself the first time it sees this ticket.
                self._state["trade_mgmt"][str(t.ticket)] = {"direction": direction}

    def _manage_open_trades(self) -> None:
        live_tickets = {t.ticket for t in self.trader.open_trades()}
        mgmt: dict[str, Any] = self._state.get("trade_mgmt", {})
        for key in [k for k in mgmt if int(k) not in live_tickets]:
            del mgmt[key]  # closed elsewhere (stop loss, manual close, etc.)
        if not mgmt:
            self._state["trade_mgmt"] = mgmt
            return
        broker = self.config.broker_symbol
        tick = self.mt5.symbol_info_tick(broker)
        if tick is None:
            return
        cfg = self.config
        bias = self._state.get("bias", "NEUTRAL")
        rates_15m = self._rates(
            broker,
            self.mt5.TIMEFRAME_M15,
            max(cfg.channel_period, cfg.mss_max_lookback, cfg.fvg_lookback) + 10,
            volume=False,
        )
        closed_15m = rates_15m.iloc[:-1] if rates_15m is not None else None

        # TP/SL ratchet first (fleet-wide rule) so the reversal check below sees this poll's tier.
        ratchet.manage_open_trades(self.trader, self.trader.open_trades(), tick, mgmt, self.notify, tag="[GOLDMINE]")

        for t in self.trader.open_trades():
            m = mgmt.get(str(t.ticket))
            if m is None or m.get("tier", 0) > 0:
                continue  # the ratchet has already locked in profit on this trade
            # reversal protection (backtested 2026-12-09): while still at tier 0, the position has
            # no profit locked in yet, so a 1H bias flip or an opposing 15M structure break is
            # treated as an early warning and the WHOLE position is closed now rather than riding
            # it to the original swing stop. Backtest on Goldmine's real signal history (78 setups,
            # Aug-Nov 2026): baseline PF 0.81 (net -$43.50, worst trade -$101) vs with this check
            # PF 2.17 (net +$104.09, worst trade -$17.96).
            is_buy = m["direction"] == "BUY"
            bias_flipped = bias not in (m["direction"], "NEUTRAL")
            structure_against = False
            if not bias_flipped and closed_15m is not None and len(closed_15m) >= cfg.mss_max_lookback:
                structure_against = (
                    bearish_mss(closed_15m.low, closed_15m.close, cfg.mss_left, cfg.mss_right, cfg.mss_max_lookback)
                    if is_buy
                    else bullish_mss(closed_15m.high, closed_15m.close, cfg.mss_left, cfg.mss_right, cfg.mss_max_lookback)
                )
            if (bias_flipped or structure_against) and self.trader.close_position(t.ticket, "REVERSAL"):
                why = "1H bias flipped against it" if bias_flipped else "15M structure broke against it"
                self.notify(
                    f"[GOLDMINE] REVERSAL EXIT {self.config.symbol} ticket {t.ticket}: {why} before the ratchet "
                    "locked in any profit - closed now instead of riding to the original stop."
                )
        self._state["trade_mgmt"] = mgmt

    def _rates(self, broker: str, tf: Any, count: int, volume: bool) -> pd.DataFrame | None:
        rates = self.mt5.copy_rates_from_pos(broker, tf, 0, count)
        if rates is None or len(rates) < 3:
            return None
        cols = ["time", "open", "high", "low", "close"] + (["tick_volume"] if volume else [])
        df = pd.DataFrame(rates)[cols]
        df["time"] = pd.to_datetime(df["time"], unit="s")  # server time
        return df

    def _is_fresh(self, tf_key: str, rates: pd.DataFrame) -> bool:
        last_closed_time = str(rates.iloc[-2].time)  # the last row is still forming
        if self._state["last_bar"].get(tf_key) == last_closed_time:
            return False
        self._state["last_bar"][tf_key] = last_closed_time
        return True

    def _save(self) -> None:
        try:
            self.config.state_file.parent.mkdir(parents=True, exist_ok=True)
            self.config.state_file.write_text(json.dumps(self._state, indent=1), encoding="utf-8")
        except OSError:
            LOG.exception("could not save vwma_div state")


# ---------------------------------------------------------------- remote settings (from the website)
def poll_goldmine_settings(client: Any, state_path: Path, notify: Callable[[str], bool]) -> bool:
    """One poll cycle against /api/bot/goldmine-settings. Returns True if a new version was applied
    (the caller should exit so the supervisor script restarts the process onto it)."""
    state = _load_remote_state(state_path)
    have_version = state.get("version")
    result = client.fetch(have_version)
    if result.kind == "unchanged":
        return False
    if result.kind == "error":
        LOG.warning("Goldmine settings poll failed: %s", result.message)
        return False
    try:
        validated = validate_goldmine_remote_settings(result.settings)
    except ValueError as exc:
        LOG.error("rejected remote Goldmine settings v%s: %s", result.version, exc)
        client.report(have_version or 0, error=str(exc), rejected_version=result.version)
        return False
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(
        json.dumps({"version": result.version, "settings": validated}, indent=1), encoding="utf-8"
    )
    client.report(result.version)
    notify(f"[GOLDMINE] New settings v{result.version} from the website - restarting to apply them.")
    return True


# ---------------------------------------------------------------- process entry point
def main() -> None:
    from trading_signal_bot.mt5_client import _load_mt5_module
    from trading_signal_bot.remote_settings import RemoteConfig, RemoteSettingsClient
    from trading_signal_bot.settings import load_secrets
    from trading_signal_bot.telegram_notifier import TelegramNotifier
    from trading_signal_bot.utils import setup_logging, single_instance_lock

    ap = argparse.ArgumentParser(description="Bot 9 - VWMA200 + RSI Divergence (Gold forward-test)")
    ap.add_argument("--env", type=Path, default=Path(".env"))
    ap.add_argument("--lock-file", type=Path, default=Path("data/vwma_div/bot.lock"))
    ap.add_argument("--poll-seconds", type=float, default=20.0)
    args = ap.parse_args()

    secrets = load_secrets(args.env)
    setup_logging("INFO", Path("logs/vwma_div_bot.log"), 5_000_000, 5, timezone="Asia/Manila")
    cfg, trade_cfg = load_vwma_div_config(os.environ)

    mt5 = _load_mt5_module()
    if mt5 is None:
        raise SystemExit("MetaTrader5 package is unavailable in this environment")

    def connect() -> bool:
        return bool(
            mt5.initialize(path=secrets.mt5_terminal_path)
            if secrets.mt5_terminal_path
            else mt5.initialize()
        )

    if not connect():
        raise SystemExit(f"MT5 initialize failed: {mt5.last_error()}")
    acct = mt5.account_info()
    if acct is None or int(acct.login) != secrets.mt5_login:
        raise SystemExit("MT5 terminal is not logged into the account in .env; refusing to start")

    tg = TelegramNotifier(
        token=secrets.telegram_bot_token,
        chat_id=secrets.telegram_chat_id,
        failed_queue_file=Path("data/vwma_div/failed_messages.json"),
    )
    from trading_signal_bot.web_report import WebTradeReporter, load_web_report_config

    report_cfg = load_web_report_config(os.environ, "XM_VWMADIV_WEB_TOKEN")
    reporter = WebTradeReporter(report_cfg) if report_cfg else None
    # Same token as the trade reporter: one Bot/token on the website covers every /api/bot/* endpoint.
    settings_client = (
        RemoteSettingsClient(
            RemoteConfig(base_url=report_cfg.base_url, token=report_cfg.token),
            settings_path=GOLDMINE_REMOTE_SETTINGS_PATH,
        )
        if report_cfg
        else None
    )
    trader = DemoTrader(
        trade_cfg, mt5, lambda s: cfg.broker_symbol if s == cfg.symbol else s, tg.send_text,
        on_closed=reporter.on_closed if reporter else None,
    )
    bot = VwmaDivBot(cfg, trader, mt5, tg.send_text)

    stop = {"flag": False}
    os_signal.signal(os_signal.SIGINT, lambda *_: stop.update(flag=True))
    with single_instance_lock(args.lock_file):
        LOG.warning(
            "GOLDMINE BOT started trading=%s symbol=%s risk=%s%% min_confirmations=%s "
            "sr_rejection=%s crt_sweep=%s web_report=%s",
            trade_cfg.enabled,
            cfg.symbol,
            trade_cfg.risk_pct,
            cfg.min_additional_confirmations,
            cfg.enable_sr_rejection,
            cfg.enable_crt_sweep,
            reporter is not None,
        )
        tg.send_text(
            f"[GOLDMINE] Goldmine (VWMA200+RSI-Divergence Gold) bot started on {cfg.symbol} "
            f"(demo trading {'ON' if trade_cfg.enabled else 'OFF'}, risk {trade_cfg.risk_pct}% per trade). "
            "Forward-test: 1H bias -> 15M structure/FVG -> 5M VWMA+RSI-divergence setup -> 1M precision entry."
        )
        last_beat = 0.0
        last_report = 0.0
        last_settings_poll = 0.0
        while not stop["flag"]:
            if mt5.terminal_info() is None:
                LOG.error("MT5 connection lost; reconnecting")
                connect()
            bot.step()
            if reporter is not None and time.time() - last_report > 60:
                reporter.report(trader, mt5)
                last_report = time.time()
            if settings_client is not None and time.time() - last_settings_poll > 60:
                if poll_goldmine_settings(settings_client, REMOTE_STATE_FILE, tg.send_text):
                    raise SystemExit(75)  # the supervisor script restarts us onto the new settings
                last_settings_poll = time.time()
            if time.time() - last_beat > 3600:
                LOG.info("heartbeat ok open_trades=%d", len(trader.open_trades()))
                last_beat = time.time()
            time.sleep(args.poll_seconds)


if __name__ == "__main__":
    main()
