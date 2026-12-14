from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from tests.unit.test_dip_bot import FakeMT5
from trading_signal_bot.momentum_bot import (
    MOM_MAGIC,
    MomentumBot,
    MomentumConfig,
    load_momentum_config,
)
from trading_signal_bot.risk_guard import DEFAULT_STATE_FILES
from trading_signal_bot.trader import DemoTrader

ROOT = Path(__file__).resolve().parents[2]
M15 = 15 * 60


class FakeM15MT5(FakeMT5):
    TIMEFRAME_M15 = 15

    def set_bars(self, closes: list[float], start: int = 1_700_000_000) -> None:
        """M15-spaced closed bars + one forming bar (the last value); no weekend skip needed here."""
        n = len(closes)
        times = [start + i * M15 for i in range(n)]
        c = np.array(closes, dtype=float)
        self.rates = np.zeros(
            n, dtype=[("time", "i8"), ("open", "f8"), ("high", "f8"), ("low", "f8"), ("close", "f8")]
        )
        self.rates["time"] = times
        self.rates["open"][1:] = c[:-1]
        self.rates["open"][0] = c[0]
        self.rates["close"] = c
        self.rates["high"] = np.maximum(self.rates["open"], c) + 1
        self.rates["low"] = np.minimum(self.rates["open"], c) - 1
        self.tick_time = int(times[-1]) + 60


def big_body_run(direction: int, n: int, base: float = 20000.0) -> list[float]:
    """n consecutive same-direction bars with an above-average body, after 60 quiet warm-up bars."""
    quiet = [base + (i % 2) * 0.5 for i in range(60)]  # tiny alternating bodies -> low rolling average
    step = 30.0 * direction
    run = [quiet[-1] + step * (i + 1) for i in range(n)]
    return [*quiet, *run, run[-1]]  # trailing value = forming bar


def make_bot(tmp_path: Path, mt5: FakeM15MT5, **mom_kw) -> tuple[MomentumBot, DemoTrader, list[str]]:
    msgs: list[str] = []
    cfg, trade_cfg = load_momentum_config(
        {
            "XM_MOM_ENABLED": "1",
            "XM_MOM_MARKETS": "NAS100=US100Cash",
            "XM_MOM_KILL_FILE": str(tmp_path / "PAUSE"),
            "XM_MOM_TRADES_FILE": str(tmp_path / "trades.json"),
        }
    )
    cfg = MomentumConfig(**{**cfg.__dict__, "state_file": tmp_path / "momentum_state.json", **mom_kw})
    trader = DemoTrader(trade_cfg, mt5, lambda s: cfg.markets.get(s, s), lambda m: msgs.append(m) or True)
    return MomentumBot(cfg, trader, mt5), trader, msgs


def test_live_signal_matches_backtested_signal():
    sys.path.insert(0, str(ROOT / "research"))
    import day_trader3_lab as lab

    rng = np.random.default_rng(3)
    close = 20000 + np.cumsum(rng.normal(0, 15, 1500))
    open_ = np.r_[close[0], close[:-1]]
    df = pd.DataFrame({"open": open_, "close": close, "high": np.maximum(open_, close) + 1,
                        "low": np.minimum(open_, close) - 1})
    live = MomentumBot.__module__  # noqa: F841  (import sanity only; see sig parity below)
    from trading_signal_bot.momentum_bot import sig_momentum_persistence as live_sig

    for params in ({"n": 4, "mult": 1.3}, {"n": 5, "mult": 1.3}, {"n": 4, "mult": 1.4}):
        assert (live_sig(df, params) == lab.sig_momentum_persistence(df, params)).all()


def test_up_run_buys_with_atr_stop_and_rr_target(tmp_path):
    mt5 = FakeM15MT5(big_body_run(1, 4))
    bot, _, msgs = make_bot(tmp_path, mt5)
    bot.step()
    assert len(mt5.sent) == 1
    req = mt5.sent[0]
    assert req["symbol"] == "US100Cash" and req["type"] == mt5.ORDER_TYPE_BUY and req["magic"] == MOM_MAGIC
    assert req["sl"] < req["price"] < req["tp"]
    assert any("[MOM]" not in m or "NAS100 BUY" in m for m in msgs)


def test_down_run_sells(tmp_path):
    mt5 = FakeM15MT5(big_body_run(-1, 4))
    bot, _, _ = make_bot(tmp_path, mt5)
    bot.step()
    assert len(mt5.sent) == 1 and mt5.sent[0]["type"] == mt5.ORDER_TYPE_SELL
    assert mt5.sent[0]["sl"] > mt5.sent[0]["price"] > mt5.sent[0]["tp"]


def test_no_signal_without_a_qualifying_run(tmp_path):
    quiet = [20000 + (i % 2) * 0.5 for i in range(80)]
    mt5 = FakeM15MT5([*quiet, quiet[-1]])
    bot, _, _ = make_bot(tmp_path, mt5)
    bot.step()
    assert mt5.sent == []


def test_short_run_below_threshold_does_not_trade(tmp_path):
    mt5 = FakeM15MT5(big_body_run(1, 3))  # only 3 bars; config default run_bars=4
    bot, _, _ = make_bot(tmp_path, mt5)
    bot.step()
    assert mt5.sent == []


def test_per_market_params_drive_the_live_signal(tmp_path):
    """US500 needs a 5-bar run (its own tuned n) -- 4 bars must NOT be enough, 5 must be."""
    mt5 = FakeM15MT5(big_body_run(1, 4))
    cfg, trade_cfg = load_momentum_config(
        {
            "XM_MOM_ENABLED": "1",
            "XM_MOM_MARKETS": "US500=US500Cash",
            "XM_MOM_TRADES_FILE": str(tmp_path / "trades.json"),
        }
    )
    cfg = MomentumConfig(**{**cfg.__dict__, "state_file": tmp_path / "momentum_state.json"})
    msgs: list[str] = []
    trader = DemoTrader(trade_cfg, mt5, lambda s: cfg.markets.get(s, s), lambda m: msgs.append(m) or True)
    bot = MomentumBot(cfg, trader, mt5)
    bot.step()
    assert mt5.sent == []  # 4-bar run does not qualify for US500's n=5

    mt5 = FakeM15MT5(big_body_run(1, 5))
    trader = DemoTrader(trade_cfg, mt5, lambda s: cfg.markets.get(s, s), lambda m: msgs.append(m) or True)
    bot = MomentumBot(cfg, trader, mt5)
    bot.step()
    assert len(mt5.sent) == 1


def test_one_position_per_market_skips_new_signal(tmp_path):
    mt5 = FakeM15MT5(big_body_run(1, 4))
    bot, trader, _ = make_bot(tmp_path, mt5)
    bot.step()
    assert len(trader.open_trades()) == 1
    sent_before = len(mt5.sent)
    mt5.rates["time"][-1] += M15  # pretend a new bar closed
    bot.step()
    assert len(mt5.sent) == sent_before  # no second entry while one is open


def test_time_exit_after_max_hold_bars(tmp_path):
    mt5 = FakeM15MT5(big_body_run(1, 4))
    bot, trader, msgs = make_bot(tmp_path, mt5, max_hold_bars=16)
    bot.step()
    assert len(trader.open_trades()) == 1
    pos = trader.open_trades()[0]
    # simulate the position having been open for longer than max_hold_bars (16 x 15min = 4h)
    from dataclasses import replace
    from datetime import datetime, timedelta, timezone

    trader._tracked[pos.ticket] = replace(
        trader._tracked[pos.ticket],
        opened_utc=(datetime.now(timezone.utc) - timedelta(hours=5)).isoformat(),
    )
    bot.step()  # _time_exit fires close_position -> order_send
    bot.step()  # poll_closed on the next pass reports the closed trade with its reason
    assert any("time exit" in m for m in msgs)


def test_config_defaults_and_validation():
    cfg, trade = load_momentum_config({})
    assert trade.enabled is False and trade.magic == MOM_MAGIC and trade.rr == 2.0
    assert trade.risk_pct == 0.3 and trade.risk_cap_pct == 3.0
    assert cfg.markets == {
        "NAS100": "US100Cash",
        "BTCUSD": "BTCUSD",
        "US500": "US500Cash",
        "GOLD": "GOLD",
    }
    assert (cfg.stop_atr, cfg.rr, cfg.max_hold_bars) == (2.0, 2.0, 16)
    assert cfg.params_for("NAS100") == (4, 1.3)
    assert cfg.params_for("BTCUSD") == (4, 1.3)
    assert cfg.params_for("US500") == (5, 1.3)
    assert cfg.params_for("GOLD") == (4, 1.4)
    assert cfg.params_for("UNLISTED") == (cfg.run_bars, cfg.body_mult)  # falls back to the globals
    with pytest.raises(ValueError):
        load_momentum_config({"XM_MOM_RISK_PCT": "5"})
    with pytest.raises(ValueError):
        load_momentum_config({"XM_MOM_PARAMS": "NAS100=bad"})


def test_per_market_params_override_env():
    cfg, _ = load_momentum_config({"XM_MOM_PARAMS": "NAS100=5:1.5"})
    assert cfg.params_for("NAS100") == (5, 1.5)
    assert cfg.params_for("BTCUSD") == (cfg.run_bars, cfg.body_mult)  # unlisted -> fallback


def test_refuses_real_account(tmp_path):
    mt5 = FakeM15MT5(big_body_run(1, 4), )
    mt5.mode = 2
    bot, _, msgs = make_bot(tmp_path, mt5)
    bot.step()
    assert mt5.sent == [] and any("not a DEMO" in m for m in msgs)


def test_momentum_has_its_own_risk_cap_not_set1_shared_one():
    """Set 2-style isolation: this bot's trades file must never be in Set 1's shared 5% breaker,
    and it must configure its own separate risk_state_files (same pattern as p2_forwardtest_bot)."""
    _, trade = load_momentum_config({"XM_MOM_TRADES_FILE": "data/momentum/trades.json"})
    assert Path("data/momentum/trades.json") not in DEFAULT_STATE_FILES
    assert trade.risk_state_files == (Path("data/momentum/trades.json"),)
