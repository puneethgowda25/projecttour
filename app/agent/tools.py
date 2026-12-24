"""The agent's tools: read-only lookups over the saved project map and snapshot.

No tool calls a Google API or changes anything: they read .cache data already collected
(and already redacted). Each tool:
  - takes simple JSON-able arguments (what Gemini sends),
  - returns a JSON-able dict (what Gemini reads),
  - caps its output size so one big result can't flood the model's context.

DECLARATIONS describes the tools to Gemini as JSON Schema: this is exactly what the model
sees, so names and descriptions are written for the model.
"""

import json

from app.models import Snapshot
from app.projectmap.model import ProjectMap

MAX_LIST = 30
MAX_CONFIG_CHARS = 6000
SHOWN = ("main", "external")


class ProjectTools:
    def __init__(self, pmap: ProjectMap, snapshot: Snapshot):
        self.map = pmap
        self.configs = {r.name: r.config for r in snapshot.resources}

    # -- helpers ---------------------------------------------------------------------------
    def _brief(self, node_id: str) -> dict:
        n = self.map.nodes[node_id]
        return {"id": n.id, "type": n.label, "name": n.name}

    def _missing(self, resource_id: str) -> dict:
        return {"error": f"No resource with id {resource_id!r}. Use find_resources to get exact ids."}

    # -- tools -----------------------------------------------------------------------------
    def find_resources(self, query: str, type: str | None = None) -> dict:
        q = query.lower().strip()
        hits = []
        for n in self.map.nodes.values():
            if type and type.lower() not in n.label.lower():
                continue
            if q in n.name.lower() or q in n.id.lower() or q in n.label.lower():
                exact = n.name.lower() == q
                hits.append((not exact, n.tier not in SHOWN, -n.score, n))
        hits.sort(key=lambda h: h[:3])
        return {
            "matches": [{**self._brief(n.id), "tier": n.tier, "score": n.score} for *_, n in hits[:MAX_LIST]],
            "total": len(hits),
            "note": "Several resources can share a name (e.g. a VM and its disk). Pick by type, or ask.",
        }

    def get_resource(self, resource_id: str) -> dict:
        n = self.map.nodes.get(resource_id)
        if not n:
            return self._missing(resource_id)
        config = json.dumps(self.configs.get(resource_id, {}), default=str)
        return {
            **self._brief(n.id), "group": n.group, "tier": n.tier, "location": n.location,
            "updated": n.update_time, "facts": n.facts, "score": n.score, "why_important": n.reasons,
            "looks_unused": n.unused_flags, "people_access": n.access,
            "config (secret values redacted)": config[:MAX_CONFIG_CHARS]
            + (f"... [truncated, {len(config)} chars total]" if len(config) > MAX_CONFIG_CHARS else ""),
        }

    def get_connections(self, resource_id: str, direction: str = "both") -> dict:
        if resource_id not in self.map.nodes:
            return self._missing(resource_id)
        shown, rolled = [], {}
        for e in self.map.edges:
            if direction in ("out", "both") and e.src == resource_id:
                other, way = e.dst, "out"
            elif direction in ("in", "both") and e.dst == resource_id:
                other, way = e.src, "in"
            else:
                continue
            o = self.map.nodes[other]
            if o.tier in SHOWN:
                shown.append({"direction": way, "kind": e.kind, "evidence": e.evidence, "detail": e.detail,
                              "count": e.count, "last_seen": e.last_seen, "other": self._brief(other)})
            else:  # roll up revisions, builds, subnets... into counts
                key = f"{way}: {o.label} -> {e.kind} [{e.evidence}]"
                rolled[key] = rolled.get(key, 0) + 1
        return {"resource": self._brief(resource_id), "connections": shown[:MAX_LIST],
                "total": len(shown), "rolled_up": rolled}

    def who_can_access(self, resource_id: str) -> dict:
        n = self.map.nodes.get(resource_id)
        if not n:
            return self._missing(resource_id)
        on_resource = [{"identity": self._brief(e.src), "roles": e.detail}
                       for e in self.map.edges if e.dst == resource_id and e.evidence == "iam"]
        project = next((x for x in self.map.nodes.values() if x.label == "Project"), None)
        project_wide = [] if not project or project.id == resource_id else [
            {"identity": self._brief(e.src), "roles": e.detail}
            for e in self.map.edges if e.dst == project.id and e.evidence == "iam"]
        return {
            "resource": self._brief(resource_id),
            "service_accounts_on_this_resource": on_resource,
            "people_on_this_resource": n.access,
            "project_wide_grants (apply to every resource)": project_wide,
            "people_project_wide": project.access if project and project.id != resource_id else {},
            "google_managed_service_agents_in_project": len(self.map.service_agents),
            "note": "IAM shows what is ALLOWED, not what is actually used.",
        }

    def list_identities(self) -> dict:
        """Every service account + people, with their access and use, in ONE call.
        Added after an eval: answering "which identity is most powerful?" one get_connections
        per service account ran out of steps."""
        project = next((x for x in self.map.nodes.values() if x.label == "Project"), None)
        identities = []
        for sa in (n for n in self.map.nodes.values() if n.label == "Service account"):
            out = [e for e in self.map.edges if e.src == sa.id]
            runs_as = [e for e in self.map.edges if e.dst == sa.id and e.kind == "runs as"]
            main_users = [self._brief(e.src) for e in runs_as if self.map.nodes[e.src].tier in SHOWN]
            other_users: dict[str, int] = {}
            for e in runs_as:
                if self.map.nodes[e.src].tier not in SHOWN:
                    label = self.map.nodes[e.src].label
                    other_users[label] = other_users.get(label, 0) + 1
            identities.append({
                **self._brief(sa.id),
                "project_wide_roles": next((e.detail for e in out if project and e.dst == project.id
                                            and e.evidence == "iam"), ""),
                "roles_on_resources": [{"resource": self._brief(e.dst), "roles": e.detail}
                                       for e in out if e.evidence == "iam" and (not project or e.dst != project.id)],
                "runs_as_it": main_users,
                "runs_as_it_rolled_up": other_users,
                "keys": sum(1 for e in self.map.edges if e.dst == sa.id and e.kind == "part of"
                            and self.map.nodes[e.src].asset_type == "iam.googleapis.com/ServiceAccountKey"),
                "looks_unused": sa.unused_flags,
            })
        identities.sort(key=lambda i: -len(i["project_wide_roles"].split(",")) if i["project_wide_roles"] else 0)
        return {"service_accounts": identities[:MAX_LIST],
                "people_project_wide": project.access if project else {},
                "google_managed_service_agents": len(self.map.service_agents),
                "note": "Roles show what is ALLOWED. roles/owner and roles/editor are the broadest basic roles."}

    def list_resources(self, group: str | None = None, type: str | None = None,
                       only_unused: bool = False) -> dict:
        nodes = [n for n in self.map.nodes.values() if n.tier in SHOWN
                 and (not group or group.lower() in n.group.lower())
                 and (not type or type.lower() in n.label.lower())
                 and (not only_unused or n.unused_flags)]
        nodes.sort(key=lambda n: -n.score)
        return {"resources": [{**self._brief(n.id), "group": n.group, "score": n.score,
                               "looks_unused": n.unused_flags} for n in nodes[:MAX_LIST]],
                "total": len(nodes)}

    # -- dispatch --------------------------------------------------------------------------
    def run(self, name: str, args: dict) -> dict:
        """Run a tool by name. Unknown tools and bad arguments become errors the model can read."""
        tool = getattr(self, name, None) if name in TOOL_NAMES else None
        if tool is None:
            return {"error": f"Unknown tool {name!r}. Available: {sorted(TOOL_NAMES)}"}
        try:
            return tool(**(args or {}))
        except TypeError as exc:   # wrong/missing arguments: tell the model, let it retry
            return {"error": f"Bad arguments for {name}: {exc}"}


_ID = {"type": "string", "description": "Exact resource id from find_resources or list_resources."}
DECLARATIONS = [
    {"name": "find_resources",
     "description": "Search resources by (part of) name, id or type. Use this FIRST to turn a name the "
                    "user mentions into exact ids. Several resources can share a name.",
     "parameters_json_schema": {"type": "object", "properties": {
         "query": {"type": "string", "description": "Name or part of a name, e.g. 'web-frontend'."},
         "type": {"type": "string", "description": "Optional type filter, e.g. 'VM instance', 'bucket'."}},
         "required": ["query"]}},
    {"name": "get_resource",
     "description": "Full details of one resource: facts, importance reasons, unused flags, people "
                    "with access, and its full configuration (secret values redacted).",
     "parameters_json_schema": {"type": "object", "properties": {"resource_id": _ID}, "required": ["resource_id"]}},
    {"name": "get_connections",
     "description": "What a resource connects to and what connects to it, each with its evidence "
                    "(config, name, iam).",
     "parameters_json_schema": {"type": "object", "properties": {
         "resource_id": _ID,
         "direction": {"type": "string", "enum": ["in", "out", "both"]}}, "required": ["resource_id"]}},
    {"name": "who_can_access",
     "description": "IAM access to a resource: grants on the resource itself AND project-wide grants "
                    "that apply to every resource. Shows what is allowed, not what is used.",
     "parameters_json_schema": {"type": "object", "properties": {"resource_id": _ID}, "required": ["resource_id"]}},
    {"name": "list_identities",
     "description": "All service accounts and people with their IAM roles (project-wide and per "
                    "resource), what runs as each service account and key counts, in "
                    "ONE call. Use for 'who has the most access', 'what can X do', 'which accounts "
                    "are unused'.",
     "parameters_json_schema": {"type": "object", "properties": {}}},
    {"name": "list_resources",
     "description": "List main resources, highest importance first. Filter by purpose group (e.g. "
                    "'Networking'), type (e.g. 'Storage bucket') and/or only those that look unused.",
     "parameters_json_schema": {"type": "object", "properties": {
         "group": {"type": "string"}, "type": {"type": "string"}, "only_unused": {"type": "boolean"}}}},
]
TOOL_NAMES = {d["name"] for d in DECLARATIONS}


def resource_index(pmap: ProjectMap) -> str:
    """Compact list of main resources for the system prompt: the agent's 'map of the map'."""
    lines = []
    for n in sorted((n for n in pmap.nodes.values() if n.tier == "main"), key=lambda n: (n.group, -n.score)):
        lines.append(f"{n.group} | {n.label} | {n.name} | score {n.score} | id {n.id}")
    return "\n".join(lines)
