from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as NS  # noqa: N814

import numpy as np
import pandas as pd
import pytest
from test_trader import FakeMT5  # bare import: pytest adds each test file's dir to sys.path

from trading_signal_bot.models import Scenario
from trading_signal_bot.remote_settings import FetchResult
from trading_signal_bot.trader import DemoTrader, TradeConfig
from trading_signal_bot.vwma_div_bot import (
    VwmaDivBot,
    VwmaDivConfig,
    _apply_remote_overrides,
    _load_remote_overrides,
    confirmations_15m,
    core_5m_signal,
    h1_bias,
    load_vwma_div_config,
    poll_goldmine_settings,
    swing_stop,
    validate_goldmine_remote_settings,
)

# ---------------------------------------------------------------- synthetic OHLC fixtures


def _ohlc_frame(close: list[float]) -> pd.DataFrame:
    """Turns a bare close-price path into a believable OHLC+tick_volume frame (small wicks)."""
    c = np.asarray(close, dtype=float)
    open_ = np.r_[c[0], c[:-1]]
    high = np.maximum(open_, c) + 0.05
    low = np.minimum(open_, c) - 0.05
    return pd.DataFrame(
        {"open": open_, "high": high, "low": low, "close": c, "tick_volume": np.full(len(c), 100.0)}
    )


_BASE = [2000.0 + 0.3 * math.sin(i * 0.7) for i in range(190)]
# tail: a deep pivot low, a shallower-but-higher-RSI second pivot low (bullish divergence), then a
# rally that recovers RSI from oversold and closes above the prior bar's high and above VWMA200
_BUY_TAIL = [
    2000.0, 1998.0, 1996.0,
    1990.0,  # pivot 1 (deep)
    1992.0, 1994.0, 1996.0,
    1998.0, 1999.0, 2000.0,
    1998.0, 1994.0,
    1988.0,  # pivot 2 (lower price than pivot 1, but shallower RSI dip -> bullish divergence)
    1990.0, 1992.0, 1994.0,
    1998.0, 2003.0, 2008.0, 2013.0, 2018.0, 2024.0,
    2030.0,
]
_BUY_CLOSE = _BASE + _BUY_TAIL
_SELL_CLOSE = [4000.0 - c for c in _BUY_CLOSE]  # mirror image around 2000 -> bearish setup

_DEFAULT_CFG = VwmaDivConfig()


def test_core_5m_signal_detects_buy_setup() -> None:
    direction, details = core_5m_signal(_ohlc_frame(_BUY_CLOSE), _DEFAULT_CFG)
    assert direction == "BUY"
    assert details["close"] > details["vwma"]
    assert details["trend"] in ("flat", "rising")


def test_core_5m_signal_detects_sell_setup() -> None:
    direction, details = core_5m_signal(_ohlc_frame(_SELL_CLOSE), _DEFAULT_CFG)
    assert direction == "SELL"
    assert details["close"] < details["vwma"]
    assert details["trend"] in ("flat", "falling")


def test_core_5m_signal_none_when_no_divergence() -> None:
    tail_no_div = [
        2000.0, 1998.0, 1996.0,
        1960.0,  # pivot 1 much deeper -> pivot 2 cannot show a higher RSI low
        1992.0, 1994.0, 1996.0,
        1998.0, 1999.0, 2000.0,
        1998.0, 1994.0,
        1988.0,
        1990.0, 1992.0, 1994.0,
        1998.0, 2003.0, 2008.0, 2013.0, 2018.0, 2024.0,
        2030.0,
    ]
    direction, _ = core_5m_signal(_ohlc_frame(_BASE + tail_no_div), _DEFAULT_CFG)
    assert direction is None


def test_core_5m_signal_none_when_insufficient_bars() -> None:
    direction, details = core_5m_signal(_ohlc_frame(_BUY_CLOSE[-50:]), _DEFAULT_CFG)
    assert direction is None
    assert details == {}


def test_h1_bias_from_vwma_trend() -> None:
    assert h1_bias(_ohlc_frame(_BUY_CLOSE), _DEFAULT_CFG) == "BUY"
    assert h1_bias(_ohlc_frame(_SELL_CLOSE), _DEFAULT_CFG) == "SELL"


def test_h1_bias_neutral_on_flat_market() -> None:
    assert h1_bias(_ohlc_frame([2000.0] * 211), _DEFAULT_CFG) == "NEUTRAL"


def test_swing_stop_buy_beyond_recent_low() -> None:
    cfg = VwmaDivConfig(sl_lookback=5, sl_buffer_pct=0.001)
    df = _ohlc_frame([2010.0, 2005.0, 1998.0, 2002.0, 2006.0])
    sl = swing_stop(df, "BUY", cfg)
    assert sl == pytest.approx((1998.0 - 0.05) * (1 - 0.001))


def test_swing_stop_sell_beyond_recent_high() -> None:
    cfg = VwmaDivConfig(sl_lookback=5, sl_buffer_pct=0.001)
    df = _ohlc_frame([2010.0, 2005.0, 1998.0, 2002.0, 2006.0])
    sl = swing_stop(df, "SELL", cfg)
    assert sl == pytest.approx((2010.0 + 0.05) * (1 + 0.001))


# ---------------------------------------------------------------- confirmations_15m (mocked sub-checks)


def test_confirmations_15m_buy_counts_each_true_check(monkeypatch: pytest.MonkeyPatch) -> None:
    import trading_signal_bot.vwma_div_bot as mod

    monkeypatch.setattr(mod, "bullish_mss", lambda *a, **k: True)
    monkeypatch.setattr(mod, "bullish_fvg_present", lambda *a, **k: True)
    monkeypatch.setattr(mod, "rejected_from_lower_channel", lambda *a, **k: False)
    df = _ohlc_frame([2000.0 + 0.3 * math.sin(i * 0.7) for i in range(30)])
    assert confirmations_15m(df, "BUY", _DEFAULT_CFG) == 2


def test_confirmations_15m_sell_uses_bearish_checks(monkeypatch: pytest.MonkeyPatch) -> None:
    import trading_signal_bot.vwma_div_bot as mod

    monkeypatch.setattr(mod, "bearish_mss", lambda *a, **k: True)
    monkeypatch.setattr(mod, "bearish_fvg_present", lambda *a, **k: False)
    monkeypatch.setattr(mod, "rejected_from_upper_channel", lambda *a, **k: True)
    df = _ohlc_frame([2000.0 + 0.3 * math.sin(i * 0.7) for i in range(30)])
    assert confirmations_15m(df, "SELL", _DEFAULT_CFG) == 2


def test_confirmations_15m_zero_when_nothing_confirms(monkeypatch: pytest.MonkeyPatch) -> None:
    import trading_signal_bot.vwma_div_bot as mod

    monkeypatch.setattr(mod, "bullish_mss", lambda *a, **k: False)
    monkeypatch.setattr(mod, "bullish_fvg_present", lambda *a, **k: False)
    monkeypatch.setattr(mod, "rejected_from_lower_channel", lambda *a, **k: False)
    df = _ohlc_frame([2000.0 + 0.3 * math.sin(i * 0.7) for i in range(30)])
    assert confirmations_15m(df, "BUY", _DEFAULT_CFG) == 0


def test_confirmations_15m_ignores_sr_rejection_and_crt_sweep_when_disabled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Both new confirmation types default OFF - they must not even be called, let alone counted."""
    import trading_signal_bot.vwma_div_bot as mod

    monkeypatch.setattr(mod, "bullish_mss", lambda *a, **k: False)
    monkeypatch.setattr(mod, "bullish_fvg_present", lambda *a, **k: False)
    monkeypatch.setattr(mod, "rejected_from_lower_channel", lambda *a, **k: False)

    def _boom(*a, **k):
        raise AssertionError("should not be called while disabled")

    monkeypatch.setattr(mod, "bullish_sr_rejection", _boom)
    monkeypatch.setattr(mod, "bullish_crt_sweep_reclaim", _boom)
    assert _DEFAULT_CFG.enable_sr_rejection is False
    assert _DEFAULT_CFG.enable_crt_sweep is False
    df = _ohlc_frame([2000.0 + 0.3 * math.sin(i * 0.7) for i in range(30)])
    assert confirmations_15m(df, "BUY", _DEFAULT_CFG) == 0


def test_confirmations_15m_counts_sr_rejection_and_crt_sweep_when_enabled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import trading_signal_bot.vwma_div_bot as mod

    cfg = VwmaDivConfig(enable_sr_rejection=True, enable_crt_sweep=True)
    monkeypatch.setattr(mod, "bearish_mss", lambda *a, **k: False)
    monkeypatch.setattr(mod, "bearish_fvg_present", lambda *a, **k: False)
    monkeypatch.setattr(mod, "rejected_from_upper_channel", lambda *a, **k: False)
    monkeypatch.setattr(mod, "bearish_sr_rejection", lambda *a, **k: True)
    monkeypatch.setattr(mod, "bearish_crt_sweep_reclaim", lambda *a, **k: True)
    df = _ohlc_frame([2000.0 + 0.3 * math.sin(i * 0.7) for i in range(30)])
    assert confirmations_15m(df, "SELL", cfg) == 2


# ---------------------------------------------------------------- config loading


def test_load_vwma_div_config_defaults() -> None:
    cfg, trade = load_vwma_div_config({})
    assert cfg.symbol == "XAUUSD" and cfg.broker_symbol == "GOLD"
    assert cfg.min_additional_confirmations == 1
    assert trade.enabled is False
    assert trade.rr == 0.0  # no broker take-profit: TP1/2/3 are bot-managed
    assert trade.scenarios == frozenset({Scenario.VWMA_DIV_BUY, Scenario.VWMA_DIV_SELL})


def test_load_vwma_div_config_overrides_and_validation() -> None:
    cfg, trade = load_vwma_div_config(
        {
            "XM_VWMADIV_ENABLED": "1",
            "XM_VWMADIV_MIN_CONFIRMATIONS": "2",
            "XM_VWMADIV_RISK_PCT": "0.5",
        }
    )
    assert trade.enabled is True
    assert cfg.min_additional_confirmations == 2
    assert trade.risk_pct == pytest.approx(0.5)
    with pytest.raises(ValueError):
        load_vwma_div_config({"XM_VWMADIV_RISK_PCT": "50"})


# ---------------------------------------------------------------- bot state machine + trade management

UTC = timezone.utc


def make_bot(tmp_path, mt5: FakeMT5, **cfg_kw) -> tuple[VwmaDivBot, DemoTrader, list[str]]:
    msgs: list[str] = []
    cfg = VwmaDivConfig(state_file=tmp_path / "state.json", **cfg_kw)
    trade_cfg = TradeConfig(
        enabled=True,
        symbols=(cfg.symbol,),
        risk_pct=0.75,
        rr=0.0,
        kill_file=tmp_path / "PAUSE",
        state_file=tmp_path / "trades.json",
        magic=570039,
        scenarios=frozenset({Scenario.VWMA_DIV_BUY, Scenario.VWMA_DIV_SELL}),
        label="[VWMADIV]",
        risk_cap_pct=0.0,
        risk_state_files=(),
    )
    trader = DemoTrader(
        trade_cfg, mt5, lambda _s: "GOLD", lambda m: msgs.append(m) or True,
        now_fn=lambda: datetime(2026, 12, 3, 6, 0, tzinfo=UTC),
    )
    bot = VwmaDivBot(cfg, trader, mt5, lambda m: msgs.append(m) or True)
    return bot, trader, msgs


def test_1m_trigger_enters_trade_and_seeds_ratchet_state(tmp_path) -> None:
    mt5 = FakeMT5()  # ask=2000.10, bid=2000.00
    bot, trader, _ = make_bot(tmp_path, mt5)
    bot._state["pending"] = {
        "direction": "BUY", "armed_at": datetime.now(UTC).isoformat(), "sl": 1995.10,
    }
    closed_1m = pd.DataFrame({"open": [2000.0], "close": [2000.5]})  # bullish 1M candle
    bot._check_1m_trigger(closed_1m, mt5.symbol_info_tick("GOLD"))

    assert bot._state["pending"] is None
    assert len(mt5.sent) == 1
    req = mt5.sent[0]
    assert req["type"] == mt5.ORDER_TYPE_BUY
    assert req["sl"] == pytest.approx(1995.10)

    t = trader.open_trades()[0]
    m = bot._state["trade_mgmt"][str(t.ticket)]
    assert m["direction"] == "BUY"  # the ratchet itself seeds tier/risk/is_buy/entry_price on its first poll

    bot._manage_open_trades()
    m = bot._state["trade_mgmt"][str(t.ticket)]
    assert m["tier"] == 0
    assert m["risk"] == pytest.approx(t.entry - 1995.10)
    assert m["is_buy"] is True
    assert m["entry_price"] == pytest.approx(t.entry)


def test_1m_trigger_ignores_non_confirming_candle(tmp_path) -> None:
    mt5 = FakeMT5()
    bot, _trader, _ = make_bot(tmp_path, mt5)
    bot._state["pending"] = {
        "direction": "BUY", "armed_at": datetime.now(UTC).isoformat(), "sl": 1995.0,
    }
    closed_1m = pd.DataFrame({"open": [2000.0], "close": [1999.5]})  # bearish candle, pending is BUY
    bot._check_1m_trigger(closed_1m, mt5.symbol_info_tick("GOLD"))
    assert bot._state["pending"] is not None
    assert mt5.sent == []


def test_pending_setup_expires_without_1m_confirmation(tmp_path) -> None:
    mt5 = FakeMT5()
    bot, _trader, msgs = make_bot(tmp_path, mt5, pending_timeout_minutes=5.0)
    stale = datetime.now(UTC) - timedelta(minutes=10)
    bot._state["pending"] = {"direction": "BUY", "armed_at": stale.isoformat(), "sl": 1995.0}
    closed_1m = pd.DataFrame({"open": [2000.0], "close": [2000.5]})
    bot._check_1m_trigger(closed_1m, mt5.symbol_info_tick("GOLD"))
    assert bot._state["pending"] is None
    assert mt5.sent == []
    assert any("EXPIRED" in m for m in msgs)


def test_manage_open_trades_ratchet_takes_partial_and_moves_sl_at_checkpoint_1(tmp_path) -> None:
    mt5 = FakeMT5()  # ask=2000.10, bid=2000.00 (fixed)
    bot, trader, msgs = make_bot(tmp_path, mt5)
    bot._enter("BUY", sl=1995.10, tick=mt5.symbol_info_tick("GOLD"))  # entry 2000.10, risk 5.0
    t = trader.open_trades()[0]
    original_volume = t.volume

    # price has rallied to checkpoint 1: entry + 1.5R = 2000.10 + 1.5*5.0 = 2007.60
    mt5.symbol_info_tick = lambda *_a: NS(ask=2007.70, bid=2007.60)

    bot._manage_open_trades()

    m = bot._state["trade_mgmt"][str(t.ticket)]
    assert m["tier"] == 1
    assert m["partials_done"] == [1]
    assert any("RATCHET" in msg and "tier 0->1" in msg for msg in msgs)

    deal_requests = [r for r in mt5.sent if r.get("position") == t.ticket]
    assert any(r["comment"].endswith("partial") for r in deal_requests)  # the 25% partial close fired
    assert trader.open_trades()[0].volume < original_volume

    sltp_requests = [r for r in mt5.sent if r.get("action") == mt5.TRADE_ACTION_SLTP]
    assert len(sltp_requests) == 1
    expected_sl = t.entry + 1.2 * 5.0
    assert sltp_requests[0]["sl"] == pytest.approx(expected_sl)
    assert trader.open_trades()[0].sl == pytest.approx(expected_sl)


def test_manage_open_trades_ratchet_keeps_climbing_with_no_final_take_profit(tmp_path) -> None:
    """Past checkpoint 3 there is no more scheduled profit-take - the runner just keeps trailing."""
    mt5 = FakeMT5()
    bot, trader, msgs = make_bot(tmp_path, mt5)
    bot._enter("BUY", sl=1995.10, tick=mt5.symbol_info_tick("GOLD"))  # entry 2000.10, risk 5.0
    t = trader.open_trades()[0]
    bot._state["trade_mgmt"][str(t.ticket)].update(
        {
            "tier": 3,
            "risk": 5.0,
            "is_buy": True,
            "entry_price": t.entry,
            "original_volume": t.volume,
            "partials_done": [1, 2, 3],
        }
    )

    # checkpoint 4: entry + 5.0625R = 2000.10 + 25.3125 = 2025.4125
    checkpoint4 = t.entry + 5.0625 * 5.0
    mt5.symbol_info_tick = lambda *_a: NS(ask=checkpoint4 + 0.1, bid=checkpoint4)

    bot._manage_open_trades()

    m = bot._state["trade_mgmt"][str(t.ticket)]
    assert m["tier"] == 4
    assert m["partials_done"] == [1, 2, 3]  # unchanged: checkpoint 4 takes no partial

    close_requests = [r for r in mt5.sent if r.get("comment", "").endswith("exit")]
    assert close_requests == []  # no full close -- the trade is still open and still has a ticket
    assert trader.open_trades()[0].exit_reason == ""

    sltp_requests = [r for r in mt5.sent if r.get("action") == mt5.TRADE_ACTION_SLTP]
    assert len(sltp_requests) == 1
    assert sltp_requests[0]["sl"] == pytest.approx(t.entry + 4.05 * 5.0)


def test_manage_open_trades_drops_mgmt_entry_for_a_position_closed_elsewhere(tmp_path) -> None:
    mt5 = FakeMT5()
    bot, trader, _ = make_bot(tmp_path, mt5)
    bot._enter("BUY", sl=1995.10, tick=mt5.symbol_info_tick("GOLD"))
    ticket = trader.open_trades()[0].ticket
    mt5.positions.clear()  # broker closed it (e.g. stop loss hit) without this bot's involvement
    mt5.deals = [NS(position_id=ticket, entry=1, profit=-10.0, commission=0, swap=0, price=1995.10)]
    trader.poll_closed()  # this is what actually drops it from trader's own tracked positions
    bot._manage_open_trades()
    assert str(ticket) not in bot._state["trade_mgmt"]


def test_manage_open_trades_closes_pre_tp1_on_bias_flip(tmp_path) -> None:
    mt5 = FakeMT5()
    bot, trader, msgs = make_bot(tmp_path, mt5)
    bot._enter("BUY", sl=1995.10, tick=mt5.symbol_info_tick("GOLD"))
    t = trader.open_trades()[0]
    bot._state["bias"] = "SELL"  # 1H bias has flipped against the open BUY

    bot._manage_open_trades()

    # the close order is sent for the FULL volume (not a TP1-style 50% partial), and the tracked
    # position records why -- trade_mgmt itself only drops the ticket on the NEXT poll, once
    # trader.poll_closed() notices the position is actually gone (same lag as any other close).
    close_requests = [r for r in mt5.sent if r.get("position") == t.ticket]
    assert len(close_requests) == 1 and close_requests[0]["volume"] == pytest.approx(t.volume)
    assert trader.open_trades()[0].exit_reason == "REVERSAL"
    assert any("REVERSAL EXIT" in m and "bias flipped" in m for m in msgs)


def test_manage_open_trades_closes_pre_tp1_on_opposing_15m_structure(tmp_path, monkeypatch) -> None:
    import trading_signal_bot.vwma_div_bot as mod

    mt5 = FakeMT5()
    fake_15m = _ohlc_frame([2000.0] * 70)
    fake_15m.insert(0, "time", range(len(fake_15m)))  # just needs >= mss_max_lookback bars
    mt5.copy_rates_from_pos = lambda *_a, **_kw: fake_15m
    monkeypatch.setattr(mod, "bearish_mss", lambda *a, **k: True)  # structure broke against the BUY
    monkeypatch.setattr(mod, "bullish_mss", lambda *a, **k: False)
    bot, trader, msgs = make_bot(tmp_path, mt5)
    bot._enter("BUY", sl=1995.10, tick=mt5.symbol_info_tick("GOLD"))
    t = trader.open_trades()[0]
    bot._state["bias"] = "NEUTRAL"  # bias itself hasn't flipped -- only 15M structure has

    bot._manage_open_trades()

    close_requests = [r for r in mt5.sent if r.get("position") == t.ticket]
    assert len(close_requests) == 1 and close_requests[0]["volume"] == pytest.approx(t.volume)
    assert trader.open_trades()[0].exit_reason == "REVERSAL"
    assert any("REVERSAL EXIT" in m and "structure broke" in m for m in msgs)


def test_manage_open_trades_ignores_reversal_signals_once_past_tier_zero(tmp_path) -> None:
    """Reversal protection must not fire once the ratchet has already locked in a tier."""
    mt5 = FakeMT5()  # ask=2000.10, bid=2000.00 (fixed) -- flat, so the ratchet itself won't advance
    bot, trader, msgs = make_bot(tmp_path, mt5)
    bot._enter("BUY", sl=1995.10, tick=mt5.symbol_info_tick("GOLD"))
    t = trader.open_trades()[0]
    bot._state["trade_mgmt"][str(t.ticket)].update(
        {
            "tier": 1,
            "risk": 5.0,
            "is_buy": True,
            "entry_price": t.entry,
            "original_volume": t.volume,
            "partials_done": [1],
        }
    )
    bot._state["bias"] = "SELL"  # bias has flipped, but it's too late to matter

    bot._manage_open_trades()

    assert str(t.ticket) in bot._state["trade_mgmt"]  # still open
    close_requests = [r for r in mt5.sent if r.get("position") == t.ticket]
    assert close_requests == []
    assert not any("REVERSAL EXIT" in m for m in msgs)


# ---------------------------------------------------------------- website settings (Goldmine)


def test_apply_remote_overrides_maps_each_field_to_its_env_var() -> None:
    overrides = {
        "enabled": False,
        "riskPct": 1.25,
        "minAdditionalConfirmations": 2,
        "pendingTimeoutMinutes": 30,
        "dailyLossPct": 3.5,
    }
    merged = _apply_remote_overrides({"XM_VWMADIV_RISK_PCT": "0.75"}, overrides=overrides)
    assert merged["XM_VWMADIV_ENABLED"] == "0"
    assert merged["XM_VWMADIV_RISK_PCT"] == "1.25"
    assert merged["XM_VWMADIV_MIN_CONFIRMATIONS"] == "2"
    assert merged["XM_VWMADIV_PENDING_TIMEOUT_MIN"] == "30"
    assert merged["XM_VWMADIV_DAILY_LOSS_PCT"] == "3.5"


def test_apply_remote_overrides_leaves_env_untouched_when_no_override_present() -> None:
    merged = _apply_remote_overrides({"XM_VWMADIV_RISK_PCT": "0.75"}, overrides={})
    assert merged == {"XM_VWMADIV_RISK_PCT": "0.75"}


def test_load_vwma_div_config_honors_remote_overrides_end_to_end() -> None:
    env = _apply_remote_overrides(
        {"XM_VWMADIV_ENABLED": "0"},
        overrides={"enabled": True, "riskPct": 1.5, "minAdditionalConfirmations": 3, "pendingTimeoutMinutes": 45, "dailyLossPct": 4.0},
    )
    cfg, trade = load_vwma_div_config(env)
    assert trade.enabled is True
    assert trade.risk_pct == pytest.approx(1.5)
    assert cfg.min_additional_confirmations == 3
    assert cfg.pending_timeout_minutes == pytest.approx(45)
    assert trade.daily_loss_pct == pytest.approx(4.0)


def test_load_remote_overrides_missing_file_is_empty(tmp_path) -> None:
    assert _load_remote_overrides(tmp_path / "does_not_exist.json") == {}


def test_load_remote_overrides_malformed_file_is_empty(tmp_path) -> None:
    path = tmp_path / "state.json"
    path.write_text("not json", encoding="utf-8")
    assert _load_remote_overrides(path) == {}


def test_validate_goldmine_remote_settings_accepts_a_valid_payload() -> None:
    raw = {
        "schemaVersion": 1, "enabled": True, "riskPct": 1.0,
        "minAdditionalConfirmations": 2, "pendingTimeoutMinutes": 20, "dailyLossPct": 3.0,
    }
    validated = validate_goldmine_remote_settings(raw)
    assert validated == {
        "enabled": True, "riskPct": 1.0, "minAdditionalConfirmations": 2.0,
        "pendingTimeoutMinutes": 20.0, "dailyLossPct": 3.0,
        "enableSrRejectionConfirmation": False, "enableCrtSweepConfirmation": False,
    }


def test_validate_goldmine_remote_settings_accepts_a_payload_with_the_new_crt_flags() -> None:
    raw = {
        "schemaVersion": 1, "enabled": True, "riskPct": 1.0,
        "minAdditionalConfirmations": 6, "pendingTimeoutMinutes": 20, "dailyLossPct": 3.0,
        "enableSrRejectionConfirmation": True, "enableCrtSweepConfirmation": True,
    }
    validated = validate_goldmine_remote_settings(raw)
    assert validated["minAdditionalConfirmations"] == 6.0
    assert validated["enableSrRejectionConfirmation"] is True
    assert validated["enableCrtSweepConfirmation"] is True


def test_validate_goldmine_remote_settings_rejects_non_bool_crt_flag() -> None:
    raw = {
        "schemaVersion": 1, "enabled": True, "riskPct": 1.0,
        "minAdditionalConfirmations": 1, "pendingTimeoutMinutes": 15, "dailyLossPct": 2.0,
        "enableCrtSweepConfirmation": "yes",
    }
    with pytest.raises(ValueError, match="enableCrtSweepConfirmation"):
        validate_goldmine_remote_settings(raw)


def test_validate_goldmine_remote_settings_rejects_not_a_dict() -> None:
    with pytest.raises(ValueError, match="not an object"):
        validate_goldmine_remote_settings([1, 2, 3])


def test_validate_goldmine_remote_settings_rejects_wrong_schema_version() -> None:
    with pytest.raises(ValueError, match="schemaVersion"):
        validate_goldmine_remote_settings({"schemaVersion": 2})


@pytest.mark.parametrize(
    "key,value",
    [
        ("riskPct", 5.0),
        ("riskPct", 0.0),
        ("minAdditionalConfirmations", 7),
        ("minAdditionalConfirmations", -1),
        ("pendingTimeoutMinutes", 0),
        ("pendingTimeoutMinutes", 200),
        ("dailyLossPct", 0.1),
        ("dailyLossPct", 20),
    ],
)
def test_validate_goldmine_remote_settings_rejects_out_of_range(key: str, value: float) -> None:
    raw = {
        "schemaVersion": 1, "enabled": True, "riskPct": 1.0,
        "minAdditionalConfirmations": 1, "pendingTimeoutMinutes": 15, "dailyLossPct": 2.0,
    }
    raw[key] = value
    with pytest.raises(ValueError, match=key):
        validate_goldmine_remote_settings(raw)


def test_validate_goldmine_remote_settings_rejects_non_bool_enabled() -> None:
    raw = {
        "schemaVersion": 1, "enabled": "yes", "riskPct": 1.0,
        "minAdditionalConfirmations": 1, "pendingTimeoutMinutes": 15, "dailyLossPct": 2.0,
    }
    with pytest.raises(ValueError, match="enabled"):
        validate_goldmine_remote_settings(raw)


class FakeSettingsClient:
    def __init__(self, fetch_result: FetchResult) -> None:
        self._fetch_result = fetch_result
        self.reports: list[tuple[int, str | None, int | None]] = []

    def fetch(self, have_version: int | None) -> FetchResult:
        return self._fetch_result

    def report(self, running_version: int, error: str | None = None, rejected_version: int | None = None) -> bool:
        self.reports.append((running_version, error, rejected_version))
        return True


def test_poll_goldmine_settings_unchanged_does_nothing(tmp_path) -> None:
    client = FakeSettingsClient(FetchResult("unchanged", version=3))
    state_path = tmp_path / "state.json"
    msgs: list[str] = []
    applied = poll_goldmine_settings(client, state_path, lambda m: msgs.append(m) or True)
    assert applied is False
    assert not state_path.exists()
    assert client.reports == []
    assert msgs == []


def test_poll_goldmine_settings_error_does_nothing(tmp_path) -> None:
    client = FakeSettingsClient(FetchResult("error", message="website unreachable"))
    state_path = tmp_path / "state.json"
    applied = poll_goldmine_settings(client, state_path, lambda m: True)
    assert applied is False
    assert not state_path.exists()
    assert client.reports == []


def test_poll_goldmine_settings_applies_a_valid_new_version(tmp_path) -> None:
    raw = {
        "schemaVersion": 1, "enabled": False, "riskPct": 1.1,
        "minAdditionalConfirmations": 2, "pendingTimeoutMinutes": 25, "dailyLossPct": 3.0,
    }
    client = FakeSettingsClient(FetchResult("new", version=2, settings=raw))
    state_path = tmp_path / "state.json"
    msgs: list[str] = []
    applied = poll_goldmine_settings(client, state_path, lambda m: msgs.append(m) or True)
    assert applied is True
    stored = _load_remote_overrides(state_path)
    assert stored["riskPct"] == 1.1
    assert stored["enabled"] is False
    assert client.reports == [(2, None, None)]
    assert any("v2" in m for m in msgs)


def test_poll_goldmine_settings_rejects_an_invalid_new_version_and_reports_it(tmp_path) -> None:
    bad = {"schemaVersion": 1, "enabled": True, "riskPct": 99, "minAdditionalConfirmations": 1, "pendingTimeoutMinutes": 15, "dailyLossPct": 2.0}
    client = FakeSettingsClient(FetchResult("new", version=5, settings=bad))
    state_path = tmp_path / "state.json"
    applied = poll_goldmine_settings(client, state_path, lambda m: True)
    assert applied is False
    assert not state_path.exists()
    assert len(client.reports) == 1
    running_version, error, rejected_version = client.reports[0]
    assert running_version == 0
    assert error is not None and "riskPct" in error
    assert rejected_version == 5
