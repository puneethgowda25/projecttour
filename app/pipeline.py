"""The ProjectTour pipeline in one reusable place: collect -> map -> summary -> tour.

Used by the web app (and available to scripts). All files live in CACHE_DIR, named by
project id, which is VALIDATED first: the id becomes part of a file path, so anything that
isn't a real GCP project id (e.g. "../../etc") is rejected (path traversal defence).
"""

import json
import os
import re
from pathlib import Path

from app.agent.tour import check_tour, generate_tour
from app.collectors import collect_snapshot
from app.config import Settings
from app.models import Snapshot
from app.projectmap.build import build_project_map
from app.projectmap.summary import summarize

# Google's rule: 6-30 chars, lowercase letters, digits, hyphens; starts with a letter; no trailing hyphen.
PROJECT_ID = re.compile(r"^[a-z][a-z0-9-]{4,28}[a-z0-9]$")


class InvalidProjectId(ValueError):
    pass


class NotCollected(LookupError):
    pass


def cache_dir() -> Path:
    path = Path(os.getenv("CACHE_DIR", ".cache"))
    path.mkdir(parents=True, exist_ok=True)
    return path


def validate(project: str) -> str:
    if not PROJECT_ID.match(project or ""):
        raise InvalidProjectId(f"{project!r} is not a valid Google Cloud project id")
    return project


def _file(project: str, kind: str, ext: str = "json") -> Path:
    return cache_dir() / f"{kind}-{validate(project)}.{ext}"


def collect(settings: Settings, collector=collect_snapshot) -> dict:
    """Collect live (read-only), then save snapshot, map and summary. Invalidates the old tour."""
    project = validate(settings.target_project)
    snapshot = collector(settings)
    pmap = build_project_map(snapshot)
    _file(project, "snapshot").write_text(json.dumps(snapshot.to_dict(), default=str))
    _file(project, "map").write_text(json.dumps(pmap.to_dict(), default=str))
    _file(project, "summary").write_text(json.dumps(summarize(pmap), default=str))
    for stale in (_file(project, "tour", "md"), _file(project, "tour", "report.json")):
        stale.unlink(missing_ok=True)   # the old tour described the old snapshot
    return overview(project)


def load_snapshot(project: str) -> Snapshot:
    path = _file(project, "snapshot")
    if not path.exists():
        raise NotCollected(f"{project} has not been collected yet")
    return Snapshot.from_dict(json.loads(path.read_text()))


def load_summary(project: str) -> dict:
    path = _file(project, "summary")
    if not path.exists():
        if _file(project, "snapshot").exists():     # snapshot from the CLI: build the summary now
            pmap = build_project_map(load_snapshot(project))
            path.write_text(json.dumps(summarize(pmap), default=str))
        else:
            raise NotCollected(f"{project} has not been collected yet")
    return json.loads(path.read_text())


def overview(project: str) -> dict:
    s = load_summary(project)
    return {
        "project": s["project"],
        "collected_at": s["collected_at"],
        "coverage": s["coverage"],
        "groups": {g: len(v["resources"]) for g, v in s["groups"].items()},
        "looks_unused": sum(1 for g in s["groups"].values() for r in g["resources"] if r.get("looks_unused")),
        "has_tour": _file(project, "tour", "md").exists(),
    }


def get_tour(settings: Settings, refresh: bool = False, client=None) -> dict:
    """Saved tour if there is one (free, instant), else generate + check + save (~30 s)."""
    project = validate(settings.target_project)
    md_path, report_path = _file(project, "tour", "md"), _file(project, "tour", "report.json")
    summary = load_summary(project)
    if refresh or not md_path.exists():
        result = generate_tour(summary, settings, client=client)
        check = check_tour(result.markdown, summary)
        md_path.write_text(result.markdown + "\n")
        run = {k: v for k, v in vars(result).items() if k != "markdown"}
        report_path.write_text(json.dumps({"run": run, "check": check.to_dict()}, indent=2))
    report = json.loads(report_path.read_text()) if report_path.exists() else {}
    return {"markdown": md_path.read_text(), **report}
