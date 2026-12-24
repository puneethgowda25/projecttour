"""A few key facts per resource, for the tour. The full config stays available to the tools.

FACT_PATHS is a lookup table (data): for each type, which config fields are worth a mention.
Types not listed still get generic facts (description, state/status).
"""

# label -> path into the config (tuple of keys / list indexes)
FACT_PATHS: dict[str, dict[str, tuple]] = {
    "run.googleapis.com/Service": {
        "url": ("status", "url"),
        "image": ("spec", "template", "spec", "containers", 0, "image"),
        "runs as": ("spec", "template", "spec", "serviceAccountName"),
        "max instances": ("spec", "template", "metadata", "annotations", "autoscaling.knative.dev/maxScale"),
        "ingress": ("metadata", "annotations", "run.googleapis.com/ingress"),
    },
    "compute.googleapis.com/Instance": {
        "machine type": ("machineType",), "status": ("status",),
        "runs as": ("serviceAccounts", 0, "email"),
    },
    "compute.googleapis.com/Disk": {"size GB": ("sizeGb",), "type": ("type",), "status": ("status",)},
    "compute.googleapis.com/Address": {"ip": ("address",), "type": ("addressType",), "status": ("status",)},
    "compute.googleapis.com/Firewall": {
        "direction": ("direction",), "source ranges": ("sourceRanges",), "allowed": ("allowed",),
        "disabled": ("disabled",),
    },
    "compute.googleapis.com/Network": {"auto subnets": ("autoCreateSubnetworks",), "routing": ("routingConfig", "routingMode")},
    "storage.googleapis.com/Bucket": {
        "storage class": ("storageClass",), "location": ("location",),
        "public access prevention": ("iamConfiguration", "publicAccessPrevention"),
        "versioning": ("versioning", "enabled"),
    },
    "pubsub.googleapis.com/Topic": {"retention": ("messageRetentionDuration",)},
    "pubsub.googleapis.com/Subscription": {"topic": ("topic",), "push endpoint": ("pushConfig", "pushEndpoint")},
    "sqladmin.googleapis.com/Instance": {"version": ("databaseVersion",), "tier": ("settings", "tier"), "state": ("state",)},
    "firestore.googleapis.com/Database": {"type": ("type",), "location": ("locationId",)},
    "container.googleapis.com/Cluster": {"version": ("currentMasterVersion",), "nodes": ("currentNodeCount",), "status": ("status",)},
    "iam.googleapis.com/ServiceAccount": {"email": ("email",), "disabled": ("disabled",)},
    "cloudbuild.googleapis.com/BuildTrigger": {
        "config file": ("filename",), "repo": ("github", "name"), "branch": ("github", "push", "branch"),
        "runs as": ("serviceAccount",),
    },
    "artifactregistry.googleapis.com/Repository": {"format": ("format",), "mode": ("mode",)},
    "logging.googleapis.com/LogSink": {"destination": ("destination",), "filter": ("filter",)},
    "logging.googleapis.com/LogBucket": {"retention days": ("retentionDays",)},
    "run.googleapis.com/DomainMapping": {"maps to service": ("spec", "routeName")},
    "backupdr.googleapis.com/BackupPlan": {"protects": ("resourceType",), "state": ("state",)},
    "bigquery.googleapis.com/Dataset": {"location": ("location",)},
    "bigquery.googleapis.com/Table": {"type": ("type",), "physical bytes": ("numTotalPhysicalBytes",)},
    "bigquerydatatransfer.googleapis.com/TransferConfig": {
        "schedule": ("schedule",), "source": ("dataSourceId",), "writes to dataset": ("destinationDatasetId",),
    },
}

_GENERIC = {"description": ("description",), "state": ("state",), "status": ("status",)}


def _get(config, path: tuple):
    cur = config
    for key in path:
        if isinstance(key, int):
            if not isinstance(cur, list) or len(cur) <= key:
                return None
        elif not isinstance(cur, dict):
            return None
        cur = cur[key] if isinstance(key, int) else cur.get(key)
        if cur is None:
            return None
    return cur


def _short(value):
    """Long API URLs -> last segment (machineTypes/e2-medium -> e2-medium)."""
    if isinstance(value, str) and value.startswith("https://www.googleapis.com/"):
        return value.rsplit("/", 1)[-1]
    return value


def extract_facts(asset_type: str, config: dict) -> dict:
    facts = {}
    for label, path in {**FACT_PATHS.get(asset_type, {}), **_GENERIC}.items():
        value = _get(config, path)
        if value not in (None, "", [], {}) and not isinstance(value, dict) and label not in facts:
            facts[label] = _short(value)
    return facts
