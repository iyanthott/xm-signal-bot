"""Fleet-wide TP/SL ratchet ladder (Adrian's rule, applies to every live bot, including Jay's
Goldmine - confirmed against his spreadsheet 2026-12-09, including the "My Note" correction that
the trade keeps running - there is no final take-profit cap - as long as price keeps favoring it).

R = a trade's own risk distance (entry price to its initial stop-loss), the same convention used
throughout research/strategy_lab.py and the bots.

Checkpoints climb geometrically from entry, each one 1.5x the R-multiple of the one before it:
    checkpoint 1 = 1.5R, checkpoint 2 = 2.25R, checkpoint 3 = 3.375R, checkpoint 4 = 5.0625R, ...
Reaching a checkpoint ratchets the stop up to 80% of THAT checkpoint's own R-multiple (never a
different tier's - that is the only reading of the numbers that is always broker-valid, since the
new stop is always below the price that just triggered it for a BUY, above it for a SELL):
    checkpoint 1 (1.5R)  -> stop to 1.2R
    checkpoint 2 (2.25R) -> stop to 1.8R
    checkpoint 3 (3.375R)-> stop to 2.7R
    checkpoint 4 (5.0625R) -> stop to 4.05R
    ... and so on, unbounded.

Only the first 3 checkpoints take a partial close (25% of the ORIGINAL position size each, 75%
total) - the remaining 25% is a runner with no further scheduled profit-take. Checkpoint 4 onward
just keeps dragging the stop up behind it, forever, until price reverses enough to hit the current
stop. There is no hard final exit: the trade "continues until the SL is reached" (Adrian's note).
"""
from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any

TIER_GROWTH = 1.5  # each checkpoint's R-multiple = the previous one's x1.5
SL_FACTOR = 0.8  # the stop ratchets to 80% of the checkpoint's own R-multiple
INITIAL_SL_R = -0.5  # tier 0 (entry): a 0.5R loss, before any checkpoint is reached
PARTIAL_CLOSE_TIERS = (1, 2, 3)  # only these checkpoints take a partial close
PARTIAL_CLOSE_FRACTION = 0.25  # of the ORIGINAL position size, each time
MAX_TIER = 60  # safety cap only - 1.5**60 R is never reachable in practice


@dataclass
class RatchetState:
    tier: int
    risk_distance: float  # entry-to-initial-stop distance, always > 0
    is_buy: bool
    entry: float


def tier_trigger_r(tier: int) -> float:
    """R-multiple that arms this tier (tier 0 is the starting state; it has no trigger)."""
    return TIER_GROWTH**tier


def tier_sl_r(tier: int) -> float:
    return INITIAL_SL_R if tier <= 0 else SL_FACTOR * tier_trigger_r(tier)


def profit_r(state: RatchetState, price: float) -> float:
    diff = (price - state.entry) if state.is_buy else (state.entry - price)
    return diff / state.risk_distance


def advance_tier(tier: int, r: float) -> int:
    """Highest tier whose trigger `r` has reached; never moves backward."""
    new_tier = tier
    while new_tier < MAX_TIER and r >= tier_trigger_r(new_tier + 1):
        new_tier += 1
    return new_tier


def sl_price(state: RatchetState, tier: int) -> float:
    r = tier_sl_r(tier)
    return state.entry + r * state.risk_distance if state.is_buy else state.entry - r * state.risk_distance


def manage_open_trades(
    trader: Any,
    open_trades: Iterable[Any],
    tick: Any,
    state: dict[str, dict[str, Any]],
    notify: Callable[[str], bool],
    tag: str = "",
) -> None:
    """Call every poll (independent of any bot's own entry/exit cadence) for the trades it
    currently has open. As price earns each checkpoint: takes the scheduled partial close (25% of
    the original size, checkpoints 1-3 only) and ratchets the stop up to 80% of that checkpoint's
    own R-multiple. There is no final take-profit - the runner (the last 25%, once checkpoints
    1-3 have all fired) just keeps trailing indefinitely until the broker-side stop is hit.

    `state` is a plain JSON-serialisable dict the caller persists, keyed by str(ticket) - this
    function only mutates it in place; the caller still has to write it to disk. A trade with no
    stop loss set (risk distance 0) is left alone: there is no R to measure the ladder against.
    A caller may pre-seed `state[ticket]` with its own extra fields (e.g. to track something of
    its own per trade) before this ever sees it; only "tier" marks ratchet state as initialized,
    so those extra fields are left untouched.
    """
    live = set()
    for t in open_trades:
        ticket = str(t.ticket)
        live.add(ticket)
        entry = state.get(ticket)
        if "tier" not in (entry or {}):
            risk = abs(t.entry - t.sl)
            if risk <= 0:
                continue  # no stop to measure R against; nothing to seed, leave `state` as the caller had it
            entry = entry or {}
            entry.update(
                {
                    "tier": 0,
                    "risk": risk,
                    "is_buy": t.direction == "BUY",
                    "entry_price": t.entry,
                    "original_volume": t.volume,
                    "partials_done": [],
                }
            )
            state[ticket] = entry
        rs = RatchetState(
            tier=entry["tier"],
            risk_distance=entry["risk"],
            is_buy=entry["is_buy"],
            entry=entry["entry_price"],
        )
        price = float(tick.bid if rs.is_buy else tick.ask)
        r = profit_r(rs, price)
        new_tier = advance_tier(rs.tier, r)

        # Independent of whether the tier is advancing THIS poll, retry any partial close for a
        # level price has already reached but that has not yet gone through (e.g. a prior broker
        # rejection) - otherwise a one-time failure here would never be retried once `tier` no
        # longer "advances" past it on later polls.
        partial_volume = entry["original_volume"] * PARTIAL_CLOSE_FRACTION
        for level in PARTIAL_CLOSE_TIERS:
            if level <= new_tier and level not in entry["partials_done"]:
                if trader.partial_close(t.ticket, partial_volume, f"RATCHET_T{level}"):
                    entry["partials_done"].append(level)

        if new_tier > rs.tier:
            new_sl = sl_price(rs, new_tier)
            if trader.modify_stop_loss(t.ticket, new_sl):
                entry["tier"] = new_tier
                notify(
                    f"{tag} RATCHET {t.symbol} ticket {t.ticket}: tier {rs.tier}->{new_tier}, "
                    f"stop moved to {new_sl:.2f} ({tier_sl_r(new_tier):+.2f}R)"
                )
    for ticket in list(state):
        if ticket not in live:
            del state[ticket]
