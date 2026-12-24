"""Classify every asset type: purpose group, tier, and a friendly label.

This is a LOOKUP TABLE (data), not logic. Supporting a new GCP service = adding one line.
Unknown types still work: they fall back by service prefix, then to "Other".

Tiers decide how a resource appears in the tour:
  main      shown individually (services, buckets, tables, networks...)
  detail    a part of something else (revisions, subnets, image digests) -> rolled up into counts
  history   records of past events (builds, backups, scan results) -> count + latest time
  platform  Google-created defaults and settings (enabled APIs, billing link) -> count only
  external  outside the project (e.g. a public dataset a job reads) -> shown as a source
Nothing is deleted: rolled-up resources stay reachable through the agent's tools.
"""

APPS = "Apps & compute"
DATA = "Data & storage"
MESSAGING = "Messaging & events"
NETWORK = "Networking"
IDENTITY = "Identity & security"
BUILD = "Build & deploy"
BACKUP = "Backup & DR"
OPS = "Operations & logging"
AI = "AI & ML"
PLATFORM = "Platform & settings"
OTHER = "Other"

# asset_type: (group, tier, friendly label)
TYPE_INFO: dict[str, tuple[str, str, str]] = {
    # Apps & compute
    "run.googleapis.com/Service": (APPS, "main", "Cloud Run service"),
    "run.googleapis.com/Job": (APPS, "main", "Cloud Run job"),
    "run.googleapis.com/Revision": (APPS, "detail", "Cloud Run revision"),
    "run.googleapis.com/Execution": (APPS, "history", "Cloud Run job execution"),
    "cloudfunctions.googleapis.com/Function": (APPS, "main", "Cloud Function"),
    "cloudfunctions.googleapis.com/CloudFunction": (APPS, "main", "Cloud Function"),
    "compute.googleapis.com/Instance": (APPS, "main", "VM instance"),
    "compute.googleapis.com/Disk": (APPS, "main", "Disk"),
    "compute.googleapis.com/Snapshot": (BACKUP, "history", "Disk snapshot"),
    "compute.googleapis.com/Image": (APPS, "main", "VM image"),
    "compute.googleapis.com/InstanceTemplate": (APPS, "main", "Instance template"),
    "compute.googleapis.com/InstanceGroup": (APPS, "main", "Instance group"),
    "compute.googleapis.com/InstanceGroupManager": (APPS, "main", "Managed instance group"),
    "compute.googleapis.com/InstanceSettings": (PLATFORM, "platform", "Zone instance settings"),
    "container.googleapis.com/Cluster": (APPS, "main", "GKE cluster"),
    "container.googleapis.com/NodePool": (APPS, "detail", "GKE node pool"),
    "appengine.googleapis.com/Application": (APPS, "main", "App Engine app"),
    "appengine.googleapis.com/Service": (APPS, "main", "App Engine service"),
    "appengine.googleapis.com/Version": (APPS, "detail", "App Engine version"),
    # Data & storage
    "storage.googleapis.com/Bucket": (DATA, "main", "Storage bucket"),
    "bigquery.googleapis.com/Dataset": (DATA, "main", "BigQuery dataset"),
    "bigquery.googleapis.com/Table": (DATA, "main", "BigQuery table"),
    "bigquerydatatransfer.googleapis.com/TransferConfig": (DATA, "main", "Scheduled query / transfer"),
    "sqladmin.googleapis.com/Instance": (DATA, "main", "Cloud SQL instance"),
    "firestore.googleapis.com/Database": (DATA, "main", "Firestore database"),
    "spanner.googleapis.com/Instance": (DATA, "main", "Spanner instance"),
    "bigtableadmin.googleapis.com/Instance": (DATA, "main", "Bigtable instance"),
    "redis.googleapis.com/Instance": (DATA, "main", "Memorystore Redis"),
    "memorystore.googleapis.com/Instance": (DATA, "main", "Memorystore instance"),
    "memorystore.googleapis.com/Backup": (BACKUP, "history", "Memorystore backup"),
    "memorystore.googleapis.com/BackupCollection": (BACKUP, "detail", "Memorystore backup collection"),
    "alloydb.googleapis.com/Cluster": (DATA, "main", "AlloyDB cluster"),
    "dataplex.googleapis.com/EntryGroup": (PLATFORM, "platform", "Dataplex entry group"),
    "composer.googleapis.com/Environment": (DATA, "main", "Composer (Airflow) environment"),
    "dataflow.googleapis.com/Job": (DATA, "history", "Dataflow job"),
    # Messaging & events
    "pubsub.googleapis.com/Topic": (MESSAGING, "main", "Pub/Sub topic"),
    "pubsub.googleapis.com/Subscription": (MESSAGING, "main", "Pub/Sub subscription"),
    "pubsub.googleapis.com/Snapshot": (MESSAGING, "detail", "Pub/Sub snapshot"),
    "eventarc.googleapis.com/Trigger": (MESSAGING, "main", "Eventarc trigger"),
    "cloudscheduler.googleapis.com/Job": (MESSAGING, "main", "Cloud Scheduler job"),
    "cloudtasks.googleapis.com/Queue": (MESSAGING, "main", "Cloud Tasks queue"),
    "workflows.googleapis.com/Workflow": (MESSAGING, "main", "Workflow"),
    # Networking
    "compute.googleapis.com/Network": (NETWORK, "main", "VPC network"),
    "compute.googleapis.com/Subnetwork": (NETWORK, "detail", "Subnet"),
    "compute.googleapis.com/Route": (NETWORK, "detail", "Route"),
    "compute.googleapis.com/Firewall": (NETWORK, "main", "Firewall rule"),
    "compute.googleapis.com/Address": (NETWORK, "main", "Static IP address"),
    "compute.googleapis.com/GlobalAddress": (NETWORK, "main", "Global static IP"),
    "compute.googleapis.com/ForwardingRule": (NETWORK, "main", "Load balancer rule"),
    "compute.googleapis.com/GlobalForwardingRule": (NETWORK, "main", "Load balancer rule"),
    "compute.googleapis.com/BackendService": (NETWORK, "main", "Load balancer backend"),
    "compute.googleapis.com/UrlMap": (NETWORK, "main", "Load balancer URL map"),
    "compute.googleapis.com/Router": (NETWORK, "main", "Cloud Router"),
    "compute.googleapis.com/SslCertificate": (NETWORK, "main", "SSL certificate"),
    "run.googleapis.com/DomainMapping": (NETWORK, "main", "Custom domain"),
    "dns.googleapis.com/ManagedZone": (NETWORK, "main", "DNS zone"),
    "vpcaccess.googleapis.com/Connector": (NETWORK, "main", "Serverless VPC connector"),
    "servicenetworking.googleapis.com/Connection": (NETWORK, "main", "Private service connection"),
    "servicedirectory.googleapis.com/Namespace": (NETWORK, "detail", "Service Directory namespace"),
    # Identity & security
    "iam.googleapis.com/ServiceAccount": (IDENTITY, "main", "Service account"),
    "iam.googleapis.com/ServiceAccountKey": (IDENTITY, "detail", "Service account key"),
    "iam.googleapis.com/Role": (IDENTITY, "main", "Custom IAM role"),
    "iam.googleapis.com/WorkloadIdentityPool": (IDENTITY, "main", "Workload identity pool"),
    "iam.googleapis.com/WorkloadIdentityPoolProvider": (IDENTITY, "detail", "Workload identity provider"),
    "secretmanager.googleapis.com/Secret": (IDENTITY, "main", "Secret (value never read)"),
    "secretmanager.googleapis.com/SecretVersion": (IDENTITY, "detail", "Secret version"),
    "cloudkms.googleapis.com/KeyRing": (IDENTITY, "main", "KMS key ring"),
    "cloudkms.googleapis.com/CryptoKey": (IDENTITY, "main", "KMS key"),
    # Build & deploy
    "cloudbuild.googleapis.com/Build": (BUILD, "history", "Cloud Build run"),
    "cloudbuild.googleapis.com/BuildTrigger": (BUILD, "main", "Build trigger"),
    "cloudbuild.googleapis.com/GlobalTriggerSettings": (PLATFORM, "platform", "Build trigger settings"),
    "artifactregistry.googleapis.com/Repository": (BUILD, "main", "Artifact repository"),
    "artifactregistry.googleapis.com/DockerImage": (BUILD, "detail", "Container image"),
    "containeranalysis.googleapis.com/Occurrence": (BUILD, "history", "Image scan result"),
    "clouddeploy.googleapis.com/DeliveryPipeline": (BUILD, "main", "Delivery pipeline"),
    "clouddeploy.googleapis.com/Target": (BUILD, "main", "Deploy target"),
    "clouddeploy.googleapis.com/Release": (BUILD, "history", "Release"),
    "clouddeploy.googleapis.com/Rollout": (BUILD, "history", "Rollout"),
    # Backup & DR
    "backupdr.googleapis.com/BackupVault": (BACKUP, "main", "Backup vault"),
    "backupdr.googleapis.com/BackupPlan": (BACKUP, "main", "Backup plan"),
    "backupdr.googleapis.com/BackupPlanAssociation": (BACKUP, "detail", "Backup plan association"),
    "backupdr.googleapis.com/BackupPlanRevision": (BACKUP, "detail", "Backup plan revision"),
    "backupdr.googleapis.com/DataSource": (BACKUP, "detail", "Backup data source"),
    "backupdr.googleapis.com/Backup": (BACKUP, "history", "Backup"),
    # Operations & logging
    "logging.googleapis.com/LogBucket": (OPS, "main", "Log bucket"),
    "logging.googleapis.com/LogSink": (OPS, "main", "Log sink (export)"),
    "monitoring.googleapis.com/AlertPolicy": (OPS, "main", "Alert policy"),
    "osconfig.googleapis.com/OSPolicyAssignment": (OPS, "detail", "OS policy assignment"),
    "osconfig.googleapis.com/OSPolicyAssignmentReport": (OPS, "history", "OS policy report"),
    # AI & ML
    "aiplatform.googleapis.com/Endpoint": (AI, "main", "Vertex AI endpoint"),
    "aiplatform.googleapis.com/Model": (AI, "main", "Vertex AI model"),
    "aiplatform.googleapis.com/MetadataStore": (PLATFORM, "platform", "Vertex AI metadata store"),
    "discoveryengine.googleapis.com/Collection": (PLATFORM, "platform", "Discovery Engine collection"),
    "cloudaicompanion.googleapis.com/Topic": (PLATFORM, "platform", "Gemini Code Assist topic"),
    # Platform & settings
    "cloudresourcemanager.googleapis.com/Project": (PLATFORM, "main", "Project"),
    "compute.googleapis.com/Project": (PLATFORM, "platform", "Compute project settings"),
    "serviceusage.googleapis.com/Service": (PLATFORM, "platform", "Enabled API"),
    "cloudbilling.googleapis.com/ProjectBillingInfo": (PLATFORM, "platform", "Billing link"),
}

# Fallback for types not listed above, by the service part of the type name.
SERVICE_GROUP = {
    "run": APPS, "cloudfunctions": APPS, "compute": APPS, "container": APPS, "appengine": APPS,
    "k8s.io": APPS, "apps.k8s.io": APPS, "batch.k8s.io": APPS,
    "storage": DATA, "bigquery": DATA, "sqladmin": DATA, "firestore": DATA, "spanner": DATA,
    "bigtableadmin": DATA, "redis": DATA, "memorystore": DATA, "alloydb": DATA, "dataproc": DATA,
    "dataflow": DATA, "composer": DATA, "datastream": DATA, "dataplex": DATA, "datacatalog": DATA,
    "pubsub": MESSAGING, "eventarc": MESSAGING, "cloudscheduler": MESSAGING,
    "cloudtasks": MESSAGING, "workflows": MESSAGING,
    "dns": NETWORK, "vpcaccess": NETWORK, "networkservices": NETWORK, "networksecurity": NETWORK,
    "certificatemanager": NETWORK, "servicenetworking": NETWORK, "servicedirectory": NETWORK,
    "iam": IDENTITY, "secretmanager": IDENTITY, "cloudkms": IDENTITY, "iap": IDENTITY,
    "cloudbuild": BUILD, "artifactregistry": BUILD, "clouddeploy": BUILD, "containeranalysis": BUILD,
    "backupdr": BACKUP,
    "logging": OPS, "monitoring": OPS, "osconfig": OPS,
    "aiplatform": AI, "discoveryengine": AI, "ml": AI, "notebooks": AI,
}


def classify(asset_type: str) -> tuple[str, str, str]:
    """Return (group, tier, friendly label) for any asset type, known or not."""
    if asset_type in TYPE_INFO:
        return TYPE_INFO[asset_type]
    service, _, kind = asset_type.partition("/")
    service = service.removesuffix(".googleapis.com")
    return SERVICE_GROUP.get(service, OTHER), "main", f"{service} {kind}".strip()
