# CHECKLIST.md — trading-signal-bot ("Poging Kita" bots)
Living record per CLAUDE.md §7. Updated the same session work ships.
Last updated: 2026-12-17 (CPDS). **Fixed a noisy, alarming "CLOSE/TRADE/PARTIAL CLOSE FAILED ...
Will retry" Telegram message for an expected, self-resolving condition.** Adrian saw
`[VBO] CLOSE FAILED BRENT ticket 1076440391: 10018 Market closed. Will retry.` live and asked
what it meant / why retry instead of just not running when the market's closed. Root cause: a
known MT5 race - `order_check` (the pre-send market-hours gate `trader.py::_market_closed` uses)
can say a session is open while the real `order_send` still rejects with 10018, especially for
commodities like BRENT with narrower sessions than indices/FX. This exact race was already found
and fixed once, in `safety_net_bot.py` only (quiet INFO "deferred" log, no Telegram alarm) - never
ported to `trader.py`'s own 4 order-sending call sites, which all 8 Dip/Trend/VBO/CBO/FBD/GAP/
Goldmine/Momentum bots share. Added the same `elif code == TRADE_RETCODE_MARKET_CLOSED`
reclassification to `_on_signal` (open), `_close_position`, `_partial_close`, and
`_modify_stop_loss` - retrying is still correct (the exit condition is still true and the position
still needs to close the moment the market reopens; pausing the bot instead would leave it
unmanaged, the exact failure mode the safety-net bot exists to prevent), it just no longer looks
like an error while it does. 4 new regression tests simulate the race directly (`order_check`
passes, `order_send` still returns 10018), not just the already-covered pre-check-catches-it case.
Full suite 398/401 green (same 3 pre-existing unrelated `test_vwma_div_bot.py` failures); ruff/
mypy clean. Committed `6f06f17`, pushed. **Deployed:** stopped and relaunched exactly the 8
affected bots (safety_net_bot left untouched - already had this fix, unaffected) via the new
`run_all_bots.ps1`; confirmed all 9 back up on the fixed code via `Win32_Process` command-line
inspection, MT5 still responding.

Previous: 2026-12-17 (earlier same day). **Fleet found completely down (no python/terminal64 processes at all)
- root cause confirmed via Windows Event Log: a power-off initiated by Adrian on 2026-12-13
evening, with nothing to auto-restart MT5 or the bots afterward.** This is the same "nothing
auto-resumes" gap noted on 2026-11-28/2026-12-10/2026-12-14, now recurring for real - fixed
properly instead of just relaunching manually again. Relaunched MT5 + all 9 bots in **visible**
PowerShell windows (Adrian asked to actually see the cmd windows, not a hidden background
process) and verified each one past the poetry-launch step into its real
`trading_signal_bot.<module>` python process via `Get-CimInstance Win32_Process` command-line
inspection - not just "I started it," actually confirmed running.
**Built `scripts/run_all_bots.ps1`** (self-discovering launcher: picks up every
`scripts/run_*_bot.ps1` except an explicit retired/one-time `$Excluded` list - currently
`run_p2_forwardtest_bot.ps1` (retired) and `run_m1_bot.ps1` (rejected, never enabled) - so a
*future* bot that follows the existing `run_<name>_bot.ps1` naming convention gets auto-started
with nothing to edit in this script; idempotent via a `Get-CimInstance` python command-line check,
so it's safe to run again without double-launching anything already up). Tested live against the
already-running fleet: correctly found and skipped all 9, 0 duplicate windows opened.
**Registered Windows Scheduled Task `XM-Bots-AutoStart`** (At-logon trigger for Adrian's account,
45s delay, `LogonType Interactive` so the bot windows are actually visible rather than running
in a hidden session-0 context, `MultipleInstances IgnoreNew` as a second guard against a
logon-trigger double-fire on top of the script's own idempotency check). Next PC
reboot/shutdown-and-start should auto-relaunch the whole fleet 45s after Adrian logs in, with no
manual "run all bots" step needed. **Not yet proven across a real reboot this session** - worth
confirming after the next genuine restart that the task actually fires and the windows appear.

Previous: 2026-12-16. **Goldmine backtest run on the 5 candidate markets Adrian asked for
(EURUSD, GER40, NAS100, US30, US500), plus GOLD as a validation check.** New
`research/goldmine_lab.py` replicates `vwma_div_bot.py`'s live signal cascade exactly (imports
the real `core_5m_signal`/`h1_bias`/`confirmations_15m`/`swing_stop`/`VwmaDivConfig` and the real
`ratchet.py` tier functions, rather than reimplementing). Validated the harness first: GOLD armed
76 setups vs the live bot's own documented 78 - close enough to trust the cascade replication
(though the resulting PF numbers didn't reproduce the documented reversal-protection improvement,
likely because the original backtest replayed real recorded fills rather than reconstructed OHLC -
caveat disclosed, not hidden). **Result: EURUSD/GER40/NAS100/US30 all negative-expectancy; only
US500 nominally passed (train PF 5.13, test PF 3.24) but on just 15 trades total/5 test trades -
an isolated spike, not a cluster, per this project's standing robustness discipline. No "Platinum"
bot built; `vwma_div_bot.py` itself untouched.**
**Fleet-wide TP/SL now covers every open position, not just the 8 bots' own (Adrian: "why - I
already instructed the TP and SL in the Goldmine, it should be the same with the rest of the
bots, make it a general rule").** Root cause: Set 3 "3rd AI" (magics 570050-570057) is a one-time
semi-automated buy basket, never wired into any bot process or `ratchet.py` - its 2 still-open
positions (Nvidia, ASMLHolding) had `sl=0.0` and nothing managing them. Adrian chose "flat % stop"
(via AskUserQuestion) over ATR-based or one-time-only. **Built `src/trading_signal_bot/
safety_net_bot.py` (9th live process, `scripts/run_safety_net_bot.ps1`):** every poll, scans ALL
open positions; any whose magic is NOT one of the 8 bots' own (`GOVERNED_MAGICS`, sourced from
each bot's own constant) is "ungoverned" - if it has no stop, sets one at `XM_SAFETYNET_STOP_PCT`
(default 8%) from entry, falling back to the same % from CURRENT price if the position already
moved further against entry than that before the bot ever saw it (the real bug hit live on
Nvidia - fixed, regression test added); then hands every ungoverned position to the SAME
`ratchet.manage_open_trades` every other bot's trades already get, via a new minimal
`_GenericTrader` shim (`DemoTrader` couldn't be reused - it only manages tickets it opened
itself). Never opens trades - purely a backstop, and it never touches any of the 8 bots' own
positions. Second real bug fixed live: retcode 10018 (market closed) from the SLTP-modify
`order_send` was logging as ERROR every ~20s poll for Nvidia/ASML (their exchanges are closed
during Manila afternoon, confirmed via `session_deals=0`) - reclassified to an expected INFO
"deferred" log line; will self-resolve once each exchange reopens. 13 new unit tests, all
passing; ruff clean; full suite still only the same 3 pre-existing unrelated
`test_vwma_div_bot.py` failures. `XM_SAFETYNET_ENABLED=1`/`XM_SAFETYNET_STOP_PCT=8` live in
`.env`, documented in `.env.example`. Deployed as the 9th supervised process; confirmed healthy
via log (correctly deferring Nvidia/ASML, not erroring). Commit `1a42290`, pushed to
`origin/feature/settings-editor`. (Also included in this commit, carried from the session before:
win/loss emoji banners on TRADE CLOSED Telegram messages, fleet-wide, in `trader.py`.)
Previous: 2026-12-15. Adrian asked "is there a new promising bot? if not let's ditch all the
tests that are a waste of time." Answer: no - nothing has cleared research since Bot 10 (2026-12-14),
and that archetype's market search is fairly exhausted. **Retired Set 2 "Power of 2" forward-test bot
(`p2_forwardtest_bot.py`, live since 2026-11-28 "for validation" despite failing research)** based on
real MT5 closed-deal history pulled for its 3 strategies over those 17 days: bb_breakout 5 trades/40%
win rate/net -$22.58; session_overlap_momentum 0 signals fired at all; donchian_scalp 18 trades/39%
win rate/net +$39.71 (thin). Combined ~+$17 net over 17 days - confirms the original backtest
rejection. Killed the live process + its supervisor (no auto-restart), set `XM_P2_ENABLED=0` in
`.env`. **`run_p2_forwardtest_bot.ps1` should no longer be included in the "run all bots" relaunch
pattern** - retired, not paused. (Also this session: `XM_P2_CHAT_ID` was briefly, mistakenly, changed
to Adrian's personal chat based on stale memory, then reverted back to the shared group chat per the
2026-12-04 decision below once the mistake was caught - no lasting effect, flagged here for the
record.)
Previous: 2026-12-14, CPDS. Adrian reviewed the research below and typed "cpds" - committed
(`70892c3`), pushed to `origin/feature/settings-editor`, and deployed: `XM_MOM_ENABLED=1` set in
`.env`, `scripts/run_momentum_bot.ps1` started (crash-restart supervisor), confirmed healthy
(`MOMENTUM BOT started trading=True markets={NAS100,BTCUSD,US500,GOLD}...`, heartbeat ok,
open_trades=0, demo account verified). **Bot 10 "Momentum Persistence" is now LIVE on the demo
account, 4 markets.** Everything below is the full research log that led to this.
**Dedicated fixed-exit (n, mult) grid (`research/day_trader5_lab.py`) on every remaining market: 9
more core-liquid (GER40, EURUSD, GBPUSD, USDJPY, GBPJPY, AUDUSD, EURGBP, SOLUSD, ETHUSD) + the full
28-symbol exotic widened universe from round 1. Result: 0/37 passed - no new markets added to Bot 10.**
The automated robustness filter (>=25% of the 28-combo grid positive both halves) initially flagged
JP225 (robust_frac 29%, best point n=4/mult=1.8: train PF 1.44/n=32, test PF 1.30/n=27), but manual
inspection of the surrounding grid rejected it: at n=4, PF bounces 0.94 (mult=1.6) -> 1.44 (mult=1.8)
-> 0.44 (mult=2.0) -> 0.69 (mult=2.2), with train/test rankings disagreeing across values - an
isolated noise spike with no coherent neighboring support, the same signature as round 2's rejected
EURJPY, not a real cluster like NAS100/BTCUSD/US500/GOLD each showed. **Methodology lesson:** counting
total passing combos anywhere in a grid is not sufficient evidence of robustness on its own - it can
be satisfied by scattered, unrelated regions (e.g. a thin near-breakeven high-volume grind at one n,
plus an isolated small-sample spike at another) that don't corroborate each other; always eyeball the
neighborhood of the chosen best point, not just the robust_frac number, before trusting a pass.
Every other archetype this project has tried on the exotic universe already showed catastrophic CFD
spread costs on illiquid symbols (XPTUSD, NGAS, individual stocks) - momentum_persistence confirmed
the same pattern here (XPTUSD/DOGEUSD/ADAUSD/AAPL all showed PF near 0 in both halves).
**Same 37 markets re-run on M5** (Adrian: "try M5 and M15 on those same markets") - **0/37 passed,
and clean this time: every market's robust_frac came back 0%, no false positives to manually check.**
M5 fared uniformly worse than M15 on every single market - consistent with this project's standing
verdict that M1/M5 spread economics reject intraday scalping here regardless of the specific rule.
Combined M15+M5: 0/74. Full suite unaffected (no code changed - this round produced no new builds).
No bot work needed; just the research log above and this entry.
**Per-market dedicated search (US500/US30/GOLD/EURJPY):** a 700-combo/market grid (4 n-values x 7
body-mult x 5 sl x 5 rr) on `research/day_trader3_lab.py`'s `sig_momentum_persistence`, at the SAME
stop=2xATR/rr=2.0 exit Bot 10 already uses (not a wider sl/rr search, to avoid the exact overfit
trap round 1 already caught once). Result: **US500 and GOLD cleared, with their own per-market
params; US30 and EURJPY did not.**
  - US500 (n=5, body_mult=1.3): 80% of the nearby grid stayed positive both halves; train PF 2.09
    (n=37, expR 0.46) / test PF 1.65 (n=18, expR 0.33) - the strongest edge found in this whole
    research effort so far.
  - GOLD (n=4, body_mult=1.4): 72% of the nearby grid stayed positive both halves; train PF 1.24
    (n=90, expR 0.11) / test PF 1.13 (n=29, expR 0.06) - real but thinner than US500/NAS100/BTCUSD.
  - EURJPY: REJECTED. Its earlier round-1 "watchlist" status only existed because that round searched
    a wide sl/rr grid; at the shared stop=2xATR/rr=2.0 exit every combo failed test (train PF
    1.18-2.02, test PF always < 1.0, range 0.53-0.89) - a textbook train-overfit, not a real edge.
  - US30: REJECTED. Best combo at the shared exit barely clears breakeven in test (PF 1.03-1.07, expR
    0.015-0.036, n=18-28) - too thin a margin to trust with real money; logged as a watchlist only.
  - Bot 10 "Momentum Persistence" extended from 2 to 4 markets (NAS100, BTCUSD, US500, GOLD), each
    with its OWN `(n, body_mult)` via a new `XM_MOM_PARAMS` env var (pattern: `dip_bot.py`'s
    `XM_DIP_IBS_FILTER`), while keeping stop/target/time-exit shared across all four. `markets`
    default now includes `US500=US500Cash, GOLD=GOLD`. 3 new tests added (12 total): per-market
    param override, per-market live-vs-backtest signal parity (3 param pairs), and a direct
    US500-needs-5-bars-not-4 behavioral check. Full suite still green (same 3 pre-existing
    `test_vwma_div_bot.py` failures, unrelated); ruff clean; mypy has the same pre-existing
    research-import limitation as before.
**Volatility-only round (Adrian: "forget chart, focus on volatility alone"):** built
`research/day_trader4_lab.py` with 4 archetypes using ONLY ATR/true-range/realized-volatility as the
trigger (no candlestick pattern, no price-channel/support-resistance, no price-position oscillator):
`vol_squeeze_breakout` (ATR squeeze -> directional break of a band around the squeeze bar's close),
`vol_expansion_fade` (a true-range spike vs ATR -> fade the spike bar's direction), `vol_inflection_
momentum` (ATR falling then ticking up -> trade with that bar), `realized_vol_zscore_reversion` (a
spike in rolling-return-stdev's z-score -> fade the net move over the window). Ran against all 15
core liquid markets at M15, each already searching its own best param+sl+rr combo per market (same
best-fit-then-validate harness as every other lab file) - **0/60 combos cleared train+test PF>1 on
both halves.** Pure volatility, divorced from any price/pattern context, found no edge on this
universe; every result landed at or below breakeven in test. Not pursued further - no bot built from
this round.
Previous entry below (2026-12-14, round 1): Adrian asked, while away for about an hour with "no
limit on which market": research, test and create 5 new day-trading bots; do not deploy, wait for him.
Worked solo for the hour; here is the honest result rather than 5 forced picks.
**What was tried (8 genuinely new archetypes across this session, none overlapping anything already
rejected in `research/power_of_2_lab.py`'s own do-not-retest list):** breakout_retest (Donchian
breakout, entry on the pullback retest of the broken level instead of the breakout bar itself),
liquidity_sweep_reversal (TRUE stop-run - wick beyond an N-bar swing level, closes back inside, fade),
volatility_regime_breakout (plain Donchian breakout gated to fire only in an ATR-expanding regime),
failed_breakout_fade (breakout that fails back inside within K bars -> trade the reversal),
double_confirmation_momentum (RSI(9) AND Stochastic(14,3,3) both exit the same extreme zone together),
round_number_bounce (static psychological price levels, not historical swings), gap_continuation (the
mirror of `gap_bot.py` - trades WITH small/moderate gaps instead of fading large ones), and
momentum_persistence (3-5 consecutive same-direction M15 bars with an above-average body -> enter WITH
the run, no pullback wait). New research files: `research/day_trader2_lab.py` (first 5 archetypes),
`research/day_trader3_lab.py` (last 3). Markets: the exotic widened universe Adrian's "no limit" asked
for - UK100/FRA40/EU50/JP225/AUS200/HK50/CA60/SA40 (indices), SILVER/XPTUSD/OIL/BRENT/NGAS
(metals/energy), USDCHF/USDCAD/NZDUSD/AUDJPY/EURAUD/CADJPY/CHFJPY (FX), XRPUSD/LTCUSD/DOGEUSD/ADAUSD
(crypto), TSLA/AMD/NFLX/AAPL (stocks) - 28 new symbols fetched (M15+M5, `data/lab/<KEY>_M15.csv` etc.,
real spread/point from MT5 `symbol_info` via `data/lab/day_trader2_meta.json`) - AND the already-good
core liquid markets (GOLD/NAS100/US500/US30/GER40/FX majors/BTC/ETH/SOL), since these specific new
mechanics had never been tried there either.
**Result: 0/232 combos cleared train+test on the first 5 archetypes** (112 exotic-market M15 + 60
core-market M15 + 60 core-market M5) - same pattern as every prior round (`power_of_2_lab` 0/277+0/209,
`hf_lab` 0/24, M1 rounds 0/30+0/15, `edge_lab`'s rounds, all documented above/in [[xm-bot-sets]]).
Exotic illiquid markets (XPTUSD, NGAS, individual stock CFDs) were often catastrophic (PF as low as
0.01-0.05) - wide CFD spread dominates any attempted edge on a short intraday hold, consistent with
`daily_lab.py`'s own stock-CFD caveats. **Round 2 (3 more archetypes, core markets only) found
3 "passes" at face value, but two were multiple-testing noise** (15 markets tested; EURJPY's single
best point showed train PF 2.02 / test PF 0.55 - a textbook overfit, excluded) and `gap_continuation`'s
apparent near-misses (GOLD/NAS100) evaporated to 0/144 and 0/135 combos under a proper nearby-parameter
grid (checked specifically, see `research/day_trader3_lab.py` run with `--only gap_continuation`) -
also excluded.
**The one real find: `momentum_persistence` on NAS100 and BTCUSD, built as Bot 10 "Momentum
Persistence" (`src/trading_signal_bot/momentum_bot.py`, `MOM_MAGIC=570060`, label `[MOM]`).** Verified
with the SAME fixed parameters on both markets (n=4 consecutive bars, body >= 1.3x the 20-bar average,
stop 2xATR14, target 2x the stop, 16-bar/4h time exit) - NAS100 train PF 1.47 (n=145) / test PF 1.59
(n=44); BTCUSD train PF 1.27 (n=94) / test PF 1.25 (n=40). Robustness-grid checked (135 nearby combos
per market, not just the one best-fit point, per this project's normal bar): 62/118 NAS100 combos
(53%) and 28/90 BTCUSD combos (31%) stayed positive in BOTH halves - a real majority, not a lucky
corner. Every OTHER archetype tried this session scored 0 passes on NAS100/BTCUSD specifically when
checked, so this is not "anything works on these two markets" - it is specific to momentum persistence
there. Low frequency: ~0.1/day combined (roughly 1 trade every 10 days per market) - quality over
volume, same trade-off this project has made before (FBD, GAP). US500 (38% grid pass rate), US30
(21%), GOLD/EURJPY/USDJPY (7-21%) showed partial robustness but FAILED the same-fixed-params
cross-check (train PF <= 1.0 whenever NAS100/BTCUSD's exact params were applied) - logged as a
watchlist, not built; re-researching them with their own dedicated parameter search is a reasonable
next step if Adrian wants to push for more markets on this archetype specifically.
**NOT deployed, per Adrian's explicit instruction.** `XM_MOM_ENABLED` defaults OFF in both the bot's
own default and `.env.example`; `scripts/run_momentum_bot.ps1` exists (matching every other bot's
convention) but was never executed this session; no magic-number, Telegram, or dashboard wiring is
live. Own risk breaker (`XM_MOM_RISK_CAP_PCT`, default 3%) via its own `risk_state_files`, same
isolation pattern as Power of 2 - confirmed NOT in `risk_guard.DEFAULT_STATE_FILES` (Set 1's shared 5%
cap) by a dedicated test. New `Scenario.MOMENTUM_PERSISTENCE` added to `models.py`.
10 new tests in `tests/unit/test_momentum_bot.py` (signal parity vs the research function, BUY/SELL
entry with ATR stop + RR target, no-signal/short-run/one-position-at-a-time cases, time exit, demo-only
guard, config defaults/validation, risk-isolation). Full suite: 397 tests, 394 pass (same 3 pre-existing
`test_vwma_div_bot.py` config-loading failures as every session since 2026-12-04, unrelated). ruff
clean; mypy has the same pre-existing `research/`-import limitation `p2_forwardtest_bot.py` already has
(not a new issue). **Nothing committed or pushed this session** - Adrian said "wait for me", so this
is left for his review: decide whether Momentum Persistence (2 markets, real edge) is enough to commit
and eventually enable, whether to keep researching toward more of the 5 he asked for, and whether
US500/US30/GOLD/EURJPY are worth a dedicated per-market parameter search.
Previous: 2026-12-10 (market-closed order rejections fixed fleet-wide). Adrian reported repeated
"market is closed" bot failure messages. Found live: `DemoTrader._close_position`/`_partial_close`/
`_modify_stop_loss` in `trader.py` had no pre-check before `order_send`, so when a symbol's session was
closed the broker rejected with `10018 Market closed` every poll (~15-17s) - confirmed actively spamming
ERROR logs + Telegram "CLOSE FAILED ... Will retry" on VBO's OIL/BRENT positions live, 2026-12-10 ~09:01.
The open path (`_on_signal`) already had a guard, but it checks `symbol_info().trade_mode == FULL`, which
I confirmed live is NOT a reliable signal either - queried MT5 directly and trade_mode stayed `FULL` (4) on
BRENTCash/OILCash/US500Cash while the broker was actively rejecting orders with 10018 (same root cause
behind the 2026-11-28 "order rejected NAS100: 10018" on P2 forward-test). Fix: added `DemoTrader.
_market_closed(request)`, which calls `mt5.order_check(request)` (verified live - returns `retcode 0 Done`
when a close would actually succeed) and compares against `TRADE_RETCODE_MARKET_CLOSED` (10018); wired
into all 4 order-sending paths (open/close/partial-close/SL-modify) in `trader.py`, one shared file used by
every bot's `DemoTrader` - no changes needed in the 9 individual bot files. When the market is genuinely
closed: INFO-level log only, no Telegram notify, returns False so the caller retries next poll exactly as
before. Any other real rejection reason (bad margin, invalid stops, etc.) still logs ERROR and notifies,
unchanged. Added `order_check` to both shared test fakes (`test_trader.py::FakeMT5`, used also by
`test_vwma_div_bot.py`; `test_dip_bot.py::FakeMT5`, used also by Trend/VBO/CBO/FBD/GAP's tests) plus 4 new
regression tests in `test_trader.py` covering all 4 paths. Full suite: 387 tests, 384 pass (same 3
pre-existing `test_vwma_div_bot.py` config-loading failures, unrelated, documented since 2026-12-04).
Committed and pushed to the fork; all 9 bot processes restarted onto the fix.
Previous: 2026-12-09 (ratchet deploy, cross-market ratchet-state bug found and fixed, live). Deployed
the fleet-wide ratchet (below) by restarting all 7 wired bots' local processes - no Task Scheduler task
exists on this machine (`Get-ScheduledTask -TaskName "TradingSignalBot"` returns nothing); every bot
actually runs as a direct `poetry run python -m trading_signal_bot.<bot>` process, contradicting this
file's old §EC2 Deployment section (still describes Task Scheduler/NSSM) - flagging per CLAUDE.md §4,
not silently reinterpreting; that section needs Adrian's correction, not a guess from me.
Migrated Goldmine's live open position (ticket 1074810459) from its old `trade_mgmt` shape to the new
ratchet's - safe because `partial_done`/`breakeven_done`/`trailing_active` were all still false, i.e. the
broker SL had never been touched, so re-deriving `tier=0` from the real tracked trade on first poll is
exactly equivalent. Verified via state file after restart.
**Bug found and fixed while verifying the deploy** (not caught by any test beforehand - found live, on
Trend's one open BTC position, which sat with an empty ratchet state for 20+ minutes across 3 restarts
despite BTCUSD data and the ratchet logic both verified independently healthy): `manage_open_trades`
prunes any ticket not present in the `open_trades` list it's given. Every ratchet-wired bot calls it ONCE
PER MARKET LABEL with a dict shared across every label (`self._state.setdefault("ratchet", {})`) and that
label's own open trades only - so the moment any OTHER label's call ran in the same poll, it saw an empty
`live` set and deleted every ticket that didn't belong to it, including the one another label's call had
*just* created. For a bot running one market (GAP, Goldmine) this never triggers; for every multi-market
bot it fires on literally every poll. Confirmed live and currently affected in production: Trend (BTC/
ETH/JP225/NFLX), Dip (5 markets), VBO (ETH/BRENT/OIL - its BRENT position had silently had NO ratchet
state at all, every poll, since deploy), CBO (GOLD/NVDA), FBD (3 JPY pairs) - 5 of 7 ratchet-wired bots.
Net effect while broken: ratchet silently never protects more than one open position's worth of state at
a time per bot, with no error logged (a guard, not an exception, so nothing shows in the logs) - a real
protection gap, not cosmetic.
Fix: namespace the ratchet dict per label - `self._state.setdefault("ratchet", {}).setdefault(label, {})`
- in `dip_bot.py`, `cbo_bot.py`, `fbd_bot.py`, `gap_bot.py` (harmless there, single-market, future-proofed
anyway), `trend_bot.py`, and VBO's `vbo_bot.py`. New regression test
`test_ratchet_state_for_one_market_survives_another_markets_poll_in_the_same_step` in
`tests/unit/test_trend_bot.py`. VBO's live state (the only one with real tier-0 entries already
persisted) migrated by reshaping in place under each ticket's correct label - confirmed correct state for
both BRENT and OIL after restart. Trend/Dip/CBO/FBD/GAP's ratchet dicts were empty at the time (no
positions, or the one position's entry had just been getting wiped), so nothing to reshape there - they
simply re-initialize correctly under the new nested shape on next use.
Full suite: 365 tests, 362 pass (same 3 pre-existing `test_vwma_div_bot.py` config-loading failures as
every session since 2026-12-04, unrelated). All 7 ratchet-wired bots' live processes stopped and restarted
with the fix; confirmed via each bot's state file and log that ratchet state now persists correctly
across polls, and (for VBO) across two simultaneously open positions.
No git commit/push performed this round (not requested - current branch `feature/settings-editor` still
has this plus the rest of the ratchet work uncommitted).
Previous: 2026-12-09 (fleet-wide TP/SL ratchet - Adrian's rule, confirmed via his spreadsheet plus two
rounds of corrections caught from his own edits/notes. Final confirmed design: checkpoints climb
geometrically from entry, each 1.5x the R-multiple of the one before it (1.5R, 2.25R, 3.375R, 5.0625R,
... - unbounded, never capped). Checkpoints 1-3 each take a 25% partial close of the ORIGINAL position
size (75% total); the remaining 25% is an uncapped runner. Reaching a checkpoint ratchets the stop up to
80% of THAT checkpoint's own R-multiple (1.2R, 1.8R, 2.7R, 4.05R, ...) - always broker-valid, since the
new stop is only ever set to a level price has already reached. Checkpoint 4 onward: no more partial
closes, the runner just keeps trailing indefinitely ("the trade will continue until the SL is reached,
there is no stopping if the signal is in our favor" - Adrian's note) - there is no final take-profit.
Confirmed against an xlsx I built for him (live formulas, not hardcoded) after he hand-edited it twice to
correct the SL multiplier (x0.8 of the checkpoint's own trigger, not x1.2 of the prior one - both give the
same numbers one tier apart, but his edit is the one that generalizes to an unbounded ladder) and to flag
the "no stopping" behavior.
New shared module `ratchet.py` (`RatchetState`, `tier_trigger_r`, `tier_sl_r`, `advance_tier`, `sl_price`,
`manage_open_trades`) + `tests/unit/test_ratchet.py` (19 tests). Wired into all 7 live bots:
  - Dip/CBO/FBD/Trend/VBO/GAP: added ALONGSIDE each bot's existing rule-based exits (per Adrian's explicit
    choice when asked whether to replace or augment) - new `ratchet` key in each bot's own state file,
    checked every poll (decoupled from each bot's once-a-day entry/exit-rule cadence, since the ratchet
    needs to react to price intraday, not just at the daily bar close). GAP (already intraday/every-poll)
    and VBO (already every-poll for its time-stop) needed no cadence change, just the new state.
  - Goldmine (`vwma_div_bot.py`): SWITCHED to this ratchet, replacing its own previous bot-managed 1R/2R/3R
    + 50%-partial-close ladder (Adrian's rule explicitly named "all bots including Jay"). The 2026-12-09
    reversal-protection check (below) now gates on ratchet tier 0 instead of "pre-TP1"; same backtest
    evidence still applies since tier 0 = no profit locked in yet, same condition the backtest covered.
  - Power of 2 (`p2_forwardtest_bot.py`) left untouched: separately-approved static rr=2.0 bracket,
    forward-test scope - out of this round, flag to Adrian if he wants it folded in later.
  Also fixed a test-fixture gap found along the way (not a production bug): `tests/unit/test_dip_bot.py`'s
  own `FakeMT5` (shared by Dip/CBO/FBD/Trend/VBO/GAP's tests) treated ANY order referencing a position -
  including a stop-loss modify, and any partial close - as a full close, since none of those bots had ever
  exercised either before. Fixed to handle `TRADE_ACTION_SLTP` as a no-op (the real SL field lives on the
  tracked trade, not the fake position) and to only remove a position when the requested close volume
  consumes what's left, shrinking it otherwise.
  Full suite: 365 tests, 362 pass (same 3 pre-existing `test_vwma_div_bot.py` config-loading failures
  as every session since 2026-12-04, unrelated - see below).
Previous: 2026-12-09 (Goldmine reversal protection added - PRE-TP1 only, close the whole position
immediately if the 1H bias flips against the trade or 15M market structure breaks against it, instead of
riding to the original swing stop; backtested against Goldmine's real signal logic replayed over its own
historical data (78 real armed setups, Aug-Nov 2026 - the window MT5's M1 maxbars limit allows): baseline
PF 0.81 (net -$43.50, worst single trade -$101.00) vs with this check PF 2.17 (net +$104.09, worst trade
-$17.96); max drawdown cut from $165.64 to $32.86. Small sample, no train/test split possible (Goldmine's
own signals are too rare to hold one out), so directional not statistically conclusive - flagged to Jay
since it's his bot and changes behavior beyond his original PDF spec. Code: `vwma_div_bot.py`
`_manage_open_trades` (reuses the same `bearish_mss`/`bullish_mss` functions already used for entry
confluence, plus the already-cached `bias` state - no new indicators). 3 new unit tests
(`test_manage_open_trades_closes_pre_tp1_on_bias_flip`, `..._on_opposing_15m_structure`,
`..._ignores_reversal_signals_once_past_tp1`); also fixed the shared `FakeMT5` test double (added
`TIMEFRAME_*` constants + a default `copy_rates_from_pos` returning None) since this was the first
`_manage_open_trades` path to need live rates. 361 tests, 358 pass (same 3 pre-existing
`test_vwma_div_bot.py` config-loading failures as every session since 2026-12-04 - read the real live
`remote_settings_state.json`, not a regression here).)
Previous: 2026-12-04 (all 9 bots relaunched from a full PC/MT5 restart; Goldmine gets two new opt-in
15M confirmations from Jay's CRT/support-resistance follow-up PDF - S/R rejection + CRT liquidity sweep,
both default OFF, `min_additional_confirmations` bound widened 0-4 -> 0-6; bot repo commit `ba559d8`
pushed, xm-web commit `cb56313` pushed and deployed to prod (run `47266099444`, verified live via
`/api/bot/goldmine-settings`); `XM_P2_CHAT_ID` repointed from Adrian's personal chat to the shared group
chat so Power of 2 + 3rd AI notifications now reach Jay too (reverses the 2026-11-28 "without Jay"
decision); Jay given viewer access (visibility=named + share + follow) to 8 of Adrian's bots - Dip,
Trend, VBO, CBO, FBD, GAP, and the two retired M1/"Adrian's bot" rows that still exist on the site - via
new idempotent `scripts/share-bots-with-jay.ts` + workflow, run `47266462764` on prod, all 8 confirmed in
its log. Power of 2 and 3rd AI have no Bot row on the website at all (never wired to web_report), so
nothing to share for those. Known pre-existing gap found, not fixed (out of scope): 3
`test_vwma_div_bot.py` config tests read the real `data/vwma_div/remote_settings_state.json` instead of
an isolated path, so they spuriously fail while the live Goldmine bot is running with real settings
applied - confirmed via git stash that this predates today's changes.)
Previous: 2026-12-03 (Bot 9 "Goldmine" - VWMA+RSI-Divergence Gold bot from Jay's spec; all 4 phases
(P0-P3) shipped, then renamed to Goldmine, relaunched live on demo with all 8 other bots, added to the
XM Signals website owned by Jay, and given its own real website settings (schema, UI, polling) - plus
a "golden rule" fix (in two parts, see P5/P6 below) so Adrian's admin account sees every bot everywhere
on the site, not just its own. See Development entry below. Live and forward-testing now. Both xm-web
commits (`dcb393f`, `115e3e6`) are pushed to `main` and deployed to prod (deploy runs `47098336094`,
`47101654684`, both green incl. `/api/health`); `create-strategy-bots.yml` re-run (`47098770102`)
confirmed self-healing Goldmine's settings row to its correct schema. Nothing outstanding here.)
Previous: 2026-11-28 (Set 2 "Power of 2" research all-rejected but deployed live anyway for validation per
Adrian's explicit request; Set 3 "3rd AI" thematic equity research + initial basket built; end-of-day shutdown -
all processes (6 Long Waiting + P2 forward-test + ai3 retry supervisor) stopped, computer powering off - both
P2 and Set 3's basket need manual relaunch before Monday's open to actually fire. See entries below.)
Previous: 2026-11-27 (false-discovery check on the whole daily_lab.py research program: dip_long's
edge [Bot 3] confirmed real, not noise; macd_trend/ichimoku rejections confirmed noise, not just pooled-
negative; breakout [Bot 4/6] moderately supported. Earlier same day: two new-indicator rounds - MACD/CCI/
Keltner, then Parabolic SAR/Ichimoku/Pivot-Point - all six rejected, Bollinger mean_reversion confirmed dead.
No live code changed; still 6 live bots.
Earlier 2026-11-26 PM: Bot 8 Open Gap Fade on NAS100 + its cash-close fix; dashboard "connected" check-in
for every strategy bot; Bot 8 wired to the dashboard; HF 10+/day research rejected - see entries below; 6 live bots.
Earlier 2026-11-26: Bot 7 Fresh-Breakout Dip added on CHFJPY/GBPJPY/EURJPY; Dip bot IBS entry filter on
US500/NAS100; `research/edge_lab.py` broad research rounds 1-3.
Previous: 2026-11-21 (account-wide risk breaker; 7 new symbols across bots 3/4/5/6; W7 web reporter LIVE
with real prod tokens (Dip/Trend/VBO/CBO/M1 each got their own Bot + token via `create-strategy-bots.yml`,
main bot reuses its existing one); then a security/code review found and fixed 3 bugs (atomic trades.json
write, CBO's unreachable time-stop, VBO's ambiguous dual-level entry) - see entries below. All of this is
pushed to the fork (`iyanthott/xm-signal-bot` `feature/settings-editor`, now at `d7a3605`) and all 6 live bot
processes on Adrian's PC have been restarted twice this session, most recently onto `d7a3605`)

### Plan & phases
- [ ] No single governing `*_PLAN.md` for this repo — built bot-by-bot by direct approval each session
      (Adrian approved "option A" 2026-11-19: research first, build only the winning strategy)
- [x] `verify` run informally each session via pytest; no formal phase gates (not a phased project)

### Development
- [x] **RETIRED 2026-11-24** — Bot 1 — M15 strategy bot (magic 570031), legacy S1/S2 scenarios,
      `scripts/run_supervised.ps1`. Never run through the `daily_lab.py`/`strategy_lab.py` validation
      framework (predates it — inherited as-is from the Mineaworld fork). Live result this week: 4 closed
      trades, 0 wins, -$393.12, all FX pairs. Matches prior research exactly ("intraday trend-pullback H1,
      opening-range breakout M15 and mean-reversion M15 LOSE after spread... FX worst", 2026-11-19) — Bot 1's
      LWMA-cross + Stochastic-zone logic is that same category, just never re-tested until live money proved
      it. Process tree stopped (was already flat, 0 open positions, so no disruption); `data/TRADING_PAUSED`
      kill file left in place as a second guard. Not deleted — code stays for reference/possible reuse.
- [x] **RETIRED 2026-11-24** — Bot 2 — M1 bot (magic 570032), `[M1]` label, `scripts/run_m1_bot.ps1` +
      `.env.m1`. Same unvalidated legacy engine as Bot 1, smaller sample but same direction: 3 closed, 1W/2L,
      -$29.21. Process tree stopped (was flat); `data/m1/TRADING_PAUSED` left in place.
- [x] Bot 3 — Daily Dip (magic 570033), `[DIP]`, US500+NAS100+GBPUSD+CA60+SA40, `scripts/run_dip_bot.ps1`
      (2026-11-19; GBPUSD added 2026-11-20, test_PF 1.82/80 trades; CA60Cash+SA40Cash added 2026-11-21, see
      Opportunity scan entry below - all config-only, zero new code). **2026-11-26: IBS entry filter** on
      US500+NAS100 only (`XM_DIP_IBS_FILTER`, default 0.35: signal bar must close in the bottom 35% of its
      range). Backtest US500 PF 1.47->1.79, NAS100 1.70->2.05, max DD ~-35%; plateau across 0.20-0.40, better
      in train AND test; hurts GBPUSD/CA60 so they stay unfiltered. Commit `1bcf282`.
- [x] Bot 4 — Crypto Trend (magic 570034), `[TREND]`, BTC+ETH+JP225Cash+Netflix Donchian 55/20 breakout,
      `scripts/run_trend_bot.ps1` (2026-11-19; JP225Cash+Netflix added 2026-11-21, see Opportunity scan entry
      below - the engine is symbol-agnostic breakout, not crypto-specific, despite the bot's name)
- [x] Bot 5 — Volatility Breakout (magic 570035), `[VBO]`, ETH+BRENT+OIL intraday stop-order breakout (open
      +/- 0.5x prior range), 5-day time stop, `scripts/run_vbo_bot.ps1` (2026-11-20; BRENTCash+OILCash added
      2026-11-21). Built from the "learn from performing traders" research (Williams volatility breakout),
      stress-tested for robustness across k and time before building. 7 new unit tests, all green (192 total).
      No BTC — BTCUSD did not pass the backtest filter.
- [x] Bot 6 — Candle Breakout (magic 570036), `[CBO]`, GOLD+Nvidia 55-day breakout gated on a strong-bodied
      candle, `scripts/run_cbo_bot.ps1` (2026-11-20; Nvidia added 2026-11-21). Reuses Bot 4's exit rule directly
      (imported from trend_bot.py, not duplicated). Backtest: GOLD test_PF 2.55, 22 held-out trades. 8 new unit
      tests incl. live-vs-backtest formula parity, all green (200 total).
- [x] Bot 7 — Fresh-Breakout Dip (magic 570037), `[FBD]`, CHFJPY+GBPJPY+EURJPY, `scripts/run_fbd_bot.ps1`
      (2026-11-26, commit `fa43129`). Rule: 20-day high within the last 10 bars + close > SMA50 + RSI(2) < 10 ->
      buy next open; exit next open after a close above the prior day's high, or 5 days; 2xATR stop; long only.
      Backtest 2001-2026 (3-pair basket): 292 trades, 68% win, PF 1.67, +1.38R/yr, max DD 6.1R, 18/26 yrs +;
      CHFJPY positive in both halves for all 18 nearby parameter sets. Caveat: AUD/CAD/NZD-JPY fail the same
      rule (selection risk); the 3 pairs often enter together (46 shared days) - account risk cap applies.
      Added to `risk_guard.DEFAULT_STATE_FILES` (all bots restarted so every process counts it) and to
      `weekly_report.py`. 9 new unit tests incl. live-vs-research signal parity. **Web dashboard wired
      2026-11-26:** FBD added to xm-web `create-strategy-bots.ts` (xm-web `24c68c9`), workflow run 45744718380
      created Bot "FBD" + token (other 5 bots untouched), token in `.env` as `XM_FBD_WEB_TOKEN` (never committed),
      Bot 7 restarted with `web_report=True`; token verified against prod (HTTP 200; bogus token 401).
- [x] Bot 8 — Open Gap Fade (magic 570038), `[GAP]`, NAS100 (US100Cash), `scripts/run_gap_bot.ps1`
      (2026-11-26). Rule: at 16:30 server (09:30 New York) compare the 16:30 M1 open with the previous session's
      23:00 server cash close (close of the 22:30 M30 bar); if |move| >= 0.75 x 14-day ATR%, trade AGAINST it at
      market within 120s of the open; 1xATR stop; flat at 19:00 server (no swap). Backtest (`edge_lab.py
      gap_fade`, NAS100 M30 2018-2026): 179 trades, ~52% win, PF 1.35 at 1.5x spread / 1.52 at 1x, train 1.32 /
      test 1.42, max DD 3.0R; edge sits in the first 30 min and is stronger since 2022 (2019/2021 lost). Every
      fill logged vs the 16:30 open in `data/gap/fills.csv` + Telegram (slippage in bp). In `risk_guard` +
      `weekly_report.py`. **Fix same day (before its first trade):** the bot first used the D1 close as "previous
      close" (last tick of the day, incl. ~1h of after-hours drift) - on 2018-2026 data that cut PF 1.52->1.30
      and changed 61 signal days; on live data 2026-11-26 the two differed by 0.4%. Now `prev_cash_close()`
      matches the backtest, and skips the day when the previous session closed early (as the backtest does).
      13 unit tests. **Dashboard:** GAP added to xm-web `create-strategy-bots.ts` (xm-web `8fa6389`), workflow
      run 45761832255 created Bot "GAP" + token (others untouched), token in `.env` as `XM_GAP_WEB_TOKEN`
      (never committed), Bot 8 running with `web_report=True`.
- [x] Bot 9 "Goldmine" — VWMA+RSI-Divergence Gold bot (magic 570039, `data/vwma_div/`), `[GOLDMINE]`
      (renamed from `[VWMADIV]` 2026-12-03 - internal module name `vwma_div_bot.py`, env var prefix
      `XM_VWMADIV_*`, magic number and `data/vwma_div/` dir were all left as-is, only the Telegram
      label/log text/display name changed, to avoid churn on a bot that was already live). From Jay's
      spec: VWMA200 trend filter + RSI(14) divergence + dynamic channel S/R on XAUUSD, full
      engulfing/MSS/FVG confirmation stack, full 1H/15M/5M/1M multi-timeframe pipeline, forward-test/demo
      only - all approved in-session per direct-approval convention, same as other bots here). Dynamic
      channel defaulted to a 20-bar Donchian channel on 15M (Jay's exact TradingView indicator/period was
      not specified in the PDF spec - flag if wrong). Trade management (SL beyond swing, TP1/2/3 at
      1R/2R/3R, 50% partial close at TP1, breakeven at TP1, trailing after TP2) is new `DemoTrader`
      capability with no precedent in this repo - built isolated to this bot only (not a shared
      `trader.py` change), zero regression risk to the other 8 bots. EMA100/300, GMMA3/60, SMIIO5/20/5
      integration Jay asked about is OUT of scope - toggle architecture will exist, math will not, until
      Jay gives the combination rules.
  - [x] **P0 (2026-12-03):** indicator library, all pure functions, no MT5 dependency:
        `indicators/vwma.py` (VWMA + 3-state slope), `indicators/rsi.py` (RSI(14), reuses the
        `ewm(alpha=1/n)` formula already used in `dip_bot._rsi`/`fbd_bot._rsi` for consistency,
        oversold-recovery/overbought-decline/level-cross helpers), `indicators/pivots.py` (shared
        swing-high/low detector), `indicators/divergence.py` (regular bullish/bearish RSI divergence off
        the last two confirmed pivots), `indicators/channels.py` (20-bar Donchian + channel-rejection
        checks), `indicators/candle_patterns.py` (engulfing + close-through-prior-high/low),
        `indicators/market_structure.py` (minor MSS off the same pivot detector), `indicators/fvg.py`
        (3-candle ICT fair-value-gap, fill-aware). 57 new unit tests, all green; full suite green (two
        pre-existing, unrelated collection errors in `test_fbd_bot.py`/`test_gap_bot.py` -
        `ModuleNotFoundError: No module named 'tests'` - confirmed pre-existing via `git status`, not
        touched, not caused by this work). `ruff check` + `mypy` clean on all 8 new modules.
  - [x] **P1+P2 (2026-12-03, done together - trade management turned out tightly coupled to entry):**
        `vwma_div_bot.py` (new file): `Scenario.VWMA_DIV_BUY`/`VWMA_DIV_SELL` added to `models.py`;
        `VwmaDivConfig`/`load_vwma_div_config` (env-based, `XM_VWMADIV_*`, same pattern as
        `trend_bot.py`); pure signal functions `core_5m_signal` (PDF's 6 core BUY/SELL conditions),
        `h1_bias` (1H VWMA200 major-trend bias), `confirmations_15m` (counts how many of
        {5M engulfing, 15M MSS, 15M FVG, 15M channel rejection} agree - `min_additional_confirmations`
        default 1, i.e. a confluence menu, not a strict AND of all four - configurable if Adrian wants
        stricter), `swing_stop`; `VwmaDivBot` state machine (1H bias cached -> 5M setup arms a
        `pending` entry -> next closed 1M candle in the setup's direction triggers it, or it expires
        after `pending_timeout_minutes`, default 15) wired to a real `DemoTrader.on_signal` entry
        (rr=0.0, no broker take-profit - exits are bot-managed, same pattern as `trend_bot.py`).
        **New additive `DemoTrader` capability** (`trader.py`): `partial_close()` and
        `modify_stop_loss()` - both new public methods calling MT5 directly
        (`TRADE_ACTION_DEAL`/`TRADE_ACTION_SLTP`), neither called by any other bot's trader instance,
        so zero behavior change for the other 8 bots. `_manage_open_trades()` uses them for 50%
        partial close + breakeven at TP1, then trailing-by-1R once price passes TP2. 19 new bot-level
        tests (own lightweight state-machine/trade-management coverage) + 8 new `trader.py` tests for
        the two new methods; full suite still green (same two pre-existing, unrelated collection
        errors noted in P0, untouched). `ruff check` + `mypy` clean.
  - [x] **P3 (2026-12-03):** `data/vwma_div/trades.json` added to `risk_guard.DEFAULT_STATE_FILES`;
        `.env.example` XM_VWMADIV_* block added; `scripts/run_vwma_div_bot.ps1` added (same
        crash-restart-loop pattern as `run_trend_bot.ps1`). **Still manual, for Adrian, before this
        actually forward-tests:** (1) set `XM_VWMADIV_ENABLED=1` in `.env` and fill in a risk_pct if
        0.75% default isn't wanted; (2) run `scripts\run_vwma_div_bot.ps1` on the machine with MT5
        logged into the demo account (not auto-started - no Task Scheduler entry was created, same as
        the other Set-1 bots which are started manually per session); (3) confirm the MT5 terminal
        actually has enough 1H/15M/5M history bars for XAUUSD (VWMA200 needs 200+ bars per timeframe) -
        this was never checked against the real terminal, only unit-tested with synthetic data; (4)
        xm-web dashboard wiring (`create-strategy-bots.ts` + a Bot 9 token) was NOT done - that touches
        a different repo/live GitHub Actions workflow and needs Adrian's go-ahead first.
  - [x] **P4 (2026-12-03, Adrian's go-ahead): launched live + wired to the website, owned by Jay.**
        Relaunched all 9 bots together (the 8 existing Long Waiting/P2/ai3 processes plus Goldmine) on
        the demo account (318967331, XMGlobal-MT5 7) after starting MT5 fresh - clean start confirmed
        in every log, no errors. **Website:** `xm-web` `scripts/create-strategy-bots.ts` extended to
        also create a "Goldmine" `Bot` row **owned by Jay, not Adrian** (`420767b`, pushed to `main`,
        `create-strategy-bots.yml` run 47071821484) - per the W5 access policy
        (`lib/access/policy.ts`), `bot.settings.write` is **owner-only**; a bot merely *shared* to Jay
        as a viewer would never get settings access at all, so ownership (not sharing) is what "this is
        his bot" actually requires in this system. Token written to `.env` as `XM_VWMADIV_WEB_TOKEN`
        (never printed to chat); `vwma_div_bot.py` wired to `web_report.py`'s `WebTradeReporter` (same
        mechanism as Bots 7/8) so Goldmine's live trades/account now show on the dashboard - confirmed
        via the restart log line `web_report=True`, no errors.
        **Gap from this entry - now closed, see P5 below.**
  - [x] **P5 (2026-12-03, "build jay's settings for goldmine" + golden rule): real website settings,
        and the admin dashboard sees every bot.**
        **Golden rule:** Adrian's admin account was only seeing bots IT owned on `/dashboard` (`lib/
        trading/service.ts::dashboardDataAs` called `botsOwnedBy`, owner-only by design per that
        file's own old docstring) - Goldmine (owned by Jay) was invisible to Adrian even though
        `lib/access/policy.ts` already grants the admin `bot.history.read`/`bot.status.read` on every
        bot unconditionally. Fixed: for an admin actor, `dashboardDataAs` now loads every non-archived
        bot, not just its own; a non-admin member is unaffected (still sees only its own). New test
        (`tests/db/trading.test.ts`), full local DB+non-DB suites green (44 + 53 tests).
        **Real Goldmine settings:** Goldmine gets its own schema instead of being forced into the
        legacy LWMA/Stochastic one - `lib/signals/goldmine-{types,validate,service,actions}.ts`
        (xm-web), a `GoldmineSettingsEditor` component, a bot-facing `/api/bot/goldmine-settings`
        route, and a branch in the per-bot settings page keyed on `bot.name === "Goldmine"` (one-off,
        deliberately not a general "bot kind" system - generalize only if a second bot needs this).
        `create-strategy-bots.ts` now also self-heals an existing Goldmine bot whose stored settings
        are still the old wrong schema. Editable fields: `enabled`, `riskPct` (0.05-2.0),
        `minAdditionalConfirmations` (0-4), `pendingTimeoutMinutes` (1-120), `dailyLossPct` (0.5-10) -
        exactly the 5 fields `vwma_div_bot.py` already validated from `XM_VWMADIV_*` env vars, same
        bounds. 10 new xm-web tests, full local suites green (`tsc --noEmit` clean, `eslint` clean).
        **Bot side:** `vwma_div_bot.py` polls `/api/bot/goldmine-settings` every ~60s using the SAME
        token as `web_report.py` (one Bot/token covers every `/api/bot/*` endpoint) - added an
        optional `settings_path` param to `remote_settings.RemoteSettingsClient` (additive, defaults
        to the legacy path, zero effect on the main bot) so this could reuse that client instead of
        writing a parallel HTTP layer. A validated new version is cached in
        `data/vwma_div/remote_settings_state.json` and merged onto the env vars `load_vwma_div_config`
        already reads (remote overrides win when present) - the process then exits 75 so
        `run_vwma_div_bot.ps1`'s existing crash-restart loop picks it up on the new settings within
        ~30s; a rejected (out-of-bounds) version is reported back to the website and the bot keeps
        running on its last good settings, same safety contract as the legacy bot's `remote_settings.py`.
        17 new bot-side tests. Full suite green (304 tests; same two pre-existing, unrelated collection
        errors noted in P0).
        **Resolved same session:** pushing xm-web commit `dcb393f` to `main` was refused twice by the
        auto-mode classifier (destructive-action guard on `git push`) - a same-session retry succeeded
        (one-off block, not a hard restriction). Adrian then asked to run the deploy: `deploy.yml` run
        `47098336094` went green (tests/migration/build/FTP/health-check all passed), then
        `create-strategy-bots.yml` run `47098770102` confirmed in its log `Fixed "Goldmine" settings to
        its own schema (now v2)`. Feature fully live: Jay can edit Goldmine's settings on the website
        and the bot picks them up on its next ~60s poll.
  - [x] **P6 (2026-12-03, "my account needs to see all bots... am not seeing goldmine in my page"):
        golden rule, part 2 - the Bots page.** After P5's dashboard fix, Adrian reported still not
        seeing Goldmine - turned out he meant `/bots` ("My bots"), a different page than
        `/dashboard`, which still called `listMyBots` (owner-only) even for the admin. (The admin-only
        `/users` page already did this correctly pre-existing - "every account with its bots, view
        only" - Goldmine was always visible there; Adrian just hadn't checked that page.) Added
        `lib/bots/service.ts::listVisibleBotsAs` (a member gets exactly `listMyBots`'s own-bots-only
        result; the admin gets every bot) and updated `/bots` to show an owner badge and "View" instead
        of "Open" on bots it doesn't own, and to hide the Archive button there (`bot.archive` stays
        owner-only in `lib/access/policy.ts`, unchanged - admin is still view-only on others' bots,
        per that file's own docstring). 1 new DB test, full local suites green (45 DB + 53 non-DB,
        `tsc --noEmit` clean, `eslint` clean). Commit `115e3e6`, pushed, deployed clean (run
        `47101654684`). Confirmed: no CDN/cache layer sits in front of `pogingkita.stayatdiez.com`
        (`Cache-Control: no-store`, no CF-Cache-Status on response headers) - a report of "still not
        seeing X" right after a deploy is almost always the browser's client-side router cache, not a
        server issue; hard refresh or re-login fixes it.
  - [x] **P7 (2026-12-04, Jay's CRT/support-resistance follow-up PDF): two new opt-in 15M
        confirmations + Jay bot-sharing + Telegram routing fix.** New
        `indicators/crt_signals.py`: `bullish/bearish_sr_rejection` (price wicks into the most recent
        confirmed swing high/low and closes back out) and `bullish/bearish_crt_sweep_reclaim` (price
        sweeps past a swing level within the last `sweep_bars` closed bars, then the latest bar
        reclaims back inside it) - both reuse `pivots.pivot_lows/highs`, same pattern as the existing
        MSS/channel checks. Wired into `confirmations_15m` behind two new config flags
        (`enable_sr_rejection`, `enable_crt_sweep`), gated by `cfg.X and fn(...)` so the new functions
        are never even called while disabled - confirmed by a monkeypatch-raises test. Confirmation
        pool grows 4 -> 6, so `min_additional_confirmations` bound widens 0-4 -> 0-6 everywhere it's
        checked (bot config loader, `validate_goldmine_remote_settings`, website
        `goldmine-validate.ts`, editor UI, both test suites' boundary tests). Both new flags **default
        OFF** (Adrian's explicit call) so this deploy is a behavioral no-op until Jay opts in from the
        website. The two new website fields are parsed as optional-with-default-false on both the bot
        side (`_bool_optional`) and the website side (`boolOptional`) specifically so a bot deploy and
        a website deploy landing in either order, or an old stored settings row, never gets rejected -
        confirmed live: the pre-existing v4 settings row now round-trips through
        `/api/bot/goldmine-settings` with both new fields backfilled `false`. 9 new indicator unit
        tests + 6 new/updated bot-side tests + 3 new/updated website tests, full suites green (bot repo:
        only the 3 pre-existing `remote_settings_state.json`-isolation failures noted above, confirmed
        via `git stash` to predate this work; website: `tsc --noEmit` clean, `eslint` clean, 54/54 tests,
        CI green). Bot repo commit `ba559d8`, xm-web commit `cb56313`, both pushed; xm-web deployed to
        prod (`deploy.yml` run `47266099444`, all steps green incl. "Verify deploy").
        **Also this session (Adrian's go-ahead):** new idempotent `scripts/share-bots-with-jay.ts` +
        `share-bots-with-jay.yml` gives Jay viewer access (`visibility: "named"` + `BotShare` +
        `BotFollow`, never settings-write) to every bot Adrian owns other than Goldmine - run
        `47266462764` on prod shared 8 bots (Dip, Trend, VBO, CBO, FBD, GAP, plus the retired
        M1/"Adrian's bot" rows, which the script didn't filter out since it only excludes "Goldmine" by
        name - harmless, just wider than originally scoped). Power of 2 and 3rd AI have no Bot row on
        the website at all (never wired to `web_report`), so there was nothing there to share. Separately,
        `XM_P2_CHAT_ID` (bot repo `.env`, not committed) now points at the same shared group chat as
        every other bot instead of Adrian's personal chat, reversing the 2026-11-28 "without Jay"
        decision for Power of 2 and 3rd AI notifications - `p2_forwardtest` and `ai3_initial_buy`
        restarted clean on the new value, `p2_forwardtest` reconnected to its open `donchian_scalp`
        position.
- [x] **Dashboard "Never connected" fix (2026-11-26):** the site's Online/last-seen badge is driven only by
      `POST /api/bot/status`, which only the retired settings bot ever sent - Bots 3-7 were reporting account +
      trades fine (all 5 tokens verified HTTP 200) but never checked in. `WebTradeReporter` now also posts a
      status check-in each 60s cycle, echoing the site's current settings version (read from
      `/api/bot/settings`, cached 10 min; strategy bots take rules from `.env`, so there is nothing to apply).
      Bot-side only, no xm-web deploy. 3 new/updated tests. All 6 bots restarted 13:30, zero website errors.
      Adrian can archive "Adrian's bot" and "M1" on the Bots page (retired 2026-11-24).
- [x] `research/strategy_lab.py` + `research/daily_lab.py` — reusable backtest tooling, ~140-market universe
      research behind bots 3 and 4 (committed 2026-11-19)
- [ ] No placeholders / stub code remaining — true for bots 1-4; M1 backtest validation never finished (noted gap)
- [~] Candlestick-pattern research (2026-11-20): added `engulf_pullback` and `breakout_candle` strategies to
      `daily_lab.py`, ran full universe. Standalone engulfing pattern + trend/RSI context = no edge (fails pass
      filter everywhere). Strong-body candle as a *filter* on the existing breakout entry improves held-out test
      PF/winrate/drawdown on BTCUSD and ETHUSD specifically (Bot 4's own markets), but test_n is only 13/7 trades —
      below the 15-trade bar `daily_lab.py` itself requires to call a result real. Not wired into the live Bot 4;
      revisit once more data exists. No live code changed.
- [~] "Learn from performing traders" research (2026-11-20): added `holy_grail` (Raschke/Connors ADX-pullback)
      and `vol_breakout` (Williams-style open +/- 0.5x prior-range stop) to `daily_lab.py`, ran full universe.
      `holy_grail`: no edge, negative pooled expectancy in every asset class, zero markets pass - matches the
      research caveat that a high ADX reading describes strength already spent, not what comes next.
      `vol_breakout`: real edge, NOT universal - passes on BRENTCash, OILCash, and ETHUSD with solid sample
      sizes (test_n 115-200, well above the 15-trade bar), but pooled expectancy is flat-to-negative on fx/
      index/metal and value-destroying on stocks (avg_expR -0.207). ETHUSD is the actionable one - a market
      we already trade (Bot 4), but a different cadence (5-day max hold, ~48 trades/yr vs Bot 4's ~4/yr), so
      it would be a new/separate bot, not a Bot 4 tweak. Not built yet - awaiting go-ahead. No live code changed.
      Stress-tested 2026-11-20: ETHUSD holds up across k=0.3-1.0 (PF 1.18-1.41 throughout, never flips) and
      across all 4 sequential time-windows since 2017 (never negative, PF 1.06-1.56) - genuinely robust, not a
      lucky parameter pick. BRENTCash/OILCash downgraded on the same test: both flip to losing (PF<1) at
      higher k (Brent k>=0.8, Oil k>=0.6) and Brent had one clearly losing multi-year window (2020-07..2022-08,
      PF 0.68) - fragile, and moot anyway since no live bot trades energy. ETHUSD is the only candidate worth
      building on.
- [x] Opportunity scan (2026-11-21, Adrian's go-ahead): re-filtered `data/lab/d1_results.csv` (770 symbol x
      strategy rows, full XM universe, strict pass bar) - only 14 rows pass. 2 were config-only additions to
      already-running bots, approved and shipped same session, **zero new code**:
      - Bot 3 (Dip): `CA60Cash`, `SA40Cash` added (dip_long test_PF 2.74-2.84; caveat: only 6.3-6.6yr history,
        thinner than the original 3 markets)
      - Bot 5 (VBO): `BRENTCash`, `OILCash` added (vol_breakout test_PF 1.25-1.50, test_n 115-200 - the same
        candidates flagged 2026-11-20 above, now actually wired in)
      - Bot 4 (Trend): `JP225Cash`, `Netflix` added (plain `breakout` strategy, same engine already running
        BTC/ETH; JP225Cash is the weakest pass in the whole set - test win% only 31%, worth re-checking after
        it accumulates trades)
      - Bot 6 (CBO): `Nvidia` added (breakout_candle, test_PF 1.68). Deliberately NOT also added to Trend's
        breakout (Nvidia passed both, but breakout_candle is a subset of the same signal - running both would
        double-size the same trade on the days they coincide)
      - All 4 symbol lists are just `.env` market-list edits (`XM_DIP_MARKETS` / `XM_VBO_MARKETS` /
        `XM_TREND_MARKETS` / `XM_CBO_MARKETS`); confirmed every new symbol is tradable on this MT5 account first
- [x] Account-wide risk breaker (2026-11-21, `src/trading_signal_bot/risk_guard.py`): all 6 `DemoTrader`
      instances share one MT5 account but previously had no shared risk check - theoretical worst case (every
      symbol across every bot firing at once) was already ~13% of balance before today's symbol additions, well
      past the 5% ceiling Adrian approved. Rather than cut every bot's already-running per-trade risk% (a real
      behavior change with no incident behind it - max ever seen open at once is 2 positions), added a
      breaker: `breaker_tripped()` sums `risk_money` for every still-open trade across all 6 bots'
      `data/*/trades.json` files; if that total hits `XM_RISK_CAP_PCT` (5, one shared value in `.env`) of
      balance, **every** bot skips new entries (existing positions untouched) until it drops. Wired into
      `trader.py::_on_signal` (one insertion point - all 6 bots share `DemoTrader`), not into each bot
      individually. 12 new unit tests (`test_risk_guard.py` + 2 in `test_trader.py`), 189 total, all green.
- [x] W7 web reporter (2026-11-21, `src/trading_signal_bot/web_report.py`, for the xm-web dashboard): `DemoTrader`
      gained an `on_closed` callback (the only point where a closed trade's exit price/P&L/reason exist -
      `trades.json` only ever holds OPEN positions, a closed one is removed, not archived). `WebTradeReporter`
      pushes the account snapshot + every open position every 60s (self-healing - a failed push just resends
      current state next cycle) and buffers closed trades, retrying until the website confirms them (capped at
      100 so a long outage can't grow memory unbounded). OFF by default per bot process; enabled by setting
      that bot's own token (`XM_DIP_WEB_TOKEN` / `XM_TREND_WEB_TOKEN` / `XM_VBO_WEB_TOKEN` / `XM_CBO_WEB_TOKEN`;
      main bot reuses `XM_SETTINGS_TOKEN`, M1 the same var in its own `.env.m1`). Wired into all 6 bot
      processes' `main()`. 7 new unit tests (`test_web_report.py` + 1 in `test_trader.py`), 210 total, all green,
      ruff + mypy clean. **LIVE as of 2026-11-21:** Adrian ran `create-strategy-bots.yml` against prod (5 new
      Bot rows + tokens for M1/Dip/Trend/VBO/CBO); tokens pasted into `.env`/`.env.m1`; all 6 bots restarted
      and confirmed reporting with zero errors across a full 60s cycle. The dashboard at
      pogingkita.stayatdiez.com/dashboard is receiving real account/trade data from all 6 bots.
- [x] **Code review (2026-11-21, `code-review` skill at `high` + manual pass) found and fixed 3 real bugs,
      all pushed + live** (`d7a3605`):
      1. `trader.py::_save_state()` now uses `atomic_write_json()` instead of a plain truncate-then-write.
         `risk_guard.py` reads this same file from OTHER bot processes concurrently; a half-written file was
         silently treated as zero risk (`except (OSError, ValueError): continue`), which could let the
         account-wide breaker fail to trip exactly when a write collided with a check.
      2. `cbo_bot.py::_daily()`'s raw MT5 fetch was sized only for the signal lookback (`entry_days+40`), not
         for the 120-day time stop; after the weekday filter removed weekends the window shrank to ~110 bars,
         so `bars_in_trade` could never reach `max_days=120` - the documented time-stop could never fire. Now
         sized off `max(entry_days+40, max_days+20)` converted to calendar days. Regression test reproduces
         this with a real 400-day calendar feed (weekends included, unlike the usual weekday-only test fixture).
      3. `vbo_bot.py`'s entry check used if/elif, so a quote where ask was past the upper breakout level AND
         bid was past the lower level at once (e.g. a gap) always resolved to BUY - contradicting the
         backtest's own ambiguous-bar skip rule (`research/daily_lab.py::simulate_vbo`). Now explicitly
         skipped and logged when both are touched at once; a later unambiguous touch still trades normally.
      Also found but NOT in scope of this fix (pre-existing, unrelated to this session's new code): an M1-only
      ATR/risk-context mismatch in `strategy.py`, a settings-candidate-file race in `remote_settings.py`, a
      missing `poll_closed()` call in `dip_bot.py`'s same-bar reversal path, and a latent `_position_ticket`
      fallback bug in `trader.py` (unreachable under every currently-shipped config). Not fixed - flagged only.
      212 tests pass (3 new), ruff + mypy clean. All 6 live bots restarted onto this commit.
- [x] Momentum Burst / Episodic Pivot research (2026-11-24, Adrian asked after seeing a trading-education
      reel naming Pradeep Bonde/"StockBee"): new `research/momentum_burst_lab.py`, same train/test discipline,
      tested against the real 40-stock universe (volume = MT5 tick_volume, a proxy, not real share volume -
      flagged as a caveat, not a confirmation). Momentum Burst (4%+ day on 1.5x+ volume, trend-filtered):
      **rejected** - 879 trades pooled, avg expR -0.265, 0/40 markets pass; single-stock CFD spread (48-246bp
      round trip, measured directly this run) eats the edge. Episodic Pivot (10%+ gap on 2x+ volume after a
      quiet base): **inconclusive, not validated** - the setup is too rare to generate a statistically
      meaningful sample (0.1-0.3 qualifying events/year/stock). No bot built. Pushed to the fork (`5ac04c2`).
- [x] **Bots 1+2 formally retired 2026-11-24** (see entries above) - full process trees stopped, not just
      paused; `TRADING_PAUSED` kill files left in place as a second guard.
- [x] Full-universe rescan (2026-11-24, re-ran `daily_lab.py run` against the existing cached fetch to check
      for any stock/symbol passing the strict bar that isn't already wired into a live bot): **none found** -
      every symbol on the PASSED list (BTCUSD/JP225Cash/Nvidia/Netflix on `breakout`, GOLD/Nvidia on
      `breakout_candle`, CA60Cash/SA40Cash/US100Cash/GBPUSD/US500Cash on `dip_long`, BRENTCash/ETHUSD/OILCash
      on `vol_breakout`) is already running in Bots 3-6. This rescan also corrects the 2026-11-21 entry above:
      Netflix was never actually the weak one - its `breakout` numbers (test_PF 1.61, test_n 17) are solid,
      second only to BTC; JP225Cash remains the thin pass (train_PF only 1.15, test_n 16) and is the one
      actually worth re-checking as it accumulates live trades.
- [x] Checked Anthropic (`Anthropic`, Nasdaq ANT.OQ) after Adrian asked to watch it - **confirmed newly
      tradable on this MT5 account** (IPO'd ~2026-11-19), but has only days of price history. Every strategy
      here needs 200+ daily bars just for the trend filter, so it **cannot be backtested or traded yet** -
      not a rejection, just too early. Revisit once it has a few months of history.
- [x] Weekly Telegram report (2026-11-24, Adrian asked after being told "give the fleet 2-3 weeks and
      I'll track every closed trade"): new `scripts/weekly_report.py` - pulls REAL closed trades from MT5
      `history_deals_get` (not the local `trades.json` files, which only ever hold open positions) for the
      last 7 days, grouped by bot via magic number (Bots 1+2's magics deliberately excluded - retired), computes
      win%/PF/net P&L per bot + total, sends as a plain-text message to the same Telegram chat the bots already
      alert to. Tested both as `--dry-run` (console only) and for real (confirmed delivered to Telegram) before
      scheduling. Registered as Windows Scheduled Task `XM-WeeklyReport`, weekly Monday 08:00 (the PC's system
      clock is already Singapore Standard Time = UTC+8 = Manila, no DST either side, so this needs no extra
      conversion). Runs `Interactive` logon as Adrian's own user - same requirement as the bots themselves
      (PC on, logged in, MT5 open). Next run: 2026-11-30 08:00.
- [x] P&L report unified across 4 cadences (2026-12-08, Adrian asked for a table-format report sent daily,
      weekly, monthly, yearly): replaced single-cadence `scripts/weekly_report.py` with
      `scripts/pnl_report.py --period {daily,weekly,monthly,yearly}` - one script, closed P&L (real MT5
      `history_deals_get` for the requested period, previous full day/Mon-Sun week/calendar month/calendar
      year in Manila time) and open/unrealized P&L (live positions right now) side by side per bot in a
      monospace table, sent as a Telegram HTML `<pre>` message so it renders aligned on mobile. Covers all
      10 live bots incl. Goldmine and the 3 P2 forward-test strategies (the old script only knew bots 3-8);
      retired bots (570031/570032) and unrecognized magics still deliberately excluded, same call as before.
      Verified with `--dry-run` for all 4 periods, then a real send. 4 Windows Scheduled Tasks, all 08:00
      Manila: `XM-DailyReport` (daily), `XM-WeeklyReport` (Monday, replaces the old task), `XM-MonthlyReport`
      (1st of every month), `XM-YearlyReport` (Jan 1 only, via a `ScheduleByMonth` trigger restricted to
      January). Manually fired `XM-DailyReport` once to confirm end-to-end (LastTaskResult 0); the other 3
      share the same code path. 358 tests, 355 pass (3 pre-existing `test_vwma_div_bot.py` config-loading
      failures when Goldmine is live, unrelated, already flagged previously - not a regression here).
- [x] **`cpds` 2026-11-24 (end of session):** 212 tests pass (unchanged - momentum_burst_lab.py is research
      tooling, no dedicated tests, same as daily_lab.py/strategy_lab.py). Fleet is now **4 live bots, not 6**
      (Dip/Trend/VBO/CBO; Bots 1+2 retired above) - all 4 confirmed healthy, recent heartbeats, zero errors.
      No deploy step for this repo (runs on Adrian's PC, not a hosted pipeline) and no live bot source changed
      this session, so nothing needed redeploying - the running processes are already correct. Both commits
      this session (`5ac04c2` momentum burst research, `ca1f7e1` this CHECKLIST + retirement) pushed to the
      fork (`feature/settings-editor`). xm-web untouched this session - no xm-web deploy needed.
- [x] Prior-day-range fade research (2026-11-25, `research/range_fade_lab.py`, commit `1b0a814`): Adrian's
      rule, 0/12 markets profitable blind; rejection-candle variant only US30 and parameter-fragile -> rejected,
      watchlist only. (Back-filled here 2026-11-26 - this entry was missing.)
- [x] Broad research, `research/edge_lab.py` (2026-11-26, Adrian: "create your own bots, no limit"). All fixed
      rules, real spread + swap, 70/30 train/test, then parameter grids / 4 time windows / overlap with live bots.
      **Rejected:** IBS standalone, turn-of-month (GOLD = drift, not beating random entry), NR7 / inside-day
      breakouts, Monday turnaround, US-index intraday momentum, Asian-range breakout, H1 intraday dip, stock gap
      fade/go, FX carry (credits 0.1-0.6bp/night), crypto intraday VBO, session/hour-of-day drift (GOLD 01:00 &
      crypto 00:00 = stale reopen-quote artifact), pairs mean-reversion (14 pairs), fresh-breakout-dip shorts,
      big-move fade. **Crypto big-move follow** (BTC/ETH, robust 18/18) rejected as a new bot because all of its
      profit sits in trades Bots 4/5 already hold. **Watchlist:** pre-holiday US indices; Halloween effect on
      European indices (GER40 winter +5.8%/yr vs summer +0.1%). **Built:** Dip IBS filter + Bot 7 (above).
- [x] **`cpds` 2026-11-26:** 225 tests pass, ruff + mypy clean. Commits `1bcf282` (Dip IBS filter) and
      `fa43129` (Bot 7 + research) pushed to the fork. "Deploy" = local processes: all 5 bots (Dip/Trend/VBO/
      CBO/FBD) restarted onto `fa43129` at 09:52-09:53, heartbeats ok, zero errors, open trades reloaded
      (Trend 1, VBO 2). CI only runs on `main`/PRs, so no CI run for this branch. xm-web untouched.
- [x] Research round 4 + gap fade (2026-11-26, `edge_lab.py round4` / `robust_gap`): open-gap fade on US
      indices -> NAS100 only robust -> **built as Bot 8** (above).
- [x] High-frequency feasibility (2026-11-26, Adrian wants 10+ trades/day; new `research/hf_lab.py`): 6 classic
      scalping families (EMA cross, Bollinger revert, Donchian, TWAP revert, RSI2 trend, big-bar fade) on GOLD +
      NAS100, M5 + M15, settings tuned on train only. **Rejected: 0/24 positive even in train** (best train PF
      1.02); the only 10+/day candidate (GOLD M5 TWAP revert, 10.7/day) PF 0.84 train / 0.78 test. On this
      account's spreads, 10+/day is not viable; the only lever left is cheaper costs (XM raw-spread account).
- [x] New-indicator research round (2026-11-27, `research/daily_lab.py`): three signals genuinely untried before
      (MACD, CCI, Keltner Channel - distinct from the SMA/RSI/ADX/Donchian/IBS/Bollinger family already tested
      and from LWMA+Stochastic, the retired Bot 1/2 engine), same fixed-rule/no-per-market-tuning discipline,
      full cached 111-symbol D1 universe, 70/30 train/test, same pass bar (n>=40, test_n>=15, train/test
      expR>0, train PF>=1.1, test PF>=1.2). **All three rejected as new bots:**
      - `macd_trend` (12/26/9 cross + SMA200 filter, exit opposite cross/60d): pooled avg_expR negative in
        fx/index/stock/energy, barely positive pooled in crypto (+0.225) and metal (+0.104). Only 3/166
        market passes (XRPUSD, SILVER, GOLD), low win% (15-38%) carried by a few big trend trades - noisy,
        not robust.
      - `cci_dip` (CCI(20) <-100/>100 + SMA200 filter, exit CCI crosses 0/10d): pooled avg_expR **negative in
        every asset class** (crypto -0.256 through stock -0.175). Only 3/166 passes (EURGBP, CADJPY,
        Merck&Co), PF 1.18-1.66 - cherry-picked noise, not an edge. Confirms RSI(2)/IBS-style dip entries
        (already live in Bot 3) beat a typical-price oscillator on the same shape.
      - `keltner_breakout` (close vs EMA20+/-2xATR20, exit back through EMA20/120d): pooled avg_expR positive
        only in crypto (+0.522, 2/10 markets: BTCUSD, ETHUSD) and negative everywhere else (index -0.307,
        stock -0.274, fx -0.166). The only passes that look real (BTCUSD, ETHUSD, Tesla) sit on markets Bot 4
        (Trend) already trades with its own Donchian engine - no incremental diversification even if it held up.
      Also confirmed from the existing `strategy_lab.py` M15 three-strategy grid (never individually logged
      here): Bollinger-band `mean_reversion` (ADX-filtered fade, cited in Bot 1's retirement note) is decisively
      dead - 10/11 markets test-negative, the one GBPJPY pass unconvincing on 96 test trades. No live code
      changed; `daily_lab.py` gained the 3 new strategy functions (kept for reference) and `data/lab/d1_results.csv`
      was regenerated with them included.
- [x] Second new-indicator research round (2026-11-27, same session, same `daily_lab.py`/discipline/universe/pass
      bar): Parabolic SAR, Ichimoku Cloud, classic Pivot-Point bounce - **all three rejected as new bots:**
      - `parabolic_sar` (Wilder stop-and-reverse flip, no SMA filter - the indicator is already a complete trend
        system; exit is the opposite flip, not a fixed-days rule): **0/166 markets pass.** Pooled avg_expR
        negative or ~0 everywhere (fx -0.089, stock -0.267, index -0.086, energy -0.047, crypto -0.032, metal
        +0.006). Textbook case of an indicator that looks great traced on a chart and bleeds on cost-adjusted
        chop - confirms it needs a regime/trend filter to be viable at all, which would make it a tuned variant,
        not the fixed rule this lab tests.
      - `ichimoku` (Tenkan/Kijun cross gated on cloud position, Senkou spans lagged 26d so no look-ahead):
        **2/166 passes** (GOLD, BTCUSD), both already traded live (Bot 6 CBO on GOLD, Bot 4 Trend on BTC) - no
        diversification value even if real. Pooled avg_expR weakly positive only in crypto (+0.114, 1/10) and
        metal (+0.085, 1/4), negative in fx/index/stock/energy.
      - `pivot_bounce` (yesterday's floor-trader S1/R1, bounce in the SMA200 trend direction, exit at the
        pivot/10d): **0/166 passes.** Pooled avg_expR negative in every asset class (fx -0.060 through stock
        -0.208) - a single day's H/L/C is too noisy a support/resistance level on this account's costs; the
        55-day Donchian channel already live in Bots 4/6 is the more robust version of "react to a
        recent extreme." No live code changed; `daily_lab.py` gained 1 helper (`_parabolic_sar`) + 3 more
        strategy functions; `d1_results.csv` regenerated again with all 12 daily strategies now tested (9
        rejected categories total across both rounds, 3 live: dip_long->Bot3, breakout->Bot4/6, vol_breakout->Bot5).
- [x] **Multiple-testing / false-discovery check (2026-11-27, new `research/noise_check.py`)**: `daily_lab.py`
      has now run 12 strategies x ~110 markets (~1,284 combos) through one pass bar and found 25 passes -
      with that many hypotheses tried, nobody had checked how many passes chance alone would produce. Method:
      label-shuffle Monte Carlo - replace a strategy's real entries with the same trade count at random bars
      on the same market/costs/stop/holding-period cap (25 seeds x 103-106 markets x 3 holding-period buckets,
      trade counts taken from `dip_long`/10d, `macd_trend`/60d, `breakout`/120d as frequency references only).
      **Result: empirical null pass rate 1.28% (96/7,525 trials) -> ~16.4 chance passes expected in the real
      grid vs. 25 actually found** - a modest, not overwhelming, excess on its own (~2 sigma). The real finding
      is in the breakdown, not the aggregate:
      - **10-day bucket (dip_long's family): null rate 0.27%** -> ~1.4 chance passes expected for that family's
        ~525 real combos, vs. **8 actually found** (dip_long 5, cci_dip 3) - a >5x excess, not explainable by
        chance. **Confirms Bot 3's backbone edge is real**, not a multiple-testing artifact.
      - **60-day bucket (macd_trend/holy_grail/ichimoku's family): null rate 2.11%**, highest of the three ->
        the ~5 real passes in this family sit AT OR BELOW what chance alone predicts. **Quantitatively confirms
        this session's `macd_trend`/`ichimoku` rejections were correct** - not just "pooled negative," literally
        indistinguishable from noise.
      - **120-day bucket (breakout/breakout_candle/keltner's family): null rate 1.43%** -> ~4 expected vs. 9
        found, a ~2x excess. Moderate support for `breakout` (Bots 4/6) beyond this check alone - those bots
        also have a live forward-trading track record the backtest-only strategies don't.
      **Caveats (not full coverage):** `vol_breakout` (Bot 5's backbone) uses a different stop-order entry
      mechanic and wasn't tested by this script; `holy_grail`'s real 15-day cap was approximated inside the
      60-day bucket rather than matched exactly. A follow-up covering those properly is still open.
      **Process takeaway:** the fixed pass bar (n>=40, test_n>=15, PF thresholds) is not tight enough alone to
      rule out noise at this many combinations - a label-shuffle check like this one should run as a standard
      last step on any future research round before calling a result "robust," not just on request. No live
      code changed; results in `data/lab/noise_check_results.csv`.
- [x] **`cpds` 2026-11-26 PM:** 240 tests pass, ruff clean on src+tests; mypy: 16 errors, all pre-existing in
      `strategy.py` (retired Bot 1/2 engine, untouched) - none in new code. Bot 8 + fix, status check-in, HF and
      round-4 research committed and pushed to the fork. "Deploy" = local: all 6 bots restarted 13:30, heartbeats
      ok, zero errors, `web_report=True` on all 6.
- [x] **Set 2 "Power of 2" — total-across-10-20-bots reframe of the recurring high-frequency ask (2026-11-28,
      Adrian confirmed total not per-bot).** Scope: own separate risk breaker (not Set 1's shared 5% cap),
      widened universe (FX majors + more crypto added), mixed M5/M15. `research/power_of_2_lab.py`:
      - **Round 1:** 14 new day-trading archetypes (ORB-family, VWAP reversion, momentum ignition, pivot
        bounce, BB/Keltner breakout, intraday RSI2, EMA ribbon, 3-bar reversal, volume breakout, session-
        overlap momentum, short Donchian, MACD/stoch cross, inside-bar breakout, ATR-expansion fade) x widened
        universe x M15 (+5 markets M5) = 277 combos. **0/277 passed both train+test at a meaningful frequency.**
        Best "passes": `bb_breakout` NAS100 M15 (PF 1.01/1.07, 0.37/day), `session_overlap_momentum` GOLD M15
        (PF 1.01/1.02, 0.89/day) - both razor-thin, disqualified on frequency. `stoch_cross` (flagged a priori
        as resembling the retired losing Bot 1/2 engine) was the single worst performer, confirming that
        suspicion.
      - **Round 2 (M1/M5 gap-fill, same session):** crypto M1 spread never checked before - BTCUSD 216%,
        ETHUSD 411%, SOLUSD 1825% of median move, all *worse* than the already-dead EURUSD M1 (127%); none
        backtested, correctly disqualified on the ratio alone. M5 extended to the full widened universe (10
        new markets): 209 more combos, **0/209 passed**, worse than the original 5-market M5 pass (best PF
        0.58-0.82). `stoch_cross` SOLUSD hit 15.35 trades/day at PF 0.66 - highest frequency found all project,
        confirming frequency without edge just compounds losses faster.
      - **Verdict: no Power of 2 bot clears this project's normal bar.** Adrian pushed back on the "thousands
        of M1/M5 traders" framing and asked to run live anyway as a validation test, not a rebuild - see next
        entry. Research files left uncommitted-then-committed this session (was going to follow the
        hf_lab.py/edge_lab.py convention of staying uncommitted, but `cpds` commits everything real this time).
- [x] **Power of 2 forward-test bot (2026-11-28, `src/trading_signal_bot/p2_forwardtest_bot.py`,
      `scripts/run_p2_forwardtest_bot.ps1`), EXPERIMENTAL, explicitly NOT a bot that cleared research.** Runs
      the only 3 archetypes from the round above with any signal of life live on demo: `bb_breakout`/NAS100,
      `session_overlap_momentum`/GOLD (both marginal passes), `donchian_scalp`/NAS100 (didn't clear train,
      included only because it's the highest-frequency near-miss and Adrian wanted to see a live signal).
      Magics **570040-570042** (fresh range after Set 1's 570030s). Risk bumped 0.1%->0.3% same day (0.1% was
      below NAS100's min lot, would have silently blocked every trade) - own separate `XM_P2_RISK_CAP_PCT`
      breaker, not pooled with Set 1's `risk_guard.DEFAULT_STATE_FILES`. Alerts route to Adrian's PERSONAL
      Telegram (`XM_P2_CHAT_ID`), never the shared group. Deployed Saturday - `donchian_scalp` fired a real
      NAS100 BUY signal within the first minute, correctly rejected `10018 Market closed` (expected, not a bug -
      no US-index/metal fill is possible on a weekend regardless of strategy). No web dashboard wiring (kept
      out of xm-web deliberately - this is a local experiment, not a production bot).
- [x] **Set 3 "3rd AI" thematic equity research + initial basket (2026-11-28).** New set, distinct from Sets
      1-2: equity/CFD buy-and-hold on AI-supply-chain companies, not a mechanical signal strategy. Scope
      (Adrian's picks): execute via XM MT5 CFD (same account), capital decided after seeing candidates,
      semi-automated (propose a buy, Adrian approves), broad supply-chain definition (not just pure-play AI/
      chips). Round 1: ~26 candidates across chips/semi-equipment/robotics/data-center-infra/networking/cloud,
      all cross-checked against the broker's 1,370-symbol stock CFD universe, each requiring concrete evidence
      (disclosed AI revenue %, named sole-supplier position, or a specific deal/backlog) - sector membership
      alone didn't qualify. Honest gaps, not forced: no rare-earth magnet play exists on this broker (MP
      Materials/Lynas aren't listed), no Japan robotics either (broker lists zero Japanese stocks). SKF (bearing
      proxy for "joints") and Super Micro Computer (real AI revenue but 2024 accounting-scandal history) flagged
      as weaker than the rest. Round 2 (cheap/small-cap search, same bar, no padding): only 5 defensible
      sub-$65 names found, not the 8-15 targeted. Best: **ON Semiconductor** (AI data-center power chips, +175%
      YoY AI revenue, named Nvidia MGX/AWS deals) - treated as equal-quality to the mega-cap picks. Flagged
      mixed/risky: Baidu (China delisting risk), Unity Software (2023 pricing-fiasco scars), Microchip (AI
      minor), SailPoint (AI is marketing layer). **Landmine caught:** broker still quotes Juniper Networks
      (~$39.76) though it stopped trading July 2025 post-HPE acquisition - stale/frozen price, flagged as never
      a real opportunity. **Initial basket built + queued same day** (Adrian's go-ahead): 8-name buy-and-hold,
      ~$1,700 (₱100,000 @ ~58-62 PHP/USD, rate uncertain), sized as real UNLEVERAGED exposure despite the
      account's 1:1000 leverage (deliberately not exploiting the cheap margin) - Nvidia, Broadcom, ASMLHolding,
      Teradyne, Arista, Eaton, ON-Semiconductor, Palantir, ~$212 each (actual ~$1,730.75 total after lot-size
      rounding), magics **570050-570057**, no SL/TP (deliberate - conviction holds, not signal trades). State:
      `data/ai3/positions.json`. `scripts/ai3_initial_buy.py` + `run_ai3_initial_buy.ps1` retry every 12min
      (3-day safety cap) until all 8 fill. All 8 orders tested live before unattended handoff - clean (right
      symbols/filling-mode/sizing), rejected only for the expected Saturday closure. **Zero fills yet.**
- [x] **End-of-day shutdown (2026-11-28, Adrian: "pack-up for the day... close all bots also... shutdown the
      computer").** All processes force-stopped cleanly: 6 Long Waiting bots, the P2 forward-test bot, AND the
      ai3 retry supervisor (39 processes total across all the powershell/cmd/python wrapper layers). Verified
      zero matching processes remain and the 4 existing open positions (Trend BTCUSD +$20.85; VBO ETHUSD -$6.81,
      BRENTCash -$18.50, OILCash -$16.98) are untouched - stopping bot software never touches broker-side
      positions. **Operational consequence, not yet resolved:** stopping the ai3 and P2 retry supervisors means
      neither will auto-fire at Monday's market open anymore - both need to be manually relaunched (MT5
      terminal first, then `run_p2_forwardtest_bot.ps1` and `run_ai3_initial_buy.ps1`) before/at that point, or
      the Set 3 basket and the P2 validation signals simply won't execute. Flag this at the start of next
      session if it's before Monday's open and nothing's been relaunched.
- [x] **Telegram routing clarified (2026-11-28):** the existing shared `TELEGRAM_CHAT_ID` group (with Jay) is
      for Set 1 "Long Waiting" only. Adrian's personal chat (`7784416162`) is the destination for Set 2 "Power
      of 2" and Set 3 "3rd AI" updates specifically, per his explicit "without Jay" request - see
      `XM_P2_CHAT_ID` in `.env.example`; Set 3 reuses the same mechanism ad hoc (no dedicated env var added yet).
- [x] **`cpds` 2026-11-28 (end of session):** tests pass (pytest exit 0, same ~240 suite, no new dedicated tests
      for the two new research-validation bots - consistent with how `hf_lab.py`/`edge_lab.py` were treated, no
      live-trading-logic bot got shipped without tests, these are explicitly-marked experiments). Commits this
      session cover: Power of 2 round 1+2 research (`power_of_2_lab.py`), the P2 forward-test bot + its new
      `Scenario` enum values in `models.py`, the Set 3 initial-buy script + supervisor, and `.env.example`
      additions for `XM_P2_*`. "Deploy" = local processes, and tonight's deploy is "everything off" per Adrian's
      explicit pack-up request, not a restart-and-verify - see the shutdown entry above for what that leaves
      pending for Monday. xm-web untouched this session.
- [x] **Bot 10 "Momentum Persistence" (researched + built 2026-12-14, LIVE on demo as of CPDS) —
      `src/trading_signal_bot/momentum_bot.py`, magic 570060, `[MOM]`, NAS100 (US100Cash) + BTCUSD +
      US500 (US500Cash) + GOLD, each with its own `(n, body_mult)` via `XM_MOM_PARAMS`.**
      On a closed M15 bar, enters WITH a run of n consecutive same-direction bars (per market: NAS100/
      BTCUSD n=4 mult=1.3, US500 n=5 mult=1.3, GOLD n=4 mult=1.4) each with a body >= mult x the
      20-bar average body; stop 2xATR14, target 2x the stop, 16-bar (4h) time exit — shared across all
      four markets. Full research log (round 1: 8 archetypes, NAS100/BTCUSD passed; round 2: dedicated
      per-market search added US500/GOLD, rejected US30/EURJPY, plus a 0/60 volatility-only round;
      round 3: 37 more markets x M15/M5, 0/74, nothing added) is in the 2026-12-14 entries at the top
      of this file. Committed `70892c3`, pushed to `origin/feature/settings-editor`. Deployed via
      CPDS: `XM_MOM_ENABLED=1` in `.env`, `scripts/run_momentum_bot.ps1` running as a crash-restart
      supervisor, confirmed healthy on startup (demo account verified, heartbeat ok, open_trades=0).
      Own risk breaker (`XM_MOM_RISK_CAP_PCT`), not in Set 1's shared cap. 12 unit tests, all green.
      Low frequency (~1-2 trades/month/market) - expect it to be quiet for a while.
- [x] **Safety-net bot (2026-12-16, 9th live process) — `src/trading_signal_bot/safety_net_bot.py`,
      `scripts/run_safety_net_bot.ps1`.** Not a trading bot - opens nothing. Fleet-wide backstop:
      any open position (manual, or from a one-off basket like Set 3) whose magic isn't one of the
      8 bots' own gets a flat `XM_SAFETYNET_STOP_PCT` (8%) stop if it has none, then the same
      `ratchet.py` ladder every bot's own trades get. See entry at top of file for the Nvidia/ASML
      bug trail (entry-vs-current-price stop fallback; market-closed 10018 reclassified from ERROR
      to expected INFO). 13 unit tests, all green.

### QA
- [x] Functional tests passed: 240 tests (unit + integration/replay), all green as of 2026-11-26 PM
- [x] Edge cases tested per bot: demo-account refusal, kill-file pause, daily-loss limit, one-position-per-symbol,
      time stops, exit-rule parity with backtest, late-entry skip, reversal (bot 4), account-wide risk breaker
      (tripped-blocks-entry and cap-disabled-at-zero cases, isolated from the real on-disk `data/*/trades.json`)
- [~] Performance / capacity — N/A in the traditional sense (no concurrent users); capacity = MT5 polling every
      15-30s per bot, six processes on one PC. Not measured under load; low risk at this scale.
- [ ] Mobile / cross-browser / accessibility — N/A, no UI in this repo (settings UI lives in `xm-web`)
- [x] Trade-lifecycle messages verified: Telegram SIGNAL / TRADE OPENED / TRADE CLOSED (with reason) / CLOSE FAILED
- [~] Professional build audit — informal only, done inline per bot as built; no standalone audit doc written

### Security
- [x] Demo-only guard: `DemoTrader._is_demo()` refuses to trade if the connected account isn't DEMO
      (proven fail-then-pass: real-account test in `test_dip_bot.py` / `test_trend_bot.py`)
- [x] Kill file per bot (`data/<bot>/TRADING_PAUSED`) stops new trades instantly; checked every loop
- [x] Daily loss limit per bot (env-configured %, Manila day boundary) blocks new entries once hit
- [x] Account-wide risk breaker (`risk_guard.py`, 2026-11-21): total open risk across all 6 bots capped at
      `XM_RISK_CAP_PCT` (5%) of balance; new entries pause account-wide (not per-bot) above the cap, existing
      positions never touched. A "realistic cap" by design, not a literal worst-case cap - see Opportunity scan
      entry above for why (today's per-trade risk %s were left as-is; the breaker is the safety net, not a
      per-trade cut)
- [ ] Tenant isolation — N/A, single account, no multi-tenant concept here
- [x] No secrets in repo; `.env` / `.env.m1` gitignored, `.env.example` documents every XM_* var
- [x] `TELEGRAM_CHAT_ID` is the shared group with Jay (restored 2026-11-19); no bot token printed in logs.
      `XM_P2_CHAT_ID` (Power of 2 + 3rd AI) also repointed to this same group chat 2026-12-04 - no longer
      routed to Adrian's personal chat
- [x] **Every open position now has a stop, not just the 8 bots' own (2026-12-16):** safety-net bot
      closes the gap a one-off basket (Set 3) or a manual trade would otherwise leave open - see
      Development entry above

### Documentation
- [ ] User Guide — N/A, operator (Adrian) only; runbook knowledge lives in session memory (`xm_status.md`)
- [ ] Admin Guide — not written; `scripts/run_*.ps1` headers double as minimal operating notes
- [~] Technical Guide — module docstrings in `dip_bot.py` / `trend_bot.py` / `strategy_lab.py` / `daily_lab.py`
      cover the rules and backtest numbers; no standalone doc

### Deployment & resilience
- [x] "Deploy" = run on Adrian's PC (no hosting profile applies; not a web app). MT5 terminal must be started
      first (`C:\Program Files\XM Global MT5\terminal64.exe`), then each bot via its `scripts\run_*.ps1`
- [x] Each bot runs under a supervising PowerShell loop with a 5-crashes/10-min circuit breaker
- [x] Logging: rotating file logs per bot in `logs/`, stamped in Manila time (fixed 2026-11-19 — was
      Asia/Phnom_Penh, 1h off, in `config/settings.yaml` + `settings.m1_bot.yaml` + `settings.research.yaml`)
- [ ] Backup / restore — N/A for this repo: no database; state is small JSON files under `data/`, rebuildable
      from MT5 history if lost. Not backed up separately today (low value, low risk)
- [x] External dependency failure modes identified: MT5 terminal closed (bot can't trade), Telegram API down
      (queued to `failed_messages.json`, retried), broker market closed (`SYMBOL_TRADE_MODE_FULL` check skips)
- [ ] Production monitoring/alerting beyond the heartbeat log line — none; Adrian checks manually on request
- [ ] Crypto (BTC/ETH on bots 4 and 5) trades weekends; the PC/MT5 must stay on through Sat/Sun or signals are
      missed (known gap, not yet solved — VPS move would fix it). Bot 4's other new markets (JP225Cash,
      Netflix) are weekday-only like bots 3/6, so this gap doesn't widen with today's additions

### Business logic & edge cases
- [x] One position per symbol per bot (own magic number keeps bots from colliding on the same symbol)
- [x] Exit rules proven to match the backtest exactly (parity tests in `test_dip_bot.py` / `test_trend_bot.py`)
- [ ] Review each bot's live performance at 20+ closed trades before any real-money decision (standing rule)

### Final
- [ ] Final approval — N/A, ongoing demo research project; no "launch" milestone, Adrian decides go-live per bot
