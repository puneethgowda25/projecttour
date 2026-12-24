"""Importance score and "looks unused" flags, each with a human-readable REASON.

The formula is deliberately simple and visible. Every point added is explained in
node.reasons, so Gemini can say *why* something matters and an engineer can disagree.

Importance (main-tier resources only):
  +2 per connected resource (max +10)  "connected to N resources"
  +4 reachable from the internet        public URL, custom domain, external IP
  +3 runs a workload                    Cloud Run, VM, Function, GKE, App Engine
  +2 holds data                         bucket, dataset, table, database
  +2 per resource that runs as it (max +6)  for service accounts
  +2 changed in the last 30 days

"Looks unused" flags are evidence, not verdicts: e.g. a service account may be used from
outside GCP through a key we can't see being used.
"""

import datetime as dt
from collections import defaultdict

from app.projectmap.model import Edge, Node

WORKLOADS = {"Cloud Run service", "Cloud Run job", "VM instance", "Cloud Function", "GKE cluster",
             "App Engine app", "App Engine service", "Managed instance group"}
DATA_STORES = {"Storage bucket", "BigQuery dataset", "BigQuery table", "Cloud SQL instance",
               "Firestore database", "Spanner instance", "Bigtable instance", "AlloyDB cluster",
               "Memorystore Redis", "Memorystore instance"}
RECENT_DAYS = 30
STALE_DAYS = 90


def _age_days(when: str | None, now: dt.datetime) -> int | None:
    if not when:
        return None
    try:
        return (now - dt.datetime.fromisoformat(when.replace("Z", "+00:00"))).days
    except ValueError:
        return None


def score_nodes(nodes: dict[str, Node], edges: list[Edge], collected_at: str) -> None:
    now = dt.datetime.fromisoformat(collected_at)
    is_main = lambda nid: nid in nodes and nodes[nid].tier in ("main", "external")

    neighbours: dict[str, set[str]] = defaultdict(set)
    runs_as_in: dict[str, int] = defaultdict(int)
    used_as_identity: set[str] = set()
    has_key: set[str] = set()
    linked: set[str] = set()   # any real link (not "part of", not from platform defaults)
    inside_main: set[str] = set()   # part of a shown parent (a table in a dataset): judged via the parent
    for e in edges:
        if e.kind != "part of" and nodes[e.src].tier != "platform":
            linked.update((e.src, e.dst))
        if e.kind == "part of":
            if nodes[e.src].asset_type == "iam.googleapis.com/ServiceAccountKey":
                has_key.add(e.dst)
            if nodes[e.dst].tier == "main" and nodes[e.dst].label != "Project":
                inside_main.add(e.src)
            continue
        if is_main(e.src) and is_main(e.dst):
            neighbours[e.src].add(e.dst)
            neighbours[e.dst].add(e.src)
        if e.kind == "runs as":
            used_as_identity.add(e.dst)          # any tier: 39 old builds running as it = in use
            if nodes[e.src].tier == "main":      # but only current resources add to the score
                runs_as_in[e.dst] += 1

    for n in nodes.values():
        if n.tier != "main":
            continue
        points: list[tuple[int, str]] = []
        if k := len(neighbours[n.id]):
            points.append((min(10, 2 * k), f"connected to {k} resource{'s' * (k > 1)}"))
        if "url" in n.facts or n.label == "Custom domain" or n.facts.get("type") == "EXTERNAL":
            points.append((4, "reachable from the internet"))
        if n.label in WORKLOADS:
            points.append((3, "runs a workload"))
        if n.label in DATA_STORES:
            points.append((2, "holds data"))
        if k := runs_as_in[n.id]:
            points.append((min(6, 2 * k), f"{k} resource{'s' * (k > 1)} run{'s' * (k == 1)} as it"))
        age = _age_days(n.update_time, now)
        if age is not None and age <= RECENT_DAYS:
            points.append((2, f"changed {age} days ago"))
        n.score = sum(p for p, _ in points)
        n.reasons = [r for _, r in points]

        # --- looks-unused evidence ---
        flags = []
        if n.label == "Service account" and n.id not in used_as_identity:
            flags.append("nothing we can see runs as it"
                         + (" (it has keys, so it may be used outside GCP)" if n.id in has_key else ""))
        if n.facts.get("status") == "TERMINATED":
            flags.append("VM is stopped")
        if n.label == "Disk" and not any(e.kind == "used by" and e.src == n.id for e in edges):
            flags.append("not attached to any VM")
        if n.label == "Static IP address" and n.facts.get("status") == "RESERVED":
            flags.append("reserved but not in use (still billed)")
        if n.facts.get("disabled") is True:
            flags.append("disabled")
        if n.id not in linked and n.id not in inside_main and not flags and n.label not in ("Project",):
            stale = f", unchanged for {age} days" if age and age > STALE_DAYS else ""
            flags.append(f"not connected to anything we can see{stale}")
        n.unused_flags = flags
