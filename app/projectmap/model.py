"""The project map: nodes (resources) and edges (connections), each edge with its EVIDENCE.

Evidence matters because the same words can mean different strengths of claim:
  config       "is configured to use"  (Cloud Run service's serviceAccountName = X)
  name         "is part of"            (an image's name sits inside its repository's name)
  iam          "is allowed to"         (SA X has roles/storage.objectViewer on bucket B)
The tour must say which one it is. "Can read" is not "reads".
"""

from dataclasses import asdict, dataclass, field


@dataclass
class Node:
    id: str                    # full resource name from Cloud Asset Inventory
    asset_type: str
    label: str                 # friendly type, e.g. "Cloud Run service"
    name: str                  # short display name
    group: str                 # purpose group, e.g. "Apps & compute"
    tier: str                  # main | detail | history | platform | external
    location: str = ""
    update_time: str | None = None
    facts: dict = field(default_factory=dict)       # a few key facts for the tour
    access: dict = field(default_factory=dict)      # role -> [people/groups] (not service accounts)
    score: int = 0
    reasons: list[str] = field(default_factory=list)      # why it scored
    unused_flags: list[str] = field(default_factory=list) # why it might be unused


@dataclass
class Edge:
    src: str
    dst: str
    kind: str                  # "runs as", "uses image", "feeds", "has role", "part of"...
    evidence: str              # config | name | iam
    detail: str = ""           # config field, IAM role, or job types
    count: int = 1             # how many times the same link was found (merged)
    last_seen: str | None = None


@dataclass
class ProjectMap:
    project_id: str
    collected_at: str
    nodes: dict[str, Node]
    edges: list[Edge]
    service_agents: list[str]          # Google-managed identities with access (counted, not toured)
    warnings: list[str]

    def to_dict(self) -> dict:
        return asdict(self)
