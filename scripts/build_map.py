"""Phase 3: build the project map from a saved snapshot (offline), print it, save JSON.

Usage: .venv/bin/python -m scripts.build_map [--project ID]
Reads .cache/snapshot-<project>.json (run scripts.run_collectors first).
"""

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path

from app.config import Settings
from app.models import Snapshot
from app.projectmap.build import build_project_map
from app.projectmap.summary import summarize


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--project")
    args = parser.parse_args()
    project = Settings.from_env(target_project=args.project).target_project

    snap = Snapshot.from_dict(json.loads(Path(f".cache/snapshot-{project}.json").read_text()))
    pmap = build_project_map(snap)
    nodes = pmap.nodes

    tiers = Counter(n.tier for n in nodes.values())
    print(f"Project map for {project}: {len(nodes)} nodes, {len(pmap.edges)} edges")
    print("  tiers:", dict(tiers.most_common()))
    print("  edges by evidence:", dict(Counter(e.evidence for e in pmap.edges).most_common()))
    print(f"  Google-managed service agents with access: {len(pmap.service_agents)}")

    by_group = defaultdict(list)
    for n in nodes.values():
        by_group[n.group].append(n)
    for group in sorted(by_group):
        members = by_group[group]
        main = sorted((n for n in members if n.tier in ("main", "external")), key=lambda n: -n.score)
        rolled = Counter(n.label for n in members if n.tier not in ("main", "external"))
        print(f"\n== {group}: {len(main)} shown, rolled up: {dict(rolled) or '-'}")
        for n in main[:8]:
            print(f"  [{n.score:>2}] {n.label}: {n.name[:40]}   ({'; '.join(n.reasons) or '-'})")
            if n.unused_flags:
                print(f"         looks unused: {'; '.join(n.unused_flags)}")
        if len(main) > 8:
            print(f"  ... and {len(main) - 8} more")

    print("\n== Connections between main resources (sample)")
    main_ids = {i for i, n in nodes.items() if n.tier in ("main", "external")}
    shown = [e for e in pmap.edges if e.src in main_ids and e.dst in main_ids and e.kind != "part of"]
    for e in sorted(shown, key=lambda e: (e.evidence, e.kind))[:40]:
        s, d = nodes[e.src], nodes[e.dst]
        extra = f" x{e.count}" if e.count > 1 else ""
        print(f"  {s.label} {s.name[:28]} --{e.kind}--> {d.label} {d.name[:28]}   [{e.evidence}: {e.detail[:40]}{extra}]")
    print(f"  ({len(shown)} total)")

    out = Path(f".cache/map-{project}.json")
    out.write_text(json.dumps(pmap.to_dict(), indent=2, default=str))
    print(f"\nSaved {out} ({out.stat().st_size / 1e3:.0f} KB)")

    summary = summarize(pmap)
    text = json.dumps(summary, indent=1, default=str)
    sout = Path(f".cache/summary-{project}.json")
    sout.write_text(text)
    # Rough rule of thumb: ~4 characters per token for English/JSON.
    print(f"Saved {sout} ({len(text) / 1e3:.0f} KB, ~{len(text) // 4:,} tokens) <- what Gemini will read")


if __name__ == "__main__":
    main()
