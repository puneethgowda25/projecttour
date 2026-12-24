"""End-to-end test of build_project_map on a tiny fake project (no network).

The fake project mirrors patterns seen in the real one: a Cloud Run service with a custom
domain, its runtime service account and image repo, a bucket with an IAM grant, and a
BigQuery dataset with tables. Everything comes from Cloud Asset Inventory only.
"""

from app.models import IamBinding, IamPolicy, Resource, Snapshot
from app.projectmap.build import build_project_map

P, NUM = "proj", "123"
SA = "app-sa@proj.iam.gserviceaccount.com"


def res(name, asset_type, config, update="2026-12-01T00:00:00+00:00"):
    return Resource(name=name, asset_type=asset_type, display_name="", location="l", labels={},
                    create_time=None, update_time=update, state="", parent="", config=config,
                    redacted_paths=[])


def snapshot():
    run = f"//run.googleapis.com/projects/{P}/locations/l/services/web"
    resources = [
        res(f"//cloudresourcemanager.googleapis.com/projects/{NUM}", "cloudresourcemanager.googleapis.com/Project",
            {"projectNumber": NUM, "projectId": P}),
        res(run, "run.googleapis.com/Service", {
            "status": {"url": "https://web-abc.a.run.app"},
            "spec": {"template": {"spec": {"serviceAccountName": SA,
                                           "containers": [{"image": f"eu-docker.pkg.dev/{P}/apps/web@sha256:1"}]}}}}),
        res(f"//run.googleapis.com/projects/{NUM}/locations/l/revisions/web-001", "run.googleapis.com/Revision",
            {"metadata": {"labels": {"serving.knative.dev/service": "web"}}}),
        res(f"//run.googleapis.com/projects/{P}/locations/l/domainmappings/shop.example.com",
            "run.googleapis.com/DomainMapping", {"spec": {"routeName": "web"}}),
        res(f"//iam.googleapis.com/projects/{P}/serviceAccounts/999", "iam.googleapis.com/ServiceAccount", {"email": SA}),
        res(f"//iam.googleapis.com/projects/{P}/serviceAccounts/888", "iam.googleapis.com/ServiceAccount",
            {"email": "idle@proj.iam.gserviceaccount.com"}),
        res(f"//iam.googleapis.com/projects/{P}/serviceAccounts/777", "iam.googleapis.com/ServiceAccount",
            {"email": "builder@proj.iam.gserviceaccount.com"}),
        res(f"//cloudbuild.googleapis.com/projects/{NUM}/locations/l/builds/b1", "cloudbuild.googleapis.com/Build",
            {"serviceAccount": "projects/proj/serviceAccounts/builder@proj.iam.gserviceaccount.com"}),
        res(f"//artifactregistry.googleapis.com/projects/{P}/locations/eu/repositories/apps",
            "artifactregistry.googleapis.com/Repository", {}),
        res("//storage.googleapis.com/assets-bucket", "storage.googleapis.com/Bucket", {"name": "assets-bucket"}),
        res(f"//bigquery.googleapis.com/projects/{P}/datasets/d", "bigquery.googleapis.com/Dataset", {}),
    ] + [res(f"//bigquery.googleapis.com/projects/{P}/datasets/d/tables/{t}", "bigquery.googleapis.com/Table",
             {"type": "TABLE", "numTotalPhysicalBytes": "2048"}) for t in ("raw", "daily", "old")]
    iam = [IamPolicy("//storage.googleapis.com/assets-bucket", "storage.googleapis.com/Bucket",
                     [IamBinding("roles/storage.objectViewer", [f"serviceAccount:{SA}", "user:dev@example.com",
                                                                "serviceAccount:service-1@gcp-sa-x.iam.gserviceaccount.com"], None)])]
    return Snapshot(P, "2026-12-23T00:00:00+00:00", resources, iam, [])


PM = build_project_map(snapshot())


def edges(kind, evidence=None):
    return {(PM.nodes[e.src].name, PM.nodes[e.dst].name) for e in PM.edges
            if e.kind == kind and (evidence is None or e.evidence == evidence)}


def test_config_references_found():
    assert ("web", SA) in edges("runs as", "config")
    assert ("web", "apps") in edges("uses image")


def test_short_name_special_cases():
    assert ("shop.example.com", "web") in edges("routes to")
    assert ("web-001", "web") in edges("part of")   # revision named with project NUMBER still matches


def test_iam_grant_and_people_and_service_agents():
    assert (SA, "assets-bucket") in edges("has role", "iam")
    bucket = next(n for n in PM.nodes.values() if n.name == "assets-bucket")
    assert bucket.access == {"roles/storage.objectViewer": ["user:dev@example.com"]}
    assert PM.service_agents == ["service-1@gcp-sa-x.iam.gserviceaccount.com"]


def test_tables_are_part_of_their_dataset_with_facts_from_asset_config():
    assert ("daily", "d") in edges("part of", "name")
    daily = next(n for n in PM.nodes.values() if n.name == "daily")
    assert daily.facts["type"] == "TABLE" and daily.facts["physical bytes"] == "2048"


def test_only_generic_evidence_kinds():
    assert {e.evidence for e in PM.edges} <= {"config", "name", "iam"}


def test_scores_and_unused_flags_have_reasons():
    web = next(n for n in PM.nodes.values() if n.name == "web")
    assert "reachable from the internet" in web.reasons and "runs a workload" in web.reasons
    old = next(n for n in PM.nodes.values() if n.name == "old")
    assert old.unused_flags == []            # judged via its dataset, not flagged on its own
    dataset = next(n for n in PM.nodes.values() if n.name == "d")
    assert dataset.unused_flags and "not connected" in dataset.unused_flags[0]
    idle = next(n for n in PM.nodes.values() if n.name == "idle@proj.iam.gserviceaccount.com")
    assert idle.unused_flags and "runs as it" in idle.unused_flags[0]
    assert web.score > old.score


def test_service_account_used_only_by_history_is_not_unused():
    # Regression (2026-12-23): 39 old Cloud Build runs ran as cloud-deploy-sa, yet it was flagged
    # "nothing runs as it" because only main-tier resources were counted.
    builder = next(n for n in PM.nodes.values() if n.name == "builder@proj.iam.gserviceaccount.com")
    assert builder.unused_flags == []
