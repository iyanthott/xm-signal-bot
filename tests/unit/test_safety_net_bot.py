from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace as NS  # noqa: N814

import pytest

from trading_signal_bot.dip_bot import DIP_MAGIC
from trading_signal_bot.safety_net_bot import (
    GOVERNED_MAGICS,
    SafetyNetBot,
    SafetyNetConfig,
    initial_stop_price,
    load_safety_net_config,
)
from trading_signal_bot.vwma_div_bot import VWMA_DIV_MAGIC


class FakeMT5:
    ACCOUNT_TRADE_MODE_DEMO = 0
    TRADE_ACTION_DEAL = 1
    TRADE_ACTION_SLTP = 6
    ORDER_TYPE_BUY = 0
    ORDER_TYPE_SELL = 1
    POSITION_TYPE_BUY = 0
    POSITION_TYPE_SELL = 1
    ORDER_TIME_GTC = 0
    ORDER_FILLING_FOK = 0
    ORDER_FILLING_IOC = 1
    ORDER_FILLING_RETURN = 2
    TRADE_RETCODE_DONE = 10009
    TRADE_RETCODE_MARKET_CLOSED = 10018

    def __init__(self) -> None:
        self.positions: list[NS] = []
        self.sent: list[dict] = []
        self.next_ticket = 1000
        self.prices: dict[str, float] = {}
        self.market_closed = False

    def add_position(self, symbol: str, magic: int, is_buy: bool, entry: float, sl: float = 0.0,
                      volume: float = 1.0, price: float | None = None) -> NS:
        self.next_ticket += 1
        pos = NS(
            ticket=self.next_ticket, symbol=symbol, magic=magic,
            type=self.POSITION_TYPE_BUY if is_buy else self.POSITION_TYPE_SELL,
            price_open=entry, sl=sl, tp=0.0, volume=volume, time=1_700_000_000,
        )
        self.positions.append(pos)
        self.prices.setdefault(symbol, price if price is not None else entry)
        return pos

    def positions_get(self, symbol=None):
        return [p for p in self.positions if symbol is None or p.symbol == symbol]

    def symbol_info(self, symbol):
        return NS(digits=2, volume_step=0.01, volume_min=0.01, filling_mode=2)

    def symbol_info_tick(self, symbol):
        price = self.prices.get(symbol)
        if price is None:
            return None
        return NS(bid=price, ask=price + 0.1)

    def order_check(self, req):
        if self.market_closed:
            return NS(retcode=self.TRADE_RETCODE_MARKET_CLOSED, comment="Market closed")
        return NS(retcode=self.TRADE_RETCODE_DONE, comment="Done")

    def order_send(self, req):
        self.sent.append(req)
        pos = next((p for p in self.positions if p.ticket == req.get("position")), None)
        if pos is None:
            return NS(retcode=self.TRADE_RETCODE_DONE)
        if req["action"] == self.TRADE_ACTION_SLTP:
            pos.sl = req["sl"]
        elif req["action"] == self.TRADE_ACTION_DEAL:  # partial/full close
            if req["volume"] >= pos.volume - 1e-9:
                self.positions.remove(pos)
            else:
                pos.volume = round(pos.volume - req["volume"], 8)
        return NS(retcode=self.TRADE_RETCODE_DONE)


def make_bot(tmp_path: Path, mt5: FakeMT5, **overrides) -> tuple[SafetyNetBot, list[str]]:
    msgs: list[str] = []
    cfg = SafetyNetConfig(
        enabled=True, stop_pct=overrides.get("stop_pct", 0.08),
        kill_file=tmp_path / "PAUSE", state_file=tmp_path / "state.json",
    )
    return SafetyNetBot(cfg, mt5, lambda m: msgs.append(m) or True), msgs


def test_load_safety_net_config_defaults():
    cfg = load_safety_net_config({})
    assert cfg.enabled is True  # on by default - the whole point is a standing fleet-wide rule
    assert cfg.stop_pct == pytest.approx(0.08)


def test_load_safety_net_config_overrides():
    cfg = load_safety_net_config({"XM_SAFETYNET_ENABLED": "0", "XM_SAFETYNET_STOP_PCT": "5"})
    assert cfg.enabled is False
    assert cfg.stop_pct == pytest.approx(0.05)


def test_initial_stop_price_direction():
    assert initial_stop_price(100.0, is_buy=True, stop_pct=0.08) == pytest.approx(92.0)
    assert initial_stop_price(100.0, is_buy=False, stop_pct=0.08) == pytest.approx(108.0)


def test_governed_magics_are_distinct_and_known():
    # DIP and Goldmine's own magics must never be touched by the safety net.
    assert DIP_MAGIC in GOVERNED_MAGICS
    assert VWMA_DIV_MAGIC in GOVERNED_MAGICS
    assert len(GOVERNED_MAGICS) == 8


def test_governed_position_is_never_touched(tmp_path: Path):
    mt5 = FakeMT5()
    pos = mt5.add_position("GOLD", DIP_MAGIC, is_buy=True, entry=2000.0, sl=0.0)
    bot, msgs = make_bot(tmp_path, mt5)
    bot.step()
    assert pos.sl == 0.0  # untouched - Dip bot manages its own stop
    assert mt5.sent == []
    assert msgs == []


def test_ungoverned_buy_with_no_stop_gets_one_set(tmp_path: Path):
    mt5 = FakeMT5()
    pos = mt5.add_position("Nvidia", 570050, is_buy=True, entry=100.0, sl=0.0)
    bot, msgs = make_bot(tmp_path, mt5)
    bot.step()
    assert pos.sl == pytest.approx(92.0)
    assert any("ADOPTED" in m and "Nvidia" in m for m in msgs)


def test_ungoverned_sell_with_no_stop_gets_one_set(tmp_path: Path):
    mt5 = FakeMT5()
    pos = mt5.add_position("ETHUSD", 0, is_buy=False, entry=1375.0, sl=0.0)  # magic 0 = opened manually
    bot, msgs = make_bot(tmp_path, mt5)
    bot.step()
    assert pos.sl == pytest.approx(1375.0 * 1.08)
    assert any("ADOPTED" in m for m in msgs)


def test_position_already_past_flat_pct_falls_back_to_current_price(tmp_path: Path):
    """Reproduces the real Nvidia case (2026-12-16): a BUY sitting unmanaged long enough that it's
    already down more than stop_pct from entry. An entry-relative stop would land ABOVE the
    current bid - invalid, broker-rejected (INVALID_STOPS) - so it must fall back to stop_pct of
    room from the CURRENT price instead."""
    mt5 = FakeMT5()
    pos = mt5.add_position("Nvidia", 570050, is_buy=True, entry=131.8, sl=0.0, price=117.71)
    entry_based = 131.8 * 0.92  # 121.256 - already above current price 117.71: invalid for a BUY stop
    assert entry_based > 117.71
    bot, msgs = make_bot(tmp_path, mt5)
    bot.step()
    assert pos.sl == pytest.approx(117.71 * 0.92, abs=0.01)  # fell back to current-price-relative
    assert pos.sl < 117.71  # still a valid BUY stop (below current price)
    assert any("ADOPTED" in m for m in msgs)


def test_market_closed_defers_without_error(tmp_path: Path):
    mt5 = FakeMT5()
    mt5.market_closed = True
    pos = mt5.add_position("ASMLHolding", 570052, is_buy=True, entry=1200.0, sl=0.0)
    bot, msgs = make_bot(tmp_path, mt5)
    bot.step()
    assert pos.sl == 0.0  # deferred, not an error - will retry once the market reopens
    assert not any("ADOPTED" in m for m in msgs)


def test_existing_stop_is_left_alone_and_not_readopted(tmp_path: Path):
    mt5 = FakeMT5()
    pos = mt5.add_position("ASMLHolding", 570052, is_buy=True, entry=1200.0, sl=1100.0)
    bot, msgs = make_bot(tmp_path, mt5)
    bot.step()
    assert pos.sl == 1100.0  # not overwritten - it already had a stop
    assert not any("ADOPTED" in m for m in msgs)


def test_adoption_only_happens_once(tmp_path: Path):
    mt5 = FakeMT5()
    pos = mt5.add_position("Nvidia", 570050, is_buy=True, entry=100.0, sl=0.0)
    bot, msgs = make_bot(tmp_path, mt5)
    bot.step()
    adopted_after_first = [m for m in msgs if "ADOPTED" in m]
    assert len(adopted_after_first) == 1
    mt5.prices["Nvidia"] = pos.sl + 0.5  # price barely moves, well short of the next ratchet tier
    bot.step()
    assert len([m for m in msgs if "ADOPTED" in m]) == 1  # no second adoption


def test_ratchet_takes_over_after_adoption(tmp_path: Path):
    """Once adopted, a big favorable move should ratchet the stop up, same as any bot's own trade."""
    mt5 = FakeMT5()
    pos = mt5.add_position("Nvidia", 570050, is_buy=True, entry=100.0, sl=0.0)
    bot, _ = make_bot(tmp_path, mt5)
    bot.step()  # adopts: sl -> 92.0, risk distance 8.0
    mt5.prices["Nvidia"] = 100.0 + 1.5 * 8.0 + 0.01  # past the 1.5R checkpoint
    bot.step()
    assert pos.sl > 92.0  # ratcheted up toward 1.2R, not left at the original -1R stop
    assert pos.volume < 1.0  # 25% partial closed at the checkpoint


def test_kill_file_pauses_everything(tmp_path: Path):
    mt5 = FakeMT5()
    pos = mt5.add_position("Nvidia", 570050, is_buy=True, entry=100.0, sl=0.0)
    bot, msgs = make_bot(tmp_path, mt5)
    bot.config.kill_file.parent.mkdir(parents=True, exist_ok=True)
    bot.config.kill_file.write_text("paused")
    bot.step()
    assert pos.sl == 0.0
    assert mt5.sent == []
    assert msgs == []
