"""Business-day arithmetic (IST calendar), driven by the Config sendDays / holidays."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))


def today(now: datetime | None = None) -> date:
    return (now or datetime.now(IST)).date()


def parse_list(v, default: str) -> list[str]:
    s = str(v if v not in (None, "") else default).strip()
    if s.endswith(".0"):
        s = s[:-2]
    if s.isdigit() and len(s) > 1:  # Sheets turned "1,2,3,4,5" into 12345
        s = ",".join(c for c in s if c != "0")
    return [x.strip() for x in s.replace(";", ",").replace(" ", ",").split(",") if x.strip()]


def send_days(cfg: dict) -> set[int]:
    """Config uses 0=Sun..6=Sat; returns Python weekday numbers (Mon=0)."""
    return {(int(d) - 1) % 7 for d in parse_list(cfg.get("sendDays"), "1,2,3,4,5")}


def holidays(cfg: dict) -> set[date]:
    out = set()
    for h in parse_list(cfg.get("holidays"), ""):
        try:
            out.add(date.fromisoformat(h))
        except ValueError:
            pass
    return out


def is_business_day(d: date, cfg: dict) -> bool:
    return d.weekday() in send_days(cfg) and d not in holidays(cfg)


def add_business_days(d: date, n: int, cfg: dict) -> date:
    step = 0
    guard = 0
    while step < n and guard < 400:
        d += timedelta(days=1)
        guard += 1
        if is_business_day(d, cfg):
            step += 1
    return d


def next_business_day(d: date, cfg: dict) -> date:
    guard = 0
    while not is_business_day(d, cfg) and guard < 400:
        d += timedelta(days=1)
        guard += 1
    return d


def followup_gap(cfg: dict, mails_sent: int) -> int:
    """Business days to wait after mail number `mails_sent` of a thread."""
    mx = int(float(cfg.get("maxMailsPerRecruiter") or 5))
    if mails_sent >= mx:
        return int(float(cfg.get("exhaustAfterDays") or 7))
    gaps = [int(float(g)) for g in parse_list(cfg.get("followupGapDays"), "2,3,5") if float(g) > 0]
    return gaps[mails_sent - 1] if mails_sent - 1 < len(gaps) else gaps[-1]


def window_problem(now: datetime, cfg: dict) -> str:
    """Why sending is closed right now ('' when open)."""
    if in_send_window(now, cfg):
        return ""
    now = now.astimezone(IST) if now.tzinfo else now
    if not is_business_day(now.date(), cfg):
        return f"{now.strftime('%A')} is not a send day (sendDays={cfg.get('sendDays') or '1,2,3,4,5'}, holidays={cfg.get('holidays') or '-'})"
    return f"{now.strftime('%H:%M')} IST is outside the send window {cfg.get('sendWindowStart') or '09:00'}-{cfg.get('sendWindowEnd') or '18:30'}"


def in_send_window(now: datetime, cfg: dict) -> bool:
    if str(cfg.get("ignoreSendWindow", "")).strip().upper() in ("Y", "TRUE", "YES"):
        return True
    now = now.astimezone(IST) if now.tzinfo else now
    if not is_business_day(now.date(), cfg):
        return False

    def mins(v, d):
        t = str(v).strip().upper()
        try:
            if ":" not in t:
                return round(float(t) * 1440) if 0 <= float(t) <= 1 else d  # Sheets time serial, e.g. 0.7708
            h, m = (t.replace("AM", "").replace("PM", "").split(":") + ["0"])[:2]
            h = int(h) % 12 + (12 if t.endswith("PM") else 0) if ("AM" in t or "PM" in t) else int(h)
            return h * 60 + int(m)
        except ValueError:
            return d

    cur = now.hour * 60 + now.minute
    return mins(cfg.get("sendWindowStart"), 540) <= cur <= mins(cfg.get("sendWindowEnd"), 1110)
