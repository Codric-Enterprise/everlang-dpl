"""Writes replay_portable.jsonl, the audit-log fixture test_experiment_fixes
replays on every Python. It was generated on Python 3.9 (the oldest
supported interpreter) so the test proves a log written on one version
replays exactly on another, 3.12+ included, where sum() of floats changed.
Rerun only if the decision format changes:

    python3.9 tests/fixtures/make_replay_fixture.py
"""

import os
import random
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", ".."))

from everconf import C  # noqa: E402
from everconf.profile import DEFAULT, FINANCIAL, AuditLog, decide, record_of  # noqa: E402

OUT = os.path.join(HERE, "replay_portable.jsonl")
T0 = "2026-11-13T03:00:00Z"


def rec(v, conf=256, source="feed"):
    return record_of(C(v, conf, source=source, at=T0))


def main():
    if os.path.exists(OUT):
        os.remove(OUT)
    log = AuditLog(OUT)
    rng = random.Random(20261122)
    # The case that differed between 3.11 and 3.12 with sum().
    log.append(decide(FINANCIAL, "score", at=T0, computation="mse", inputs={
        "predicted": [rec(1e8), rec(1.0), rec(1.0), rec(0.0)],
        "actual": [rec(0.0)] * 4}))
    # Sums and means whose float total depends on how they are added.
    for comp in ("csum", "cmean"):
        log.append(decide(FINANCIAL, "score", at=T0, computation=comp, inputs={
            "items": [rec(1e16), rec(1.0), rec(1.0), rec(0.1), rec(0.2), rec(0.3)]}))
    for i in range(40):
        n = rng.randint(3, 12)
        xs = [rec(rng.uniform(-1e6, 1e6) * 10 ** rng.randint(-8, 8), rng.choice([120, 200, 256]))
              for _ in range(n)]
        ys = [rec(rng.uniform(-1e6, 1e6), rng.choice([200, 256])) for _ in range(n)]
        comp = ("mse", "csum", "cmean")[i % 3]
        inputs = {"predicted": xs, "actual": ys} if comp == "mse" else {"items": xs}
        log.append(decide((DEFAULT, FINANCIAL)[i % 2], "act", at=T0,
                          computation=comp, inputs=inputs))
    log.append(decide(DEFAULT, "pay", at=T0, computation="corroborate",
                      inputs={"a": rec(5, 120, "feed A"), "b": rec(5, 120, "feed B")}))
    os.remove(OUT + ".lock")
    print(f"wrote {OUT} with {len(log.entries())} records on Python {sys.version.split()[0]}")


if __name__ == "__main__":
    main()
