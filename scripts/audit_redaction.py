"""Audit a saved snapshot's redaction: what was caught, and what MIGHT have been missed.

Prints paths and key names only, never values. Run it on every new project you tour:
new resource types can hide secrets in new places. Each real miss becomes a test in
tests/test_redact.py and a rule in app/redact.py.

Usage: .venv/bin/python -m scripts.audit_redaction [.cache/snapshot-<project>.json]
"""

import json
import re
import sys
from collections import Counter
from pathlib import Path

from app.redact import REDACTED

# Heuristics for "this unredacted string deserves a human look". Deliberately broad.
# (?<!de)script: "description" contains the letters "script" but isn't one.
SUSPICIOUS_PATH = re.compile(r"((?<!de)script|user-?data|secret|passw|token|credential|substitutions\._)", re.I)
SUSPICIOUS_VALUE = re.compile(r"(passw|secret|token|api[-_]?key|BEGIN .*KEY|://[^/@\s]+:[^/@\s]+@)", re.I)
# Kept on purpose: env var NAMES (their values are redacted) are useful and not secret.
INTENTIONALLY_KEPT = re.compile(r"env\[\]\.name$")


def _leaves(value, path=""):
    """Yield (path, string) for every string in a nested config; list indices become []."""
    if isinstance(value, dict):
        for k, v in value.items():
            yield from _leaves(v, f"{path}.{k}" if path else k)
    elif isinstance(value, list):
        for v in value:
            yield from _leaves(v, f"{path}[]")
    elif isinstance(value, str):
        yield path, value


def main() -> None:
    files = sys.argv[1:] or sorted(str(p) for p in Path(".cache").glob("snapshot-*.json"))
    for file in files:
        snap = json.loads(Path(file).read_text())
        print(f"== {file}")

        caught = Counter(
            (r["asset_type"].rsplit("/", 1)[-1], re.sub(r"\[\d+\]", "[]", p))
            for r in snap["resources"] for p in r["redacted_paths"]
        )
        print(f"Caught: {sum(caught.values())} values")
        for (t, p), n in caught.most_common(15):
            print(f"  {n:>5}  {t:<20} {p}")

        review = Counter()
        for r in snap["resources"]:
            t = r["asset_type"].rsplit("/", 1)[-1]
            for path, val in _leaves(r["config"]):
                if REDACTED in val or INTENTIONALLY_KEPT.search(path):
                    continue
                if SUSPICIOUS_PATH.search(path) or SUSPICIOUS_VALUE.search(val):
                    review[(t, path)] += 1
        print(f"\nReview by hand (unredacted, looks sensitive): {sum(review.values())}")
        for (t, p), n in review.most_common(25):
            print(f"  {n:>5}  {t:<20} {p}")
        if not review:
            print("  (nothing flagged)")


if __name__ == "__main__":
    main()
