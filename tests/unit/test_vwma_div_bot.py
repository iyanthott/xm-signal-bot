from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as NS  # noqa: N814

import numpy as np
import pandas as pd
import pytest
from test_trader import FakeMT5  # bare import: pytest adds each test file's dir to sys.path

from trading_signal_bot.models import Scenario
from trading_signal_bot.trader import DemoTrader, TradeConfig
from trading_signal_bot.vwma_div_bot import (
    VwmaDivBot,
    VwmaDivConfig,
    confirmations_15m,
    core_5m_signal,
    h1_bias,
    load_vwma_div_config,
    swing_stop,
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


def test_1m_trigger_enters_trade_and_sets_tp_levels(tmp_path) -> None:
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
    r = t.entry - 1995.10
    m = bot._state["trade_mgmt"][str(t.ticket)]
    assert m["tp1"] == pytest.approx(t.entry + r)
    assert m["tp2"] == pytest.approx(t.entry + 2 * r)
    assert m["tp3"] == pytest.approx(t.entry + 3 * r)
    assert m["partial_done"] is False
    assert m["breakeven_done"] is False
    assert m["trailing_active"] is False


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


def test_manage_open_trades_partial_closes_and_moves_to_breakeven_at_tp1(tmp_path) -> None:
    mt5 = FakeMT5()  # ask=2000.10, bid=2000.00 (fixed)
    bot, trader, msgs = make_bot(tmp_path, mt5)
    bot._enter("BUY", sl=1995.10, tick=mt5.symbol_info_tick("GOLD"))
    t = trader.open_trades()[0]
    original_volume = t.volume
    m = bot._state["trade_mgmt"][str(t.ticket)]
    m["tp1"], m["tp2"] = 1999.0, 2010.0  # TP1 already behind the fixed bid (2000.00); TP2 is not

    bot._manage_open_trades()

    assert m["partial_done"] is True
    assert m["breakeven_done"] is True
    assert m["trailing_active"] is False
    # "half" is rounded DOWN to the 0.01 volume step, so 0.15 lots -> close 0.07, not an exact half
    closed = round(math.floor(original_volume / 2 / 0.01 + 1e-9) * 0.01, 8)
    assert trader.open_trades()[0].volume == pytest.approx(original_volume - closed)
    assert any("PARTIAL CLOSE" in msg for msg in msgs)
    assert any("BREAKEVEN" in msg for msg in msgs)
    sltp_requests = [r for r in mt5.sent if r.get("action") == mt5.TRADE_ACTION_SLTP]
    assert len(sltp_requests) == 1 and sltp_requests[0]["sl"] == pytest.approx(t.entry)


def test_manage_open_trades_activates_trailing_and_ratchets_stop_after_tp2(tmp_path) -> None:
    mt5 = FakeMT5()
    bot, trader, msgs = make_bot(tmp_path, mt5)
    bot._enter("BUY", sl=1995.10, tick=mt5.symbol_info_tick("GOLD"))  # entry 2000.10, r=5.0
    t = trader.open_trades()[0]
    m = bot._state["trade_mgmt"][str(t.ticket)]
    m["partial_done"], m["breakeven_done"] = True, True  # TP1 already handled in an earlier poll

    # price has since rallied well past TP2 (2010.10)
    mt5.symbol_info_tick = lambda *_a: NS(ask=2011.10, bid=2011.00)

    bot._manage_open_trades()

    assert m["trailing_active"] is True
    assert any("TRAILING ACTIVE" in msg for msg in msgs)
    sltp_requests = [r for r in mt5.sent if r.get("action") == mt5.TRADE_ACTION_SLTP]
    assert len(sltp_requests) == 1
    expected_sl = 2011.00 - m["r"]  # bid - R, the trailing distance
    assert sltp_requests[0]["sl"] == pytest.approx(expected_sl)
    assert trader.open_trades()[0].sl == pytest.approx(expected_sl)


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
