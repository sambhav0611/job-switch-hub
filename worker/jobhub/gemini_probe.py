"""Show which Gemini models the app will use.   python -m worker.jobhub.gemini_probe [--test]
Lists the models your key can call, the preference chain resolved against them (best first), and which are resting
after a quota hit. --test sends one tiny request to each model in the chain (this uses a little of each daily quota)."""
from __future__ import annotations

import os
import sys
import time

import requests

from . import modelpool


def main() -> int:
    key = os.environ.get("GEMINI_API_KEY", "")
    if not key:
        print("GEMINI_API_KEY is not set (run: set -a; . /etc/jobhub.env; set +a)")
        return 2
    avail = modelpool.list_models(requests, key)
    print(f"{len(avail)} models on this key can generateContent")
    chain = modelpool.resolve(avail)
    by_id = {m["id"]: m["displayName"] for m in avail}
    state = modelpool.State()
    print("\nChain used by the app (best first):")
    for i, m in enumerate(chain, 1):
        rest = state.cooling(m)
        print(f"  {i}. {m}  ({by_id[m]})" + (f"  RESTING {int(rest // 60)} min" if rest else ""))
    missing = [p for p in modelpool.PREFERENCE if modelpool.norm(p) not in {modelpool.norm(by_id[m]) for m in chain}
               and not any(modelpool.resolve(avail, [p]))]
    if missing:
        print("\nPreferred but not on this key:", ", ".join(missing))
        for fam in ("gemma", "hydrogen"):
            print(f"  ids on the key containing '{fam}':", ", ".join(f"{i} ({d})" for i, d in by_id.items() if fam in i.lower()) or "none")
    if not chain:
        print("\nNothing matched. Models on the key:", ", ".join(sorted(by_id)))
        return 1
    if "--test" in sys.argv:
        print("\nTest request to each model:")
        for m in chain:
            t0 = time.monotonic()
            x = requests.post(f"{modelpool.BASE}/models/{m}:generateContent", headers={"x-goog-api-key": key}, timeout=60,
                              json={"contents": [{"parts": [{"text": "Reply with the word ok."}]}]})
            print(f"  {m}: HTTP {x.status_code} in {time.monotonic() - t0:.1f}s" + ("" if x.ok else f"  {x.text[:100]!r}"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
