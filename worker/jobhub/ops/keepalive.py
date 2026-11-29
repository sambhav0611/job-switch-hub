"""Burn CPU only when the 7-day report says Oracle might call this VM idle.

  python -m worker.jobhub.ops.keepalive --minutes 25 [--force]

Cron runs it a few times a day. Each run skips itself when the rolling CPU p95
is already comfortably above the idle threshold, so it never wastes CPU.
Runs at nice 19 so it never slows the scraper.
"""
from __future__ import annotations

import argparse
import multiprocessing as mp
import os
import time

from . import metrics


def needed(rows: list[dict] | None = None) -> bool:
    rows = metrics.read() if rows is None else rows
    return len(rows) < 60 or metrics.report(rows)["idle_risk"]


def _burn(seconds: float) -> None:
    end = time.monotonic() + seconds
    x = 0
    while time.monotonic() < end:
        x = (x * 31 + 7) % 1000003


def run(minutes: float, cores: int) -> None:
    try:
        os.nice(19)
    except OSError:
        pass
    procs = [mp.Process(target=_burn, args=(minutes * 60,)) for _ in range(cores)]
    for p in procs:
        p.start()
    for p in procs:
        p.join()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--minutes", type=float, default=25)
    ap.add_argument("--cores", type=int, default=max(1, (os.cpu_count() or 1)))
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args()
    if not a.force and not needed():
        print("keepalive: CPU p95 already above threshold, skipping")
        return 0
    print(f"keepalive: burning {a.cores} core(s) for {a.minutes} min")
    run(a.minutes, a.cores)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
