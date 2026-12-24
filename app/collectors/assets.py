"""Every resource in the project, with its FULL configuration (layer 1: inventory + config).

Two Asset Inventory calls, joined on resource name:
  - searchAllResources: friendly summary fields that are uniform across types
    (display name, labels, state, create time).
  - listAssets (content type RESOURCE): the resource's full configuration as its own API
    returns it. This is what gives depth for every service without per-service code.

Every config goes through redact() here, immediately, so nothing downstream ever sees a
secret value. Needs: roles/cloudasset.viewer.
"""

import itertools

from google.cloud import asset_v1
from google.protobuf.json_format import MessageToDict

from app.config import Settings
from app.models import Resource, iso
from app.redact import redact


def collect(settings: Settings) -> tuple[list[Resource], list[str]]:
    client = asset_v1.AssetServiceClient()
    project = settings.target_project
    warnings: list[str] = []
    cap = settings.max_assets

    # 1. Summary fields (uniform across types).
    search = client.search_all_resources(request={"scope": f"projects/{project}", "page_size": 500})
    summaries = {r.name: r for r in itertools.islice(search, cap)}

    # 2. Full configuration. islice(cap + 1) lets us detect when the cap was hit.
    listing = client.list_assets(request={
        "parent": f"projects/{project}",
        "content_type": asset_v1.ContentType.RESOURCE,
        "page_size": 1000,
    })
    assets = list(itertools.islice(listing, cap + 1))
    if len(assets) > cap:
        assets = assets[:cap]
        warnings.append(f"stopped at MAX_ASSETS={cap}; project has more resources")

    resources = []
    for a in assets:
        raw_config = MessageToDict(a._pb.resource.data) if a.resource.data else {}
        config, redacted_paths = redact(raw_config)
        s = summaries.get(a.name)  # some types are listable but not searchable
        resources.append(Resource(
            name=a.name,
            asset_type=a.asset_type,
            display_name=(s.display_name if s else "") or a.name.rsplit("/", 1)[-1],
            location=a.resource.location or (s.location if s else ""),
            labels=dict(s.labels) if s else {},
            create_time=iso(s.create_time) if s else None,
            update_time=iso(a.update_time) or (iso(s.update_time) if s else None),
            state=s.state if s else "",
            parent=a.resource.parent,
            config=config,
            redacted_paths=redacted_paths,
        ))
    return resources, warnings


def organization_of(project: str) -> str | None:
    """The organization id that owns a project (e.g. "111111111111"), or None if it has none.

    Used by the login rule ("example.com people see example.com projects"). Same role as the
    collectors (cloudasset.viewer): Asset Inventory reports each resource's organization.
    Raises PermissionDenied when the agent can't read the project (not granted, or no such project).
    """
    client = asset_v1.AssetServiceClient()
    results = client.search_all_resources(request={
        "scope": f"projects/{project}",
        "asset_types": ["cloudresourcemanager.googleapis.com/Project"],
        "page_size": 1,
    })
    for r in itertools.islice(results, 1):
        return r.organization.removeprefix("organizations/") or None
    return None
