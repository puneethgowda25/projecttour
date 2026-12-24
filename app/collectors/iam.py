"""Who can do what (layer 2: access), from Asset Inventory IAM_POLICY content.

Returns IAM policies attached to the project and to resources inside it (datasets, buckets,
service accounts...). Members are identities (user:, group:, serviceAccount:). That's access
metadata, needed to answer "who owns / can change this?". Needs: roles/cloudasset.viewer.
"""

import itertools

from google.cloud import asset_v1

from app.config import Settings
from app.models import IamBinding, IamPolicy


def collect(settings: Settings) -> tuple[list[IamPolicy], list[str]]:
    client = asset_v1.AssetServiceClient()
    listing = client.list_assets(request={
        "parent": f"projects/{settings.target_project}",
        "content_type": asset_v1.ContentType.IAM_POLICY,
        "page_size": 1000,
    })
    policies = []
    for a in itertools.islice(listing, settings.max_assets):
        bindings = [
            IamBinding(
                role=b.role,
                members=sorted(b.members),
                condition=b.condition.title or None,  # empty title = no condition
            )
            for b in a.iam_policy.bindings
        ]
        if bindings:
            policies.append(IamPolicy(resource=a.name, asset_type=a.asset_type, bindings=bindings))
    return policies, []
