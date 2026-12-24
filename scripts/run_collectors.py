"""Phase 2: run all collectors against a project, print a summary, save the snapshot as JSON.

Usage (from the projecttour folder):
    .venv/bin/python -m scripts.run_collectors                  # TARGET_PROJECT_ID from .env
    .venv/bin/python -m scripts.run_collectors --project other  # tour another project
"""

import argparse
import json
from collections import Counter
from pathlib import Path

from app.collectors import collect_snapshot
from app.config import Settings


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--project", help="project to collect (default: TARGET_PROJECT_ID)")
    args = parser.parse_args()

    settings = Settings.from_env(target_project=args.project)
    print(f"Collecting {settings.target_project} (read-only)...\n")
    snap = collect_snapshot(settings)

    print("Collector reports")
    for r in snap.reports:
        print(f"  {'OK  ' if r.ok else 'FAIL'} {r.collector:<10} {r.items:>5} items  {r.seconds:>5}s")
        for w in r.warnings:
            print(f"       ! {w}")

    types = Counter(r.asset_type for r in snap.resources)
    with_config = sum(1 for r in snap.resources if r.config)
    redacted = [p for r in snap.resources for p in r.redacted_paths]
    print(f"\nResources: {len(snap.resources)} across {len(types)} types, "
          f"{with_config} with full config, {len(redacted)} values redacted")
    for asset_type, n in types.most_common(12):
        print(f"  {n:>4}  {asset_type}")
    if redacted:
        print("  Redacted (paths only, never values), by resource type:")
        for asset_type, n in Counter(r.asset_type for r in snap.resources
                                     for _ in r.redacted_paths).most_common():
            print(f"  {n:>4}  {asset_type}")

    # Depth example: what the config tells us about each Cloud Run service.
    for r in (r for r in snap.resources if r.asset_type == "run.googleapis.com/Service"):
        spec = r.config.get("spec", {}).get("template", {}).get("spec", {})
        image = (spec.get("containers") or [{}])[0].get("image", "?")
        print(f"\n  Cloud Run '{r.display_name}': url={r.config.get('status', {}).get('url')}"
              f"\n     image={image}\n     runs as={spec.get('serviceAccountName')}")

    print(f"\nIAM: {len(snap.iam_policies)} policies, "
          f"{sum(len(p.bindings) for p in snap.iam_policies)} role bindings")
    for p in snap.iam_policies:
        roles = ", ".join(sorted({b.role.removeprefix('roles/') for b in p.bindings}))
        print(f"  {p.asset_type.split('/')[-1]:<16} {p.resource.rsplit('/', 1)[-1]:<28} {roles[:70]}")

    out = Path(".cache") / f"snapshot-{snap.project_id}.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(snap.to_dict(), indent=2))
    print(f"\nSaved full snapshot to {out}")


if __name__ == "__main__":
    main()
