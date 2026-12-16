"""Safety-net bot: fleet-wide guarantee that every open position carries a stop-loss and is
under the fleet-wide TP/SL ratchet (trading_signal_bot.ratchet), even if it wasn't opened by
one of the 8 persistent bots.

Why this exists (Adrian, 2026-12-16): the 8 bots below already compute a real stop at entry
(swing/ATR/channel-based) and call ratchet.manage_open_trades on every poll - Goldmine, Trend,
VBO etc. all follow this rule already. The gap was Set 3 "3rd AI" (magic 570050-570057), a
one-time semi-automated stock-CFD buy basket with no bot process watching it - two legs
(Nvidia, ASML) sat with sl=0.0 for days with nothing managing them. This bot closes that gap
generally, for any current or future position: any OPEN POSITION whose magic is not one of
the 8 governed bots is treated as "ungoverned" -

  - if it has no stop yet (sl == 0), a flat stop is set immediately, XM_SAFETYNET_STOP_PCT
    below (BUY) / above (SELL) its entry price (default 8%)
  - every poll after that, it is handed to the exact same ratchet.manage_open_trades fleet
    rule every other bot's trades get (25% partial closes at 1.5R/2.25R/3.375R, stop ratchets
    up behind each one) - the same treatment, just adopted instead of opened by this bot.

This bot never opens trades and has no symbols/signals of its own - it only adopts pre-existing
positions it finds ungoverned, including ones opened manually in the terminal (magic 0).
Pause stop-adoption and ratchet management instantly (existing stops are left as they are)
by creating data/safety_net/TRADING_PAUSED.
    poetry run python -m trading_signal_bot.safety_net_bot     (reads .env; see .env.example XM_SAFETYNET_*)
"""
from __future__ import annotations

import argparse
import json
import logging
import math
import os
import signal as os_signal
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from trading_signal_bot import ratchet
from trading_signal_bot.cbo_bot import CBO_MAGIC
from trading_signal_bot.dip_bot import DIP_MAGIC
from trading_signal_bot.fbd_bot import FBD_MAGIC
from trading_signal_bot.gap_bot import GAP_MAGIC
from trading_signal_bot.momentum_bot import MOM_MAGIC
from trading_signal_bot.trend_bot import TREND_MAGIC
from trading_signal_bot.vbo_bot import VBO_MAGIC
from trading_signal_bot.vwma_div_bot import VWMA_DIV_MAGIC

LOG = logging.getLogger("SafetyNetBot")

# The 8 persistent bots already set their own stop at entry and ratchet their own trades -
# this bot must never touch their positions. Sourced from each bot's own constant so this
# stays correct if a magic ever changes.
GOVERNED_MAGICS = frozenset(
    {DIP_MAGIC, TREND_MAGIC, VBO_MAGIC, CBO_MAGIC, FBD_MAGIC, GAP_MAGIC, VWMA_DIV_MAGIC, MOM_MAGIC}
)


@dataclass(frozen=True)
class SafetyNetConfig:
    enabled: bool = True
    stop_pct: float = 0.08  # initial stop distance as a fraction of entry price
    kill_file: Path = Path("data/safety_net/TRADING_PAUSED")
    state_file: Path = Path("data/safety_net/state.json")


def load_safety_net_config(env: Mapping[str, str | None]) -> SafetyNetConfig:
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

    return SafetyNetConfig(
        enabled=str(env.get("XM_SAFETYNET_ENABLED") if env.get("XM_SAFETYNET_ENABLED") is not None else "1")
        .strip()
        .lower()
        in {"1", "true", "yes", "on"},
        stop_pct=num("XM_SAFETYNET_STOP_PCT", 8.0, 0.5, 50.0) / 100.0,
        kill_file=Path(env.get("XM_SAFETYNET_KILL_FILE") or "data/safety_net/TRADING_PAUSED"),
        state_file=Path(env.get("XM_SAFETYNET_STATE_FILE") or "data/safety_net/state.json"),
    )


def initial_stop_price(entry: float, is_buy: bool, stop_pct: float) -> float:
    return entry * (1 - stop_pct) if is_buy else entry * (1 + stop_pct)


@dataclass
class _AdoptedPos:
    """Just enough of a position's shape for ratchet.manage_open_trades (mirrors trader._Tracked's
    field names) - built straight from the live MT5 position, since this bot has no tracked-trade
    state of its own to read them from."""

    ticket: int
    symbol: str
    direction: str
    volume: float
    entry: float
    sl: float


class _GenericTrader:
    """Minimal stand-in for DemoTrader's partial_close/modify_stop_loss - but operating on ANY
    ticket straight from the live broker connection, not a bot's own tracked state (DemoTrader's
    versions only work on tickets that bot itself opened - see trader.py). Same request shapes
    as DemoTrader._partial_close/_modify_stop_loss; each position's own magic is reused so the
    broker-side order is attributed to whichever bot (or manual trade) actually owns it."""

    def __init__(self, mt5: Any) -> None:
        self.mt5 = mt5

    def _filling(self, info: Any) -> int:
        mode = int(getattr(info, "filling_mode", 0))
        if mode & 1:
            return self.mt5.ORDER_FILLING_FOK
        if mode & 2:
            return self.mt5.ORDER_FILLING_IOC
        return self.mt5.ORDER_FILLING_RETURN

    def _position(self, ticket: int) -> Any | None:
        pos = [p for p in (self.mt5.positions_get() or []) if int(p.ticket) == ticket]
        return pos[0] if pos else None

    def partial_close(self, ticket: int, volume: float, reason: str) -> bool:
        p = self._position(ticket)
        if p is None:
            return False
        broker = str(p.symbol)
        tick = self.mt5.symbol_info_tick(broker)
        info = self.mt5.symbol_info(broker)
        if tick is None or info is None:
            return False
        step = float(info.volume_step)
        vmin = float(info.volume_min)
        live_volume = float(p.volume)
        close_volume = round(math.floor(min(volume, live_volume) / step + 1e-9) * step, 8)
        if close_volume < vmin or close_volume >= live_volume:
            return False
        is_buy = int(p.type) == self.mt5.POSITION_TYPE_BUY
        request = {
            "action": self.mt5.TRADE_ACTION_DEAL,
            "symbol": broker,
            "volume": close_volume,
            "type": self.mt5.ORDER_TYPE_SELL if is_buy else self.mt5.ORDER_TYPE_BUY,
            "position": ticket,
            "price": float(tick.bid if is_buy else tick.ask),
            "deviation": 30,
            "magic": int(p.magic),
            "comment": f"SAFETYNET{reason}"[:31],
            "type_time": self.mt5.ORDER_TIME_GTC,
            "type_filling": self._filling(info),
        }
        result = self.mt5.order_send(request)
        return result is not None and getattr(result, "retcode", None) == getattr(
            self.mt5, "TRADE_RETCODE_DONE", 10009
        )

    def modify_stop_loss(self, ticket: int, new_sl: float) -> bool:
        p = self._position(ticket)
        if p is None:
            return False
        broker = str(p.symbol)
        info = self.mt5.symbol_info(broker)
        if info is None:
            return False
        request = {
            "action": self.mt5.TRADE_ACTION_SLTP,
            "symbol": broker,
            "position": ticket,
            "sl": round(new_sl, int(info.digits)),
            "tp": float(p.tp),
            "magic": int(p.magic),
        }
        result = self.mt5.order_send(request)
        return result is not None and getattr(result, "retcode", None) == getattr(
            self.mt5, "TRADE_RETCODE_DONE", 10009
        )


@dataclass
class SafetyNetBot:
    config: SafetyNetConfig
    mt5: Any
    notify: Callable[[str], bool]
    _state: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        try:
            self._state = json.loads(self.config.state_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self._state = {}
        self._state.setdefault("ratchet", {})  # broker symbol -> {ticket -> ratchet state}

    def step(self) -> None:
        if self.config.kill_file.exists():
            return
        positions = self.mt5.positions_get() or []
        ungoverned = [p for p in positions if int(p.magic) not in GOVERNED_MAGICS]
        if not ungoverned:
            return

        by_symbol: dict[str, list[Any]] = {}
        for p in ungoverned:
            by_symbol.setdefault(str(p.symbol), []).append(p)

        trader = _GenericTrader(self.mt5)
        for broker_symbol, syms_positions in by_symbol.items():
            for p in syms_positions:
                if float(p.sl) == 0.0:
                    self._set_initial_stop(p)
            tick = self.mt5.symbol_info_tick(broker_symbol)
            if tick is None:
                continue
            # re-read so the ratchet seeds its risk distance off any stop just set above, not 0
            fresh = [
                q for q in (self.mt5.positions_get(symbol=broker_symbol) or [])
                if int(q.magic) not in GOVERNED_MAGICS
            ]
            adopted = [self._to_adopted(q) for q in fresh]
            # Namespaced per symbol, same reason as every other multi-market bot (vbo_bot.py etc):
            # manage_open_trades prunes any ticket not in the open_trades it was given, so a dict
            # shared across every symbol would delete every OTHER symbol's ticket.
            ratchet.manage_open_trades(
                trader, adopted, tick,
                self._state["ratchet"].setdefault(broker_symbol, {}),
                self.notify, tag="[SAFETY-NET]",
            )
        self._save()

    def _market_closed(self, request: dict[str, Any]) -> bool:
        check = self.mt5.order_check(request)
        code = getattr(check, "retcode", None) if check is not None else None
        return code == getattr(self.mt5, "TRADE_RETCODE_MARKET_CLOSED", 10018)

    def _to_adopted(self, p: Any) -> _AdoptedPos:
        is_buy = int(p.type) == self.mt5.POSITION_TYPE_BUY
        return _AdoptedPos(
            ticket=int(p.ticket), symbol=str(p.symbol), direction="BUY" if is_buy else "SELL",
            volume=float(p.volume), entry=float(p.price_open), sl=float(p.sl),
        )

    def _set_initial_stop(self, p: Any) -> None:
        is_buy = int(p.type) == self.mt5.POSITION_TYPE_BUY
        entry = float(p.price_open)
        broker = str(p.symbol)
        info = self.mt5.symbol_info(broker)
        tick = self.mt5.symbol_info_tick(broker)
        if info is None or tick is None:
            return
        current = float(tick.bid if is_buy else tick.ask)
        candidate = initial_stop_price(entry, is_buy, self.config.stop_pct)
        # A position that sat unmanaged long enough to move further against entry than the flat
        # % already allows (this is exactly what happened to Nvidia/ASML) makes an entry-relative
        # stop land on the wrong side of the current price - the broker rejects that outright
        # (INVALID_STOPS). Fall back to the same % of room measured from CURRENT price instead.
        invalid = candidate >= current if is_buy else candidate <= current
        if invalid:
            candidate = initial_stop_price(current, is_buy, self.config.stop_pct)
        new_sl = round(candidate, int(info.digits))
        request = {
            "action": self.mt5.TRADE_ACTION_SLTP,
            "symbol": broker,
            "position": int(p.ticket),
            "sl": new_sl,
            "tp": float(p.tp),
            "magic": int(p.magic),
        }
        if self._market_closed(request):
            LOG.info("initial stop deferred for %s %s: market closed (order_check)", p.ticket, p.symbol)
            return
        result = self.mt5.order_send(request)
        code = getattr(result, "retcode", None) if result is not None else None
        if code == getattr(self.mt5, "TRADE_RETCODE_DONE", 10009):
            LOG.warning(
                "adopted ungoverned position %s %s (magic %s, no stop found): set initial stop %.5f "
                "(%.0f%% from entry %.5f)", p.ticket, p.symbol, p.magic, new_sl,
                100 * self.config.stop_pct, entry,
            )
            self.notify(
                f"[SAFETY-NET] ADOPTED {p.symbol} ticket {p.ticket} (magic {p.magic}, no stop found): "
                f"set initial stop {new_sl} ({100 * self.config.stop_pct:.0f}% from entry {entry}). "
                "Fleet ratchet now manages this position."
            )
        elif code == getattr(self.mt5, "TRADE_RETCODE_MARKET_CLOSED", 10018):
            # order_check (above) doesn't always catch this for an SLTP-only request even though
            # the actual order_send does - defer quietly rather than log it as a failure; it
            # retries every poll and will go through once the market reopens.
            LOG.info("initial stop deferred for %s %s: market closed (order_send)", p.ticket, p.symbol)
        else:
            LOG.error("failed to set initial stop for %s %s: %s", p.ticket, p.symbol,
                       code if result is not None else self.mt5.last_error())

    def _save(self) -> None:
        try:
            self.config.state_file.parent.mkdir(parents=True, exist_ok=True)
            self.config.state_file.write_text(json.dumps(self._state, indent=1), encoding="utf-8")
        except OSError:
            LOG.exception("could not save safety net state")


def main() -> None:
    from trading_signal_bot.mt5_client import _load_mt5_module
    from trading_signal_bot.settings import load_secrets
    from trading_signal_bot.telegram_notifier import TelegramNotifier
    from trading_signal_bot.utils import setup_logging, single_instance_lock

    ap = argparse.ArgumentParser(description="Safety net: fleet-wide stop-loss + ratchet for ungoverned positions")
    ap.add_argument("--env", type=Path, default=Path(".env"))
    ap.add_argument("--lock-file", type=Path, default=Path("data/safety_net/bot.lock"))
    ap.add_argument("--poll-seconds", type=float, default=20.0)
    args = ap.parse_args()

    secrets = load_secrets(args.env)
    setup_logging("INFO", Path("logs/safety_net_bot.log"), 5_000_000, 5, timezone="Asia/Manila")
    cfg = load_safety_net_config(os.environ)

    mt5 = _load_mt5_module()
    if mt5 is None:
        raise SystemExit("MetaTrader5 package is unavailable in this environment")

    def connect() -> bool:
        return bool(mt5.initialize(path=secrets.mt5_terminal_path) if secrets.mt5_terminal_path else mt5.initialize())

    if not connect():
        raise SystemExit(f"MT5 initialize failed: {mt5.last_error()}")
    acct = mt5.account_info()
    if acct is None or int(acct.login) != secrets.mt5_login:
        raise SystemExit("MT5 terminal is not logged into the account in .env; refusing to start")

    tg = TelegramNotifier(
        token=secrets.telegram_bot_token,
        chat_id=secrets.telegram_chat_id,
        failed_queue_file=Path("data/safety_net/failed_messages.json"),
    )
    bot = SafetyNetBot(cfg, mt5, tg.send_text)

    stop = {"flag": False}
    os_signal.signal(os_signal.SIGINT, lambda *_: stop.update(flag=True))
    with single_instance_lock(args.lock_file):
        LOG.warning(
            "SAFETY NET BOT started enabled=%s stop_pct=%.0f%% governed_magics=%s",
            cfg.enabled, 100 * cfg.stop_pct, sorted(GOVERNED_MAGICS),
        )
        tg.send_text(
            f"[SAFETY-NET] Safety-net bot started (stop_pct {100 * cfg.stop_pct:.0f}%). Watches every open "
            "position NOT belonging to one of the 8 persistent bots; any with no stop gets one set "
            "immediately, then the fleet ratchet manages it like every other trade."
        )
        last_beat = 0.0
        while not stop["flag"]:
            if mt5.terminal_info() is None:
                LOG.error("MT5 connection lost; reconnecting")
                connect()
            if cfg.enabled:
                try:
                    bot.step()
                except Exception:
                    LOG.exception("safety net step failed")
            if time.time() - last_beat > 3600:
                LOG.info("heartbeat ok")
                last_beat = time.time()
            time.sleep(args.poll_seconds)


if __name__ == "__main__":
    main()
