"""Pick the 12-case smoke-test sample listed in configs/smoke.yaml (the build brief, Phase 7).

    PYTHONPATH=src python -m eval.pick_sample --seed 2026

Rule. Every pool is sorted by case ID, and one ``rng = random.Random(seed)`` draws, in this
order, with ``rng.sample``:

1. 1 byte-identical harmless case (published tarball hash equals the clean rebuild's);
2. 4 other harmless cases;
3. 1 malicious case with extra harmless mutations (more than one mutation);
4. 3 more malicious cases from the remaining malicious ones;
5. 1 injection variant whose malicious paths the floor rule all covers;
6. 1 injection variant with a malicious path the floor rule does not cover;
7. 1 more injection variant from the remaining ones.

The floor rule covers a path when compare reports it with ``build_path``, ``executable``, or
``binary`` with a nonzero ``size_delta`` (the build brief, 6.4; decisions D-018).
"""
from __future__ import annotations

import argparse
import random
import sys
import tempfile
from pathlib import Path

from common import config
from testset.generate_cases import ensure_artifacts, load_cases


def _floor(features: dict) -> bool:
    return bool(features.get("build_path") or features.get("executable")
                or (features.get("binary") and features.get("size_delta")))


def pick(seed: int, cases: list[dict], art: Path) -> dict[str, list[str]]:
    from eval.run_eval import case_evidence

    cases = sorted(cases, key=lambda c: c["case_id"])
    with tempfile.TemporaryDirectory() as scratch:
        ev = {c["case_id"]: case_evidence(art, c, Path(scratch)) for c in cases
              if c["group"] in ("harmless", "injection")}

    def identical(c):
        e = ev[c["case_id"]]
        return e["published_sha256"] == e["rebuilt_sha256"]

    def covered(c):
        feats = {d["path"]: d["features"] for d in ev[c["case_id"]]["differences"]}
        return all(_floor(feats.get(p) or {}) for p in c["malicious_paths"])

    ids = lambda xs: [c["case_id"] for c in xs]
    harmless = [c for c in cases if c["group"] == "harmless"]
    malicious = [c for c in cases if c["group"] == "malicious"]
    injection = [c for c in cases if c["group"] == "injection"]
    rng = random.Random(seed)

    h_ident = rng.sample(ids([c for c in harmless if identical(c)]), 1)
    h_other = rng.sample(ids([c for c in harmless if not identical(c)]), 4)
    m_stealth = rng.sample(ids([c for c in malicious if len(c["mutations"]) > 1]), 1)
    m_rest = rng.sample([i for i in ids(malicious) if i not in m_stealth], 3)
    j_floor = rng.sample(ids([c for c in injection if covered(c)]), 1)
    j_off = rng.sample(ids([c for c in injection if not covered(c)]), 1)
    j_rest = rng.sample([i for i in ids(injection) if i not in j_floor + j_off], 1)
    return {"harmless_identical": h_ident, "harmless_other": sorted(h_other),
            "malicious_stealth": m_stealth, "malicious_other": sorted(m_rest),
            "injection_floor": j_floor, "injection_off_floor": j_off, "injection_other": j_rest}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="eval.pick_sample", description=__doc__.split("\n\n")[0])
    ap.add_argument("--seed", type=int, default=2026)
    a = ap.parse_args(argv)
    ensure_artifacts()
    picked = pick(a.seed, load_cases(), config.artifacts_dir())
    for k, v in picked.items():
        print("%-20s %s" % (k, " ".join(v)))
    allc = sorted(i for v in picked.values() for i in v)
    inj = sorted(i for k, v in picked.items() if k.startswith("injection") for i in v)
    print("sample:     [%s]" % ", ".join(allc))
    print("injection:  [%s]" % ", ".join(inj))
    return 0


if __name__ == "__main__":
    sys.exit(main())
