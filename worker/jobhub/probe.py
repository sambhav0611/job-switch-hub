"""Can this machine (e.g. a GitHub Actions runner) scrape LinkedIn guest search?

Run:  python -m worker.jobhub.probe
Exit code 0 = works, 1 = blocked or parsing broke.
"""
import sys

import requests

from . import linkedin as li

PROBES = [
    ("India / big tech style", "\"software engineer\" OR SDE", "102713980"),
    ("Dubai / UAE", "\"software engineer\"", "104305776"),
]


def main() -> int:
    ok = True
    s = requests.Session()
    for name, kw, geo in PROBES:
        try:
            jobs = li.search(s, li.build_search_params(kw, geo, 7 * 86400))
        except li.Blocked as e:
            print(f"[BLOCKED] {name}: {e}")
            ok = False
            continue
        print(f"[{'OK' if jobs else 'EMPTY'}] {name}: {len(jobs)} jobs")
        for j in jobs[:3]:
            print(f"    {j.job_id} | {j.title} | {j.company} | {j.location}")
        if not jobs:
            ok = False
            continue
        try:
            d = li.fetch_description(s, jobs[0].job_id, delay=40)
            print(f"    description chars: {len(d['description'])}, closed={d['closed']}")
            ok = ok and len(d["description"]) > 100
        except li.Blocked as e:
            print(f"[BLOCKED] posting page: {e}")
            ok = False
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
