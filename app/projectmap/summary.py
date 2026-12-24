"""Compact summary of a ProjectMap: what Gemini reads to write the tour (Phase 4).

Rules that keep it small but complete:
  - main resources individually (with score, reasons, key facts, unused flags, people access)
  - detail/history/platform resources only as counts (per parent, or per group)
  - repeated connections grouped ("8 x Firewall rule -> in network -> default")
  - every connection keeps its EVIDENCE (config / iam / name)
Full detail stays in the map; the agent's tools (Phase 5) fetch it on demand.
"""

from collections import Counter, defaultdict

from app.projectmap.model import ProjectMap

SHOWN = ("main", "external")
GROUP_THRESHOLD = 3          # more than this many same-shaped connections -> one grouped line
MAX_TEXT = 120


def _trim(value):
    if isinstance(value, str) and len(value) > MAX_TEXT:
        return value[:MAX_TEXT] + "..."
    if isinstance(value, list):
        return [_trim(v) for v in value[:5]] + ([f"... +{len(value) - 5} more"] if len(value) > 5 else [])
    return value


def _label(n) -> str:
    return f"{n.label} '{n.name}'"


def summarize(pmap: ProjectMap) -> dict:
    nodes = pmap.nodes
    shown = {i for i, n in nodes.items() if n.tier in SHOWN}

    # Detail parts per parent, e.g. web: {"Cloud Run revision": 16}
    parts: dict[str, Counter] = defaultdict(Counter)
    for e in pmap.edges:
        if e.kind == "part of" and e.dst in shown and e.src not in shown:
            parts[e.dst][nodes[e.src].label] += 1
    counted_as_part = {e.src for e in pmap.edges if e.kind == "part of" and e.dst in shown}

    groups: dict[str, dict] = defaultdict(lambda: {"resources": [], "rolled_up": {}})
    rolled: dict[str, dict[str, dict]] = defaultdict(dict)
    for n in nodes.values():
        if n.id in shown:
            entry = {"id": n.id, "type": n.label, "name": n.name, "score": n.score, "why": n.reasons,
                     "facts": {k: _trim(v) for k, v in n.facts.items()}}
            if n.unused_flags:
                entry["looks_unused"] = n.unused_flags
            if n.access:
                entry["people_access"] = {r: _trim(m) for r, m in n.access.items()}
            if parts.get(n.id):
                entry["parts"] = dict(parts[n.id])
            if n.tier == "external":
                entry["external"] = True
            groups[n.group]["resources"].append(entry)
        elif n.id not in counted_as_part:
            r = rolled[n.group].setdefault(n.label, {"count": 0, "tier": n.tier, "latest_change": None})
            r["count"] += 1
            r["latest_change"] = max(filter(None, [r["latest_change"], n.update_time]), default=None)
    for group, items in rolled.items():
        groups[group]["rolled_up"] = items
    for g in groups.values():
        g["resources"].sort(key=lambda e: -e["score"])

    # Connections between shown resources; group repeated shapes.
    shapes = defaultdict(list)
    activity = Counter()    # links from rolled-up resources (e.g. 97 builds -> runs as SA)
    for e in pmap.edges:
        if e.kind == "part of":
            continue
        if e.src in shown and e.dst in shown:
            shapes[(nodes[e.src].label, e.kind, e.dst, e.evidence)].append(e)
        elif e.dst in shown and nodes[e.src].tier in ("detail", "history"):  # platform = noise
            activity[(nodes[e.src].label, e.kind, _label(nodes[e.dst]), e.evidence)] += 1
    connections = []
    for (src_label, kind, dst, evidence), es in shapes.items():
        if len(es) > GROUP_THRESHOLD and evidence != "iam":   # never hide WHICH roles were granted
            names = ", ".join(nodes[e.src].name for e in es[:4]) + (", ..." if len(es) > 4 else "")
            connections.append(f"{len(es)} x {src_label} ({names}) -> {kind} -> {_label(nodes[dst])} [{evidence}]")
            continue
        for e in es:
            extra = f": {_trim(e.detail)}" if e.detail and evidence == "iam" else ""
            times = f", {e.count} times" if e.count > 1 else ""
            connections.append(f"{_label(nodes[e.src])} -> {kind} -> {_label(nodes[dst])} [{evidence}{extra}{times}]")
    activity_lines = [f"{n} x {src} -> {kind} -> {dst} [{ev}]" for (src, kind, dst, ev), n in activity.most_common(25)]

    return {
        "project": pmap.project_id,
        "collected_at": pmap.collected_at,
        "coverage": {
            "resources_total": len(nodes),
            "shown_individually": len(shown),
            "tiers": dict(Counter(n.tier for n in nodes.values())),
            "collector_warnings": pmap.warnings,
        },
        "evidence_meaning": {
            "config": "configured to use", "name": "is part of", "iam": "is ALLOWED to (not proof of use)",
        },
        "groups": dict(sorted(groups.items())),
        "connections": connections,
        "activity_from_rolled_up_resources": activity_lines,
        "google_managed_service_agents": len(pmap.service_agents),
    }
