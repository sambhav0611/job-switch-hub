"""Can this machine (e.g. a GitHub Actions runner) scrape LinkedIn guest search?

Mimics a real run: paced requests with backoff, like the production worker.
Run:  python -m worker.jobhub.probe
Exit code 0 = works, 1 = blocked or parsing broke.
"""
import sys

from . import linkedin as li

PROBES = [
    ("India / big tech style", "\"software engineer\" OR SDE", "102713980"),
    ("Dubai / UAE", "\"software engineer\"", "104305776"),
]


def main() -> int:
    client = li.PoliteClient()
    ok = True
    for name, kw, geo in PROBES:
        try:
            jobs = client.search(li.build_search_params(kw, geo_id=geo, max_age_seconds=7 * 86400))
            print(f"[{'OK' if jobs else 'EMPTY'}] {name}: {len(jobs)} jobs")
            for j in jobs[:3]:
                print(f"    {j.job_id} | {j.title} | {j.company} | {j.location}")
            if not jobs:
                ok = False
                continue
            d = client.posting(jobs[0])
            print(f"    posting description chars: {len(d['description'])}, closed={d['closed']}")
            ok = ok and len(d["description"]) > 100
        except li.Blocked as e:
            print(f"[BLOCKED] {name}: {e}")
            ok = False
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
