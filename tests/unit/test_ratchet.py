from dataclasses import dataclass

import pytest

from trading_signal_bot.ratchet import (
    RatchetState,
    advance_tier,
    manage_open_trades,
    profit_r,
    sl_price,
    tier_sl_r,
    tier_trigger_r,
)


def _buy(entry: float = 100.0, risk: float = 1.0, tier: int = 0) -> RatchetState:
    return RatchetState(tier=tier, risk_distance=risk, is_buy=True, entry=entry)


def _sell(entry: float = 100.0, risk: float = 1.0, tier: int = 0) -> RatchetState:
    return RatchetState(tier=tier, risk_distance=risk, is_buy=False, entry=entry)


@dataclass
class _FakeTrade:
    ticket: int
    symbol: str
    direction: str
    entry: float
    sl: float
    volume: float = 1.0


@dataclass
class _FakeTick:
    bid: float
    ask: float


class _FakeTrader:
    def __init__(self) -> None:
        self.sl_calls: list[tuple[int, float]] = []
        self.partial_calls: list[tuple[int, float, str]] = []
        self.closed: list[tuple[int, str]] = []
        self.fail_modify = False
        self.fail_partial = False

    def modify_stop_loss(self, ticket: int, new_sl: float) -> bool:
        if self.fail_modify:
            return False
        self.sl_calls.append((ticket, new_sl))
        return True

    def partial_close(self, ticket: int, volume: float, reason: str) -> bool:
        if self.fail_partial:
            return False
        self.partial_calls.append((ticket, volume, reason))
        return True

    def close_position(self, ticket: int, reason: str) -> bool:
        self.closed.append((ticket, reason))
        return True


def test_profit_r_buy_and_sell() -> None:
    assert profit_r(_buy(), 101.0) == 1.0
    assert profit_r(_buy(), 99.5) == -0.5
    assert profit_r(_sell(), 99.0) == 1.0
    assert profit_r(_sell(), 100.5) == -0.5


def test_tier_trigger_r_grows_by_1_5x_each_checkpoint() -> None:
    assert tier_trigger_r(1) == pytest.approx(1.5)
    assert tier_trigger_r(2) == pytest.approx(2.25)
    assert tier_trigger_r(3) == pytest.approx(3.375)
    assert tier_trigger_r(4) == pytest.approx(5.0625)


def test_tier_sl_r_is_80_percent_of_that_tiers_own_trigger() -> None:
    assert tier_sl_r(0) == -0.5
    assert tier_sl_r(1) == pytest.approx(1.2)  # 0.8 * 1.5
    assert tier_sl_r(2) == pytest.approx(1.8)  # 0.8 * 2.25
    assert tier_sl_r(3) == pytest.approx(2.7)  # 0.8 * 3.375
    assert tier_sl_r(4) == pytest.approx(4.05)  # 0.8 * 5.0625


def test_advance_tier_requires_reaching_each_checkpoints_own_trigger() -> None:
    assert advance_tier(0, 1.49) == 0
    assert advance_tier(0, 1.5) == 1
    assert advance_tier(1, 2.24) == 1
    assert advance_tier(1, 2.25) == 2
    assert advance_tier(2, 3.375) == 3


def test_advance_tier_never_moves_backward() -> None:
    assert advance_tier(2, 0.0) == 2
    assert advance_tier(3, -5.0) == 3


def test_advance_tier_is_unbounded_and_keeps_climbing() -> None:
    assert advance_tier(0, tier_trigger_r(10)) == 10


def test_sl_price_matches_confirmed_sheet_numbers_buy() -> None:
    state = _buy(entry=100.0, risk=100.0)
    assert sl_price(state, 0) == 50.0
    assert sl_price(state, 1) == 220.0  # 100 + 1.2*100
    assert sl_price(state, 2) == 280.0  # 100 + 1.8*100
    assert sl_price(state, 3) == 370.0  # 100 + 2.7*100


def test_sl_price_matches_confirmed_sheet_numbers_sell() -> None:
    state = _sell(entry=100.0, risk=100.0)
    assert sl_price(state, 0) == 150.0
    assert sl_price(state, 1) == pytest.approx(-20.0)  # 100 - 1.2*100
    assert sl_price(state, 2) == pytest.approx(-80.0)  # 100 - 1.8*100


def test_new_sl_is_always_on_the_valid_side_of_price_at_the_moment_it_advances() -> None:
    state = _buy(entry=100.0, risk=100.0)
    for tier in range(1, 6):
        trigger_r = tier_trigger_r(tier)
        price_at_trigger = state.entry + trigger_r * state.risk_distance
        new_sl = sl_price(state, tier)
        assert new_sl <= price_at_trigger


def test_manage_open_trades_initializes_state_from_entry_sl_and_volume() -> None:
    trade = _FakeTrade(ticket=1, symbol="XAUUSD", direction="BUY", entry=100.0, sl=90.0, volume=1.0)
    trader = _FakeTrader()
    state: dict = {}
    notifications: list[str] = []
    manage_open_trades(trader, [trade], _FakeTick(bid=101.0, ask=101.2), state, notifications.append, tag="[T]")
    assert state["1"] == {
        "tier": 0,
        "risk": 10.0,
        "is_buy": True,
        "entry_price": 100.0,
        "original_volume": 1.0,
        "partials_done": [],
    }
    assert trader.sl_calls == []
    assert trader.partial_calls == []
    assert notifications == []


def test_manage_open_trades_takes_a_partial_close_and_moves_sl_at_checkpoint_1() -> None:
    trade = _FakeTrade(ticket=1, symbol="XAUUSD", direction="BUY", entry=100.0, sl=90.0, volume=1.0)
    trader = _FakeTrader()
    state: dict = {}
    notifications: list[str] = []
    # price at checkpoint 1 (+1.5R: risk=10 -> entry+15=115)
    manage_open_trades(trader, [trade], _FakeTick(bid=115.0, ask=115.2), state, notifications.append, tag="[T]")
    assert state["1"]["tier"] == 1
    assert state["1"]["partials_done"] == [1]
    assert trader.partial_calls == [(1, 0.25, "RATCHET_T1")]
    assert trader.sl_calls == [(1, 100.0 + 1.2 * 10.0)]
    assert len(notifications) == 1
    assert "tier 0->1" in notifications[0]


def test_manage_open_trades_stops_taking_partials_after_checkpoint_3() -> None:
    trade = _FakeTrade(ticket=1, symbol="XAUUSD", direction="BUY", entry=100.0, sl=90.0, volume=1.0)
    trader = _FakeTrader()
    # checkpoint 4 price: entry + 5.0625R = 100 + 50.625 = 150.625
    state: dict = {}
    manage_open_trades(trader, [trade], _FakeTick(bid=150.625, ask=150.8), state, lambda *_: True, tag="[T]")
    assert state["1"]["tier"] == 4
    assert state["1"]["partials_done"] == [1, 2, 3]  # not 4 -- only checkpoints 1-3 ever take a partial
    assert [c[2] for c in trader.partial_calls] == ["RATCHET_T1", "RATCHET_T2", "RATCHET_T3"]
    assert trader.sl_calls == [(1, 100.0 + 4.05 * 10.0)]  # jumped straight to tier 4's stop
    assert trader.closed == []  # no final take-profit -- the runner just keeps riding


def test_manage_open_trades_keeps_climbing_past_checkpoint_4_with_no_more_partials() -> None:
    trade = _FakeTrade(ticket=1, symbol="XAUUSD", direction="BUY", entry=100.0, sl=90.0, volume=1.0)
    trader = _FakeTrader()
    state = {
        "1": {
            "tier": 4,
            "risk": 10.0,
            "is_buy": True,
            "entry_price": 100.0,
            "original_volume": 1.0,
            "partials_done": [1, 2, 3],
        }
    }
    # checkpoint 5: 1.5**5 = 7.59375R -> price = 100 + 75.9375 = 175.9375
    manage_open_trades(trader, [trade], _FakeTick(bid=175.9375, ask=176.0), state, lambda *_: True, tag="[T]")
    assert state["1"]["tier"] == 5
    assert state["1"]["partials_done"] == [1, 2, 3]  # unchanged: no 5th partial
    assert trader.partial_calls == []
    assert trader.sl_calls == [(1, 100.0 + 0.8 * 7.59375 * 10.0)]


def test_manage_open_trades_does_not_advance_tier_when_broker_rejects_sl_modify() -> None:
    trade = _FakeTrade(ticket=1, symbol="XAUUSD", direction="BUY", entry=100.0, sl=90.0, volume=1.0)
    trader = _FakeTrader()
    trader.fail_modify = True
    state: dict = {}
    manage_open_trades(trader, [trade], _FakeTick(bid=115.0, ask=115.2), state, lambda *_: True, tag="[T]")
    assert state["1"]["tier"] == 0  # not persisted: retry next poll
    # the partial close still went through -- it is not gated on the SL modify succeeding
    assert state["1"]["partials_done"] == [1]


def test_manage_open_trades_retries_a_failed_partial_close_next_poll() -> None:
    trade = _FakeTrade(ticket=1, symbol="XAUUSD", direction="BUY", entry=100.0, sl=90.0, volume=1.0)
    trader = _FakeTrader()
    trader.fail_partial = True
    state: dict = {}
    manage_open_trades(trader, [trade], _FakeTick(bid=115.0, ask=115.2), state, lambda *_: True, tag="[T]")
    assert state["1"]["tier"] == 1  # SL protection still applied
    assert state["1"]["partials_done"] == []  # not marked done: will retry

    trader.fail_partial = False
    manage_open_trades(trader, [trade], _FakeTick(bid=115.0, ask=115.2), state, lambda *_: True, tag="[T]")
    assert state["1"]["partials_done"] == [1]
    assert trader.partial_calls == [(1, 0.25, "RATCHET_T1")]


def test_manage_open_trades_sell_side_math() -> None:
    trade = _FakeTrade(ticket=2, symbol="XAUUSD", direction="SELL", entry=100.0, sl=110.0, volume=1.0)
    trader = _FakeTrader()
    state: dict = {}
    manage_open_trades(trader, [trade], _FakeTick(bid=84.8, ask=85.0), state, lambda *_: True, tag="[T]")
    assert state["2"]["tier"] == 1
    assert trader.sl_calls == [(2, 100.0 - 1.2 * 10.0)]


def test_manage_open_trades_ignores_trade_with_no_stop_distance() -> None:
    trade = _FakeTrade(ticket=1, symbol="XAUUSD", direction="BUY", entry=100.0, sl=100.0, volume=1.0)
    trader = _FakeTrader()
    state: dict = {}
    manage_open_trades(trader, [trade], _FakeTick(bid=101.0, ask=101.2), state, lambda *_: True, tag="[T]")
    assert state == {}
    assert trader.sl_calls == []


def test_manage_open_trades_preserves_caller_seeded_extra_fields() -> None:
    trade = _FakeTrade(ticket=1, symbol="XAUUSD", direction="BUY", entry=100.0, sl=90.0, volume=1.0)
    trader = _FakeTrader()
    state = {"1": {"direction": "BUY"}}  # pre-seeded by the caller before ratchet state exists
    manage_open_trades(trader, [trade], _FakeTick(bid=101.0, ask=101.2), state, lambda *_: True, tag="[T]")
    assert state["1"]["direction"] == "BUY"
    assert state["1"]["tier"] == 0
    assert state["1"]["risk"] == 10.0


def test_manage_open_trades_prunes_state_for_tickets_no_longer_open() -> None:
    state = {"99": {"tier": 1, "risk": 10.0, "is_buy": True, "entry_price": 100.0}}
    trader = _FakeTrader()
    manage_open_trades(trader, [], _FakeTick(bid=100.0, ask=100.1), state, lambda *_: True, tag="[T]")
    assert state == {}
