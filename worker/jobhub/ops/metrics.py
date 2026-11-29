"""Resource logger + idle-risk report (Oracle reclaims Always Free VMs that stay idle).

Oracle deems an instance idle when, over 7 days, CPU p95 < 20% AND network < 20%
(AND memory < 20% on A1 shapes). Being above the threshold on any one metric avoids it.

  python -m worker.jobhub.ops.metrics sample    # cron, every minute
  python -m worker.jobhub.ops.metrics report    # prints 7-day p95s and the verdict
"""
from __future__ import annotations

import csv
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

DATA_DIR = Path(os.environ.get("JOBHUB_DATA", Path.home() / "jobhub-data"))
CSV_PATH = DATA_DIR / "metrics.csv"
FIELDS = ["ts", "cpu", "mem", "net_mbps"]
THRESHOLD = 20.0
KEEP_DAYS = 14


def sample(interval: float = 3.0) -> dict:
    import psutil

    n1 = psutil.net_io_counters()
    cpu = psutil.cpu_percent(interval=interval)
    n2 = psutil.net_io_counters()
    mbps = ((n2.bytes_sent + n2.bytes_recv) - (n1.bytes_sent + n1.bytes_recv)) * 8 / interval / 1e6
    return {"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"), "cpu": round(cpu, 1),
            "mem": round(psutil.virtual_memory().percent, 1), "net_mbps": round(mbps, 3)}


def append(row: dict, path: Path = CSV_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    new = not path.exists()
    with path.open("a", newline="") as f:
        w = csv.DictWriter(f, FIELDS)
        if new:
            w.writeheader()
        w.writerow(row)


def read(path: Path = CSV_PATH, days: int = 7, now: datetime | None = None) -> list[dict]:
    if not path.exists():
        return []
    cutoff = (now or datetime.now(timezone.utc)) - timedelta(days=days)
    out = []
    with path.open() as f:
        for r in csv.DictReader(f):
            try:
                if datetime.fromisoformat(r["ts"]) >= cutoff:
                    out.append({"cpu": float(r["cpu"]), "mem": float(r["mem"]), "net_mbps": float(r["net_mbps"])})
            except (ValueError, KeyError):
                continue
    return out


def percentile(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    v = sorted(values)
    k = (len(v) - 1) * p / 100
    lo, hi = int(k), min(int(k) + 1, len(v) - 1)
    return v[lo] + (v[hi] - v[lo]) * (k - lo)


def report(rows: list[dict], nic_mbps: float = 480.0, margin: float = 5.0) -> dict:
    cpu95 = percentile([r["cpu"] for r in rows], 95)
    mem95 = percentile([r["mem"] for r in rows], 95)
    net95 = percentile([r["net_mbps"] for r in rows], 95) / nic_mbps * 100
    # Safe if ANY metric clears the threshold with a margin.
    safe = max(cpu95, mem95, net95) >= THRESHOLD + margin
    return {"samples": len(rows), "cpu_p95": round(cpu95, 1), "mem_p95": round(mem95, 1),
            "net_p95_pct": round(net95, 2), "idle_risk": not safe}


def prune(path: Path = CSV_PATH, days: int = KEEP_DAYS) -> None:
    if not path.exists():
        return
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    with path.open() as f:
        keep = [r for r in csv.DictReader(f) if _ok(r, cutoff)]
    with path.open("w", newline="") as f:
        w = csv.DictWriter(f, FIELDS)
        w.writeheader()
        w.writerows(keep)


def _ok(r: dict, cutoff: datetime) -> bool:
    try:
        return datetime.fromisoformat(r["ts"]) >= cutoff
    except (ValueError, KeyError):
        return False


def main(argv: list[str]) -> int:
    cmd = argv[1] if len(argv) > 1 else "report"
    if cmd == "sample":
        append(sample())
        if datetime.now().minute == 0 and datetime.now().hour == 3:
            prune()
        return 0
    if cmd == "report":
        r = report(read())
        print(r)
        print("VERDICT:", "IDLE RISK, keepalive needed" if r["idle_risk"] else "OK, above Oracle's idle threshold")
        return 1 if r["idle_risk"] else 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
