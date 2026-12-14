"""Bot 10 - Momentum Persistence: ride an intraday momentum burst the moment it establishes itself.

NOT YET APPROVED FOR LIVE TRADING - built per Adrian's "research, test and create 5 new day-trading
bots, no market limit; do not deploy, wait for me" (2026-12-14). XM_MOM_ENABLED defaults OFF and this
module is not wired into any run_*.ps1 script; nothing here runs until Adrian reviews it and says go.

Rules (exactly what research/day_trader3_lab.py `sig_momentum_persistence` backtested, net of spread):
  entry : on a closed M15 bar, if the last `run_bars` consecutive closed bars are all the SAME
          direction (all up or all down) AND each bar's body (|close-open|) is >= `body_mult` x the
          20-bar average body -> enter WITH the run at the next tick (continuation on strength, no
          pullback wait - the opposite philosophy from every retest/pullback archetype this project
          has tried before). `run_bars`/`body_mult` are tuned PER MARKET (see below), everything else
          is shared.
  stop  : 2 x ATR(14) on M15 (broker-side stop loss)
  target: 2 x the stop distance (broker-side take-profit) -- OR a 16-bar (4h) time exit, whichever
          comes first
  one position per market at a time

Backtest, round 1 (research/day_trader3_lab.py, M15, 2022-2026, 1.2x spread): of 15 widened-universe
markets tested, only NAS100 and BTCUSD cleared this project's normal train+test bar WITH THE SAME
fixed params (n=4, body_mult=1.3) -- NAS100 train PF 1.47/test PF 1.59 (test n=44), BTCUSD train PF
1.27/test PF 1.25 (test n=40). A full nearby-parameter grid (3x5x3x3=135 combos per market) stayed
positive in BOTH halves for 62/118 NAS100 combos (53%) and 28/90 BTCUSD combos (31%) -- robust, not a
single lucky point.
Backtest, round 2 (2026-12-14, Adrian: "keep researching US500, US30, GOLD and EURJPY" with their OWN
per-market tuning instead of NAS100/BTCUSD's shared params): a wider dedicated grid (4 n-values x 7
mult-values x 5 sl x 5 rr = 700 combos/market) found genuine, non-fragile robust regions on two more
markets, confirmed with the SAME stop=2xATR/rr=2.0 exit used everywhere else in this bot:
  US500 (n=5, body_mult=1.3): 80% of nearby combos positive both halves at the n=5/mult=1.4-adjacent
    cluster; at the final shared exit params, train PF 2.09 (n=37, expR 0.46) / test PF 1.65 (n=18,
    expR 0.33) -- the strongest edge found this session.
  GOLD (n=4, body_mult=1.4): 72% of nearby combos positive both halves; train PF 1.24 (n=90, expR
    0.11) / test PF 1.13 (n=29, expR 0.06) -- a real but thinner edge than US500/NAS100/BTCUSD.
  US30 and EURJPY were explicitly tried and REJECTED: EURJPY's apparent passes only showed up by
    searching a wide sl/rr grid -- at the shared stop=2xATR/rr=2.0 exit every EURJPY combo failed test
    (train PF 1.18-2.02, test PF always < 1, 0.53-0.89): a textbook train-overfit, not a real edge.
    US30's best combo at the shared exit barely clears breakeven in test (PF 1.03-1.07, expR
    0.015-0.036, n=18-28) -- too thin a margin to trust; logged as a watchlist, not built.
Backtest, round 3 (2026-12-14, Adrian: "continue researching more markets while I'm away"): the same
dedicated fixed-exit (n, mult) grid (research/day_trader5_lab.py) ran on every remaining market not
yet given this treatment -- 9 more core-liquid (GER40, EURUSD, GBPUSD, USDJPY, GBPJPY, AUDUSD, EURGBP,
SOLUSD, ETHUSD) plus the full 28-symbol exotic widened universe from round 1. 0/37 passed. The
automated filter flagged JP225 at first glance (robust_frac 29%, n=4/mult=1.8 train PF 1.44/test PF
1.30) but manual inspection rejected it: PF at n=4 bounces 0.94 -> 1.44 -> 0.44 -> 0.69 as mult rises
1.6/1.8/2.0/2.2, an isolated spike with no coherent neighboring support -- the same overfit signature
as round 2's rejected EURJPY, not a real cluster. The same 37 markets were also run on M5 (Adrian:
"try M5 and M15 on those same markets") and came back 0/37 clean -- no false positives this time, and
M5 fared uniformly worse than M15 everywhere, consistent with this project's standing M1/M5-spread-
economics verdict. No new markets added either timeframe.
Every OTHER archetype tried this session (breakout_retest, liquidity_sweep_reversal,
volatility_regime_breakout, failed_breakout_fade, double_confirmation_momentum, round_number_bounce,
gap_continuation, and the pure-volatility round in research/day_trader4_lab.py) scored ~0 passes on
these same markets, so momentum persistence is a specific, real effect, not "anything works there."
Low frequency: roughly 1-2 trades/month per market.
Past results do not guarantee future results; this runs on the DEMO account only (DemoTrader enforces
it) once Adrian enables it.

    poetry run python -m trading_signal_bot.momentum_bot        (reads .env; see .env.example XM_MOM_*)
Pause trading instantly: create data/momentum/TRADING_PAUSED
"""

from __future__ import annotations

import argparse
import logging
import os
import signal as os_signal
import sys
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pandas as pd

from trading_signal_bot.models import Direction, Scenario, Signal
from trading_signal_bot.trader import DemoTrader, TradeConfig

_RESEARCH_DIR = Path(__file__).resolve().parents[2] / "research"
sys.path.insert(0, str(_RESEARCH_DIR))
from day_trader3_lab import sig_momentum_persistence  # noqa: E402
from strategy_lab import atr  # noqa: E402

MOM_MAGIC = 570060
LOG = logging.getLogger("MomentumBot")

STATE_DIR = Path("data/momentum")
MIN_WARMUP_BARS = 60
FETCH_BARS = 300


DEFAULT_MARKETS = "NAS100=US100Cash,BTCUSD=BTCUSD,US500=US500Cash,GOLD=GOLD"
# n consecutive bars : body multiplier, tuned and robustness-grid-checked per market (see the module
# docstring). Markets not listed here fall back to run_bars/body_mult below.
DEFAULT_PARAMS = "NAS100=4:1.3,BTCUSD=4:1.3,US500=5:1.3,GOLD=4:1.4"


@dataclass(frozen=True)
class MomentumConfig:
    markets: dict[str, str] = field(default_factory=lambda: {"NAS100": "US100Cash", "BTCUSD": "BTCUSD"})
    market_params: dict[str, tuple[int, float]] = field(default_factory=dict)
    run_bars: int = 4  # fallback for a market not in market_params
    body_mult: float = 1.3  # fallback for a market not in market_params
    stop_atr: float = 2.0
    rr: float = 2.0
    max_hold_bars: int = 16  # 4h on M15
    state_file: Path = STATE_DIR / "momentum_state.json"

    def params_for(self, label: str) -> tuple[int, float]:
        return self.market_params.get(label, (self.run_bars, self.body_mult))


def load_momentum_config(env: Mapping[str, str | None]) -> tuple[MomentumConfig, TradeConfig]:
    def num(name: str, default: float, lo: float, hi: float) -> float:
        raw = env.get(name)
        if raw in (None, ""):
            return default
        value = float(str(raw))
        if not (lo <= value <= hi):
            raise ValueError(f"{name} must be between {lo} and {hi}")
        return value

    markets: dict[str, str] = {}
    for part in (env.get("XM_MOM_MARKETS") or DEFAULT_MARKETS).split(","):
        label, _, broker = part.strip().partition("=")
        if label.strip():
            markets[label.strip()] = (broker or label).strip()
    market_params: dict[str, tuple[int, float]] = {}
    for part in (env.get("XM_MOM_PARAMS") or DEFAULT_PARAMS).split(","):
        label, _, nm = part.strip().partition("=")
        if not label.strip():
            continue
        n_raw, _, m_raw = nm.partition(":")
        try:
            n_val, m_val = int(n_raw), float(m_raw)
        except ValueError as exc:
            raise ValueError("XM_MOM_PARAMS must look like NAS100=4:1.3,BTCUSD=4:1.3") from exc
        if not (2 <= n_val <= 10 and 1.0 <= m_val <= 3.0):
            raise ValueError("XM_MOM_PARAMS n must be 2-10 and the multiplier 1.0-3.0")
        market_params[label.strip()] = (n_val, m_val)
    cfg = MomentumConfig(
        markets=markets,
        market_params=market_params,
        run_bars=int(num("XM_MOM_RUN_BARS", 4, 2, 10)),
        body_mult=num("XM_MOM_BODY_MULT", 1.3, 1.0, 3.0),
        stop_atr=num("XM_MOM_STOP_ATR", 2.0, 0.5, 5.0),
        rr=num("XM_MOM_RR", 2.0, 0.5, 5.0),
        max_hold_bars=int(num("XM_MOM_MAX_HOLD_BARS", 16, 4, 96)),
    )
    trade = TradeConfig(
        enabled=str(env.get("XM_MOM_ENABLED") or "").strip().lower() in {"1", "true", "yes", "on"},
        symbols=tuple(markets),
        risk_pct=num("XM_MOM_RISK_PCT", 0.3, 0.02, 1.0),
        rr=cfg.rr,
        daily_loss_pct=num("XM_MOM_DAILY_LOSS_PCT", 2.0, 0.5, 10.0),
        kill_file=Path(env.get("XM_MOM_KILL_FILE") or str(STATE_DIR / "TRADING_PAUSED")),
        state_file=Path(env.get("XM_MOM_TRADES_FILE") or str(STATE_DIR / "trades.json")),
        magic=int(num("XM_MOM_MAGIC", MOM_MAGIC, 1, 2_000_000_000)),
        scenarios=frozenset({Scenario.MOMENTUM_PERSISTENCE}),
        label="[MOM]",
        risk_cap_pct=num("XM_MOM_RISK_CAP_PCT", 3.0, 0.0, 100.0),
        risk_state_files=(Path(env.get("XM_MOM_TRADES_FILE") or str(STATE_DIR / "trades.json")),),
    )
    return cfg, trade


@dataclass
class MomentumBot:
    config: MomentumConfig
    trader: DemoTrader
    mt5: Any
    _last_bar: dict[str, pd.Timestamp] = field(default_factory=dict)

    def step(self) -> None:
        self.trader.poll_closed()
        self._time_exit()
        for label, broker in self.config.markets.items():
            try:
                self._step_market(label, broker)
            except Exception:
                LOG.exception("momentum step failed for %s", label)

    def _time_exit(self) -> None:
        now = datetime.now(timezone.utc)
        max_age = timedelta(minutes=15 * self.config.max_hold_bars)
        for t in self.trader.open_trades():
            opened = datetime.fromisoformat(t.opened_utc)
            if now - opened >= max_age:
                self.trader.close_position(t.ticket, f"time exit: {self.config.max_hold_bars} bars")

    def _closed_bars(self, broker: str) -> pd.DataFrame | None:
        self.mt5.symbol_select(broker, True)
        rates = self.mt5.copy_rates_from_pos(broker, self.mt5.TIMEFRAME_M15, 0, FETCH_BARS)
        if rates is None or len(rates) < 2:
            return None
        df = pd.DataFrame(rates)[["time", "open", "high", "low", "close"]]
        df["time"] = pd.to_datetime(df["time"], unit="s")
        return df.iloc[:-1].reset_index(drop=True)  # drop the still-forming bar

    def _step_market(self, label: str, broker: str) -> None:
        df = self._closed_bars(broker)
        if df is None or len(df) < MIN_WARMUP_BARS:
            return
        last_time = df.time.iloc[-1]
        if self._last_bar.get(label) == last_time:
            return  # already evaluated this closed bar
        self._last_bar[label] = last_time

        if any(t.symbol == label for t in self.trader.open_trades()):
            return  # one position per market at a time

        n_bars, body_mult = self.config.params_for(label)
        sig = sig_momentum_persistence(df, {"n": n_bars, "mult": body_mult})
        direction = int(sig[-1])
        if direction == 0:
            return
        self._enter(label, broker, df, direction)

    def _enter(self, label: str, broker: str, df: pd.DataFrame, direction: int) -> None:
        atr_val = float(atr(df, 14).iloc[-1])
        if not (atr_val > 0):
            LOG.warning("%s: ATR unavailable, skipping signal", label)
            return
        dist = self.config.stop_atr * atr_val
        tick = self.mt5.symbol_info_tick(broker)
        if tick is None:
            return
        now = datetime.now(timezone.utc)
        price = float(tick.ask if direction == 1 else tick.bid)
        side = "BUY" if direction == 1 else "SELL"
        LOG.info(
            "%s signal %s price=%.2f atr=%.4f dist=%.4f (run=%d bars, body>=%.1fx avg)",
            label, side, price, atr_val, dist, self.config.run_bars, self.config.body_mult,
        )
        self.trader.on_signal(
            Signal(
                id=Signal.new_id(),
                symbol=label,
                direction=Direction.BUY if direction == 1 else Direction.SELL,
                scenario=Scenario.MOMENTUM_PERSISTENCE,
                price=price,
                created_at_utc=now,
                m1_bar_time_utc=now,
                risk_stop_distance=dist,
            )
        )


def main() -> None:
    from trading_signal_bot.mt5_client import _load_mt5_module
    from trading_signal_bot.settings import load_secrets
    from trading_signal_bot.telegram_notifier import TelegramNotifier
    from trading_signal_bot.utils import setup_logging, single_instance_lock

    ap = argparse.ArgumentParser(description="Bot 10 - Momentum Persistence (demo only, NOT YET APPROVED)")
    ap.add_argument("--env", type=Path, default=Path(".env"))
    ap.add_argument("--lock-file", type=Path, default=STATE_DIR / "bot.lock")
    ap.add_argument("--poll-seconds", type=float, default=20.0)
    args = ap.parse_args()

    secrets = load_secrets(args.env)
    setup_logging("INFO", Path("logs/momentum_bot.log"), 5_000_000, 5, timezone="Asia/Manila")
    mom_cfg, trade_cfg = load_momentum_config(os.environ)

    mt5 = _load_mt5_module()
    if mt5 is None:
        raise SystemExit("MetaTrader5 package is unavailable in this environment")
    ok = mt5.initialize(path=secrets.mt5_terminal_path) if secrets.mt5_terminal_path else mt5.initialize()
    if not ok:
        raise SystemExit(f"MT5 initialize failed: {mt5.last_error()}")
    acct = mt5.account_info()
    if acct is None or int(acct.login) != secrets.mt5_login:
        raise SystemExit("MT5 terminal is not logged into the account in .env; refusing to start")

    STATE_DIR.mkdir(parents=True, exist_ok=True)
    tg = TelegramNotifier(
        token=secrets.telegram_bot_token,
        chat_id=secrets.telegram_chat_id,
        failed_queue_file=STATE_DIR / "failed_messages.json",
    )
    trader = DemoTrader(trade_cfg, mt5, lambda s: mom_cfg.markets.get(s, s), tg.send_text)
    bot = MomentumBot(mom_cfg, trader, mt5)

    stop = {"flag": False}
    os_signal.signal(os_signal.SIGINT, lambda *_: stop.update(flag=True))
    with single_instance_lock(args.lock_file):
        LOG.warning(
            "MOMENTUM BOT started trading=%s markets=%s risk=%s%% run_bars=%s body_mult=%s "
            "stop=%sxATR rr=%s max_hold=%s bars",
            trade_cfg.enabled, mom_cfg.markets, trade_cfg.risk_pct, mom_cfg.run_bars, mom_cfg.body_mult,
            mom_cfg.stop_atr, mom_cfg.rr, mom_cfg.max_hold_bars,
        )
        tg.send_text(
            f"[MOM] Momentum Persistence bot started on {', '.join(mom_cfg.markets)} "
            f"(demo trading {'ON' if trade_cfg.enabled else 'OFF'}, risk {trade_cfg.risk_pct}% per trade). "
            "NOT YET APPROVED for live signal - Adrian must review before enabling. "
            "Expect about 1 trade per 10 days per market when live."
        )
        last_beat = 0.0
        while not stop["flag"]:
            if mt5.terminal_info() is None:
                LOG.error("MT5 connection lost; reconnecting")
                mt5.initialize(path=secrets.mt5_terminal_path) if secrets.mt5_terminal_path else mt5.initialize()
            bot.step()
            if time.time() - last_beat > 3600:
                LOG.info("heartbeat ok open_trades=%d", len(trader.open_trades()))
                last_beat = time.time()
            time.sleep(args.poll_seconds)


if __name__ == "__main__":
    main()
