"""Build the ProjectMap from a Snapshot: nodes for every resource, edges with evidence.

Steps (each a small function):
  1. nodes        every resource -> Node (group/tier from categories.py, facts from facts.py)
  2. config       scan every config string for references to other resources  (evidence: config)
  3. nesting      a child's name sits inside its parent's name                (evidence: name)
     short names  2 special cases: revision -> service, custom domain -> service
  4. iam          IAM bindings: service account -> resource it has a role on  (evidence: iam)
All of it generic: works the same for every resource type Cloud Asset Inventory returns.
Then scoring.py adds importance and "looks unused" flags.
"""

from app.models import Snapshot
from app.projectmap.categories import classify
from app.projectmap.facts import extract_facts
from app.projectmap.model import Edge, Node, ProjectMap
from app.projectmap.references import Resolver
from app.projectmap.scoring import score_nodes

# Config fields that name the resource itself, not something else.
_SELF_FIELDS = {"selfLink", "selfLinkWithId", "name", "id", "uid", "etag", "resourceName",
                "revisionName", "kind", "email", "uniqueId"}
# Config field -> relationship wording. Anything else becomes "references".
_RELATION = {
    "serviceAccountName": "runs as", "serviceAccount": "runs as", "serviceAccountEmail": "runs as",
    "serviceAccounts.email": "runs as", "writerIdentity": "writes as",
    "image": "uses image", "network": "in network", "subnetwork": "in subnet",
    "source": "uses", "users": "used by", "destination": "sends to", "topic": "uses topic",
    "pushEndpoint": "pushes to", "httpTarget.uri": "calls", "backupVault": "stores backups in",
    "backupPlan": "follows backup plan", "resource": "protects", "instance": "protects",
    "backupVaultServiceAccount": "backs up as", "subnetworks": "has subnet", "peerings.network": "peers with",
    "routeName": "routes to",
}
_TIER_RANK = {"main": 0, "external": 1, "detail": 2, "history": 3, "platform": 4}


def _leaves(value, path=""):
    if isinstance(value, dict):
        for k, v in value.items():
            yield from _leaves(v, f"{path}.{k}" if path else k)
    elif isinstance(value, list):
        for v in value:
            yield from _leaves(v, path)
    elif isinstance(value, str):
        yield path, value


class _Builder:
    def __init__(self, snap: Snapshot):
        self.snap = snap
        self.resolver = Resolver(self._project_numbers())
        self.nodes: dict[str, Node] = {}
        self.index: dict[str, str] = {}      # standard key -> node id
        self.edges: list[Edge] = []
        self.agents: set[str] = set()

    def _project_numbers(self) -> dict[str, str]:
        numbers = {}
        for r in self.snap.resources:
            if r.asset_type == "cloudresourcemanager.googleapis.com/Project":
                num = str(r.config.get("projectNumber") or r.name.rsplit("/", 1)[-1])
                numbers[num] = r.config.get("projectId", self.snap.project_id)
        return numbers

    # -- lookups ---------------------------------------------------------------------------
    def _register(self, key: str, node_id: str) -> None:
        """Index a key; on a clash keep the more 'main' node (e.g. Project over its settings)."""
        current = self.index.get(key)
        if current is None or _TIER_RANK[self.nodes[node_id].tier] < _TIER_RANK[self.nodes[current].tier]:
            self.index[key] = node_id

    def lookup(self, key: str) -> str | None:
        """Exact match, else the nearest ancestor (a reference to a revision -> its plan)."""
        if key in self.index:
            return self.index[key]
        if key.startswith("path:"):
            parts = key[5:].split("/")
            while len(parts) > 4:        # never climb to the bare project: too vague
                parts = parts[:-2]
                if (hit := self.index.get("path:" + "/".join(parts))) is not None:
                    return hit
        return None

    def add_edge(self, src, dst, kind, evidence, detail="", count=1, last_seen=None):
        if src and dst and src != dst:
            self.edges.append(Edge(src, dst, kind, evidence, detail, count, last_seen))

    # -- step 1: nodes ---------------------------------------------------------------------
    @staticmethod
    def _display_name(r) -> str:
        """Readable names: SA email (not its numeric id), project id, last part of a path."""
        if r.asset_type == "iam.googleapis.com/ServiceAccount" and r.config.get("email"):
            return r.config["email"]
        if r.asset_type == "cloudresourcemanager.googleapis.com/Project" and r.config.get("projectId"):
            return r.config["projectId"]
        name = r.display_name or r.name
        return name.rstrip("/").rsplit("/", 1)[-1]

    def add_resource_nodes(self) -> None:
        for r in self.snap.resources:
            group, tier, label = classify(r.asset_type)
            self.nodes[r.name] = Node(
                id=r.name, asset_type=r.asset_type, label=label, name=self._display_name(r),
                group=group, tier=tier, location=r.location, update_time=r.update_time,
                facts=extract_facts(r.asset_type, r.config),
            )
        for r in self.snap.resources:
            for key in self.resolver.resource_keys(r.name, r.config):
                self._register(key, r.name)

    def external_node(self, node_id: str, asset_type: str, name: str) -> str:
        if node_id not in self.nodes:
            group, _, label = classify(asset_type)
            self.nodes[node_id] = Node(node_id, asset_type, label, name, group, "external")
        return node_id

    # -- step 2: config references ---------------------------------------------------------
    def add_config_edges(self) -> None:
        for r in self.snap.resources:
            for path, value in _leaves(r.config):
                field = path.rsplit(".", 1)[-1]
                if field in _SELF_FIELDS and path != "serviceAccounts.email":
                    continue
                for key in self.resolver.value_keys(value):
                    target = self.lookup(key)
                    kind = _RELATION.get(path, _RELATION.get(field, "references"))
                    self.add_edge(r.name, target, kind, "config", detail=path)

    # -- step 3: name nesting --------------------------------------------------------------
    def add_nesting_edges(self) -> None:
        for r in self.snap.resources:
            parts = self.resolver.path(r.name).split("/")
            while len(parts) > 4:
                parts = parts[:-2]
                ancestor = "/".join(parts)
                keys = ["path:" + ancestor] + self.resolver.value_keys(ancestor)
                parent = next((self.index[k] for k in keys if k in self.index), None)
                if parent and parent != r.name:
                    self.add_edge(r.name, parent, "part of", "name")
                    break
    # -- step 3b: short-name references ---------------------------------------------------
    def add_short_name_edges(self) -> None:
        """The only special cases: Cloud Run configs that name a service by SHORT name
        (no path, URL or email), which generic matching can't resolve. Both look the service
        up in the same project/location."""
        for r in self.snap.resources:
            path = self.resolver.path(r.name)
            if r.asset_type == "run.googleapis.com/Revision":
                svc = r.config.get("metadata", {}).get("labels", {}).get("serving.knative.dev/service")
                base = path.rsplit("/revisions/", 1)[0]
                kind, evidence, field = "part of", "name", "metadata.labels.serving.knative.dev/service"
            elif r.asset_type == "run.googleapis.com/DomainMapping":
                svc = r.config.get("spec", {}).get("routeName")
                base = path.rsplit("/domainmappings/", 1)[0]
                kind, evidence, field = "routes to", "config", "spec.routeName"
            else:
                continue
            if svc:
                self.add_edge(r.name, self.index.get(f"path:{base}/services/{svc}"), kind, evidence, field)

    # -- step 4: IAM -----------------------------------------------------------------------
    def add_iam_edges(self) -> None:
        for policy in self.snap.iam_policies:
            target = self.lookup("path:" + self.resolver.path(policy.resource))
            if not target:
                continue
            for b in policy.bindings:
                for member in b.members:
                    kind, _, ident = member.partition(":")
                    if kind == "serviceAccount":
                        sa = self.index.get("email:" + ident.lower())
                        if sa:
                            self.add_edge(sa, target, "has role", "iam", detail=b.role)
                        else:
                            self.agents.add(ident)   # Google-managed service agent
                    elif kind in ("user", "group", "domain", "deleted"):
                        self.nodes[target].access.setdefault(b.role, []).append(member)

    # -- finish ----------------------------------------------------------------------------
    def merged_edges(self) -> list[Edge]:
        """Same (src, dst, kind, evidence) twice -> one edge with summed count."""
        merged: dict[tuple, Edge] = {}
        for e in self.edges:
            k = (e.src, e.dst, e.kind, e.evidence)
            if k in merged:
                m = merged[k]
                m.count += e.count
                m.last_seen = max(filter(None, [m.last_seen, e.last_seen]), default=None)
                if e.detail and e.detail not in m.detail.split(", "):
                    m.detail = f"{m.detail}, {e.detail}" if m.detail else e.detail
            else:
                merged[k] = Edge(**vars(e))
        return list(merged.values())


def build_project_map(snap: Snapshot) -> ProjectMap:
    b = _Builder(snap)
    b.add_resource_nodes()
    b.add_config_edges()
    b.add_nesting_edges()
    b.add_short_name_edges()
    b.add_iam_edges()
    edges = b.merged_edges()
    score_nodes(b.nodes, edges, snap.collected_at)
    warnings = [f"{r.collector}: {w}" for r in snap.reports for w in r.warnings]
    return ProjectMap(snap.project_id, snap.collected_at, b.nodes, edges, sorted(b.agents), warnings)
