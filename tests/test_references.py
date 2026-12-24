"""Reference resolution: the 6 ways GCP configs point at other resources -> one standard key.

Examples come from the real my-project snapshot (Phase 3 probe).
"""

from app.projectmap.references import Resolver

R = Resolver(project_numbers={"123456789012": "my-project"})


def test_full_resource_name_and_project_number_normalized():
    # Same disk named with project number vs project id -> same key.
    a = R.resource_keys("//compute.googleapis.com/projects/123456789012/zones/z/disks/d", {})
    b = R.value_keys("projects/my-project/zones/z/disks/d")
    assert set(b) <= set(a)


def test_compute_api_url():
    keys = R.value_keys("https://www.googleapis.com/compute/v1/projects/my-project/global/networks/default")
    assert keys == ["path:projects/my-project/global/networks/default"]


def test_service_host_prefix():
    keys = R.value_keys("logging.googleapis.com/projects/my-project/locations/global/buckets/_Default")
    assert keys == ["path:projects/my-project/locations/global/buckets/_Default"]


def test_service_account_email_and_path_form():
    assert R.value_keys("cloud-build-sa@my-project.iam.gserviceaccount.com") == \
        ["email:cloud-build-sa@my-project.iam.gserviceaccount.com"]
    assert R.value_keys("projects/my-project/serviceAccounts/x@my-project.iam.gserviceaccount.com") == \
        ["email:x@my-project.iam.gserviceaccount.com"]
    assert R.value_keys("serviceAccount:x@p.iam.gserviceaccount.com") == ["email:x@p.iam.gserviceaccount.com"]


def test_container_image_points_to_its_repository():
    keys = R.value_keys("asia-docker.pkg.dev/my-project/web-site/web-site@sha256:abc")
    assert keys == ["path:projects/my-project/locations/asia/repositories/web-site"]


def test_bucket_and_service_urls():
    assert R.value_keys("gs://my-bucket/exports/file.csv") == ["bucket:my-bucket"]
    assert R.value_keys("https://web-frontend-abc123xyz-as.a.run.app") == \
        ["url:web-frontend-abc123xyz-as.a.run.app"]


def test_several_references_inside_one_string():
    value = '["https://a-1.run.app","https://b-2.run.app"]'  # a JSON list stored as a string
    assert R.value_keys(value) == ["url:a-1.run.app", "url:b-2.run.app"]


def test_resource_keys_include_numeric_id_alias_email_bucket_url():
    sa = R.resource_keys("//iam.googleapis.com/projects/my-project/serviceAccounts/123",
                         {"email": "Bot@my-project.iam.gserviceaccount.com"})
    assert "email:bot@my-project.iam.gserviceaccount.com" in sa
    vm = R.resource_keys("//compute.googleapis.com/projects/my-project/zones/z/instances/web",
                         {"id": "998877"})
    assert "path:projects/my-project/zones/z/instances/998877" in vm  # backups refer by id
    bucket = R.resource_keys("//storage.googleapis.com/my-bucket", {"name": "my-bucket"})
    assert "bucket:my-bucket" in bucket
    run = R.resource_keys("//run.googleapis.com/projects/p/locations/l/services/s",
                          {"status": {"url": "https://s-x.a.run.app"}})
    assert "url:s-x.a.run.app" in run


def test_plain_text_has_no_references():
    assert R.value_keys("Default route to the Internet.") == []
    assert R.value_keys("STANDARD") == []
