"""Runs the two collectors safely and combines the results into one Snapshot.

Everything comes from Cloud Asset Inventory: one API that lists EVERY resource in the project
with its full configuration (assets.py) and every IAM policy (iam.py). No per-service code.

Each collector exposes collect(settings) -> (items, warnings). Here we time each one and
catch its errors, so a disabled API or a missing permission gives a clear warning in the
report instead of crashing the whole tour.
"""

import datetime as dt
import time
from typing import Callable

from google.api_core import exceptions as gexc

from app.collectors import assets, iam
from app.config import Settings
from app.models import CollectorReport, Snapshot

# What to tell the user when a collector is denied: the read-only role that fixes it.
NEEDED_ROLE = {
    "assets": "roles/cloudasset.viewer",
    "iam": "roles/cloudasset.viewer",
}


def _run(name: str, fn: Callable, default, reports: list[CollectorReport]):
    start = time.monotonic()
    try:
        items, warnings = fn()
        ok = True
    except (gexc.PermissionDenied, gexc.Forbidden) as exc:
        items, ok = default, False
        warnings = [f"permission denied, needs {NEEDED_ROLE[name]} ({exc.message})"]
    except gexc.GoogleAPICallError as exc:  # e.g. API not enabled, quota, outage
        items, ok = default, False
        warnings = [f"{type(exc).__name__}: {exc.message}"]

    reports.append(CollectorReport(name, ok, len(items), round(time.monotonic() - start, 2), warnings))
    return items


def collect_snapshot(settings: Settings) -> Snapshot:
    reports: list[CollectorReport] = []
    resources = _run("assets", lambda: assets.collect(settings), [], reports)
    iam_policies = _run("iam", lambda: iam.collect(settings), [], reports)
    return Snapshot(
        project_id=settings.target_project,
        collected_at=dt.datetime.now(dt.timezone.utc).isoformat(),
        resources=resources,
        iam_policies=iam_policies,
        reports=reports,
    )
