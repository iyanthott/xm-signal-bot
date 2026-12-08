"""Per-bot P&L report (closed vs. still-open), sent as a monospace table to Telegram.

Closed figures come from real MT5 deal history for the requested period; open figures are
today's live floating P&L on every position, regardless of period. Four cadences share this
one script via --period; each is wired to its own Windows Scheduled Task (XM-DailyReport,
XM-WeeklyReport, XM-MonthlyReport, XM-YearlyReport), all at 08:00 Manila (the PC clock already
is Asia/Manila, no DST, so no conversion is needed):
    daily   -> previous full calendar day
    weekly  -> previous full Mon-Sun week
    monthly -> previous full calendar month
    yearly  -> previous full calendar year

Run manually:
    poetry run python scripts/pnl_report.py --period daily             # sends to Telegram
    poetry run python scripts/pnl_report.py --period monthly --dry-run # print only
"""

from __future__ import annotations

import argparse
import os
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import requests
from dotenv import load_dotenv

MANILA = ZoneInfo("Asia/Manila")

MAGIC_LABEL = {
    570033: "Dip",
    570034: "Trend",
    570035: "VBO",
    570036: "CBO",
    570037: "FBD",
    570038: "GAP",
    570039: "Goldmine",
    570040: "P2-bb_breakout",
    570041: "P2-session_overlap",
    570042: "P2-donchian_scalp",
}

# Fixed display order; any bot with zero in both columns for a run is omitted from its table.
ORDER = [
    "Trend", "Goldmine", "P2-donchian_scalp", "P2-bb_breakout", "P2-session_overlap",
    "VBO", "3rd AI", "Dip", "CBO", "FBD", "GAP",
]


def label_for(magic: int) -> str | None:
    """None for anything outside the live fleet (retired bots 570031/570032, manual tickets,
    etc.) - deliberately excluded so a stray old deal doesn't pollute the report, same call
    the original weekly_report.py made."""
    if magic in MAGIC_LABEL:
        return MAGIC_LABEL[magic]
    if 570050 <= magic <= 570057:
        return "3rd AI"
    return None


def period_window(period: str, now_manila: datetime) -> tuple[datetime, datetime, str]:
    """Returns (start, end) in Manila tz, plus a human label, for the *previous completed* period."""
    today = now_manila.date()
    if period == "daily":
        end = datetime.combine(today, datetime.min.time(), tzinfo=MANILA)
        start = end - timedelta(days=1)
        label = f"Daily — {start.date()}"
    elif period == "weekly":
        monday_this_week = today - timedelta(days=today.weekday())
        end = datetime.combine(monday_this_week, datetime.min.time(), tzinfo=MANILA)
        start = end - timedelta(days=7)
        label = f"Weekly — {start.date()} to {(end - timedelta(days=1)).date()}"
    elif period == "monthly":
        first_of_this_month = today.replace(day=1)
        end = datetime.combine(first_of_this_month, datetime.min.time(), tzinfo=MANILA)
        start_date = (first_of_this_month - timedelta(days=1)).replace(day=1)
        start = datetime.combine(start_date, datetime.min.time(), tzinfo=MANILA)
        label = f"Monthly — {start.strftime('%B %Y')}"
    elif period == "yearly":
        jan1_this_year = date(today.year, 1, 1)
        end = datetime.combine(jan1_this_year, datetime.min.time(), tzinfo=MANILA)
        start = datetime.combine(date(today.year - 1, 1, 1), datetime.min.time(), tzinfo=MANILA)
        label = f"Yearly — {start.year}"
    else:
        raise ValueError(period)
    return start, end, label


def build_report(period: str) -> str:
    import MetaTrader5 as mt5  # noqa: N813  (local import: only needed when actually running)

    if not mt5.initialize():
        raise SystemExit(f"MT5 initialize failed: {mt5.last_error()}")

    now_manila = datetime.now(MANILA)
    start_m, end_m, period_label = period_window(period, now_manila)
    start_utc, end_utc = start_m.astimezone(timezone.utc), end_m.astimezone(timezone.utc)

    deals = mt5.history_deals_get(start_utc, end_utc) or []
    closed: dict[str, float] = defaultdict(float)
    for d in deals:
        if d.entry != mt5.DEAL_ENTRY_OUT:
            continue
        label = label_for(d.magic)
        if label is None:
            continue
        closed[label] += d.profit + d.swap + d.commission

    positions = mt5.positions_get() or []
    open_pnl: dict[str, float] = defaultdict(float)
    for p in positions:
        label = label_for(p.magic)
        if label is None:
            continue
        open_pnl[label] += p.profit + p.swap

    acc = mt5.account_info()
    mt5.shutdown()

    all_bots = ORDER + [b for b in set(closed) | set(open_pnl) if b not in ORDER]
    rows = []
    total_closed = total_open = 0.0
    for b in all_bots:
        c, o = closed.get(b, 0.0), open_pnl.get(b, 0.0)
        if c == 0.0 and o == 0.0:
            continue
        total_closed += c
        total_open += o
        rows.append((b, c, o, c + o))

    name_w = max([len("TOTAL")] + [len(r[0]) for r in rows]) if rows else len("TOTAL")
    col_w = 10

    def fmt_row(name: str, c: float, o: float, t: float) -> str:
        return f"{name:<{name_w}} {c:>+{col_w}.2f} {o:>+{col_w}.2f} {t:>+{col_w}.2f}"

    table_lines = [
        f"{'Bot':<{name_w}} {'Closed':>{col_w}} {'Open':>{col_w}} {'Total':>{col_w}}",
        "-" * (name_w + 3 * col_w + 3),
    ]
    table_lines += [fmt_row(*r) for r in rows]
    table_lines.append("-" * (name_w + 3 * col_w + 3))
    table_lines.append(fmt_row("TOTAL", total_closed, total_open, total_closed + total_open))
    table = "\n".join(table_lines)

    text = (
        f"<b>XM Bots P&amp;L — {period_label}</b>\n"
        f"As of {now_manila.strftime('%Y-%m-%d %H:%M')} Manila\n"
        f"Closed = period above | Open = unrealized right now\n\n"
        f"<pre>{table}</pre>\n"
        f"Balance ${acc.balance:,.2f}  Equity ${acc.equity:,.2f}"
    )
    return text


def send_telegram(html_text: str) -> None:
    token = os.environ["TELEGRAM_BOT_TOKEN"]
    chat_id = os.environ["TELEGRAM_CHAT_ID"]
    resp = requests.post(
        f"https://api.telegram.org/bot{token}/sendMessage",
        json={"chat_id": chat_id, "text": html_text, "parse_mode": "HTML"},
        timeout=15,
    )
    resp.raise_for_status()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--period", choices=["daily", "weekly", "monthly", "yearly"], default="daily")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    load_dotenv(Path(__file__).parent.parent / ".env")
    report_text = build_report(args.period)
    print(report_text)
    if not args.dry_run:
        send_telegram(report_text)
