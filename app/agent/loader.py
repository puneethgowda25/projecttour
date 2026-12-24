"""Load a project's saved snapshot and (re)build its map: the agent's offline data."""

import json
from pathlib import Path

from app.agent.tools import ProjectTools
from app.models import Snapshot
from app.projectmap.build import build_project_map


def load_tools(project: str, cache_dir: str = ".cache") -> ProjectTools:
    path = Path(cache_dir) / f"snapshot-{project}.json"
    if not path.exists():
        raise FileNotFoundError(f"{path} not found: run `python -m scripts.run_collectors` first.")
    snapshot = Snapshot.from_dict(json.loads(path.read_text()))
    return ProjectTools(build_project_map(snapshot), snapshot)   # building the map takes < 1 s
