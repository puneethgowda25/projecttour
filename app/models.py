"""Data shapes shared by the whole app.

Collectors turn raw API responses into these simple dataclasses. Everything downstream
(project map, scoring, Gemini prompts, tools) works with these, never with raw API objects.
That keeps Google's API details inside the collectors.

Everything comes from ONE source, Cloud Asset Inventory: resources (with full config) and
IAM policies. No per-service collectors.
"""

from dataclasses import asdict, dataclass, field


@dataclass
class Resource:
    """Any Google Cloud resource, from Cloud Asset Inventory: summary fields + full config."""
    name: str                  # full resource name, e.g. //run.googleapis.com/projects/...
    asset_type: str            # e.g. run.googleapis.com/Service
    display_name: str
    location: str
    labels: dict[str, str]
    create_time: str | None
    update_time: str | None
    state: str
    parent: str                # full name of the parent (project, dataset...)
    config: dict               # the resource's full configuration, ALREADY REDACTED
    redacted_paths: list[str]  # where values were removed (audit trail, never the values)


@dataclass
class IamBinding:
    role: str                  # e.g. roles/bigquery.dataEditor
    members: list[str]         # user:..., serviceAccount:..., group:...
    condition: str | None      # title of an IAM condition, if any


@dataclass
class IamPolicy:
    """Who can do what on one resource (access layer)."""
    resource: str              # full resource name the policy is attached to
    asset_type: str
    bindings: list[IamBinding]


@dataclass
class CollectorReport:
    """How one collector went, so the tour can say what it could and couldn't see."""
    collector: str
    ok: bool
    items: int
    seconds: float
    warnings: list[str] = field(default_factory=list)


@dataclass
class Snapshot:
    """Everything collected about one project at one moment."""
    project_id: str
    collected_at: str
    resources: list[Resource]
    iam_policies: list[IamPolicy]
    reports: list[CollectorReport]

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Snapshot":
        """Rebuild a Snapshot from its saved JSON (older files with extra keys still load)."""
        return cls(
            project_id=d["project_id"],
            collected_at=d["collected_at"],
            resources=[Resource(**r) for r in d["resources"]],
            iam_policies=[IamPolicy(p["resource"], p["asset_type"],
                                    [IamBinding(**b) for b in p["bindings"]])
                          for p in d["iam_policies"]],
            reports=[CollectorReport(**r) for r in d["reports"]],
        )


def iso(value) -> str | None:
    """Datetime (or proto timestamp) -> ISO 8601 string; None stays None."""
    return value.isoformat() if value else None
