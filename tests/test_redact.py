"""Redaction rules: every resource config passes through redact() before storage or Gemini.

Each test is one way a secret can hide inside a GCP resource config. If you discover a new
one, add a test here first, then make it pass.
"""

import copy

from app.redact import REDACTED, redact


def test_cloud_run_env_values_dropped_names_kept():
    cfg = {"spec": {"template": {"spec": {"containers": [{
        "image": "us-docker.pkg.dev/p/repo/api:1",
        "env": [{"name": "DATABASE_URL", "value": "postgres://u:hunter2@db/x"},
                {"name": "API_TOKEN", "valueFrom": {"secretKeyRef": {"name": "api-token", "key": "latest"}}}],
    }]}}}}
    out, paths = redact(cfg)
    env = out["spec"]["template"]["spec"]["containers"][0]["env"]
    assert env[0] == {"name": "DATABASE_URL", "value": REDACTED}
    # A reference to Secret Manager is not the secret itself: keep it (it's a useful relationship).
    assert env[1]["valueFrom"]["secretKeyRef"]["name"] == "api-token"
    assert out["spec"]["template"]["spec"]["containers"][0]["image"].endswith("api:1")
    assert paths  # we report what was redacted


def test_function_environment_variables_dict():
    cfg = {"serviceConfig": {"environmentVariables": {"MODE": "prod", "SECRET": "abc"}},
           "buildConfig": {"environmentVariables": {"GOOGLE_NODE_RUN_SCRIPTS": "x"}}}
    out, _ = redact(cfg)
    assert out["serviceConfig"]["environmentVariables"] == {"MODE": REDACTED, "SECRET": REDACTED}
    assert out["buildConfig"]["environmentVariables"] == {"GOOGLE_NODE_RUN_SCRIPTS": REDACTED}


def test_vm_metadata_items_startup_script_and_ssh_keys():
    cfg = {"metadata": {"items": [{"key": "startup-script", "value": "export PW=s3cret"},
                                  {"key": "ssh-keys", "value": "alice:ssh-rsa AAAA..."}]}}
    out, _ = redact(cfg)
    assert out["metadata"]["items"] == [{"key": "startup-script", "value": REDACTED},
                                        {"key": "ssh-keys", "value": REDACTED}]


def test_sensitive_key_names_anywhere():
    cfg = {"settings": {"rootPassword": "pw", "clientSecret": "cs", "apiKey": "k",
                        "private_key": "pk", "accessToken": "t", "credentials": {"a": 1}}}
    out, _ = redact(cfg)
    assert all(v == REDACTED for v in out["settings"].values())


def test_secret_looking_values_under_innocent_keys():
    cfg = {"note": "-----BEGIN PRIVATE KEY-----\nMIIE...\n-----END PRIVATE KEY-----",
           "config": "key=AIzaSyA1234567890abcdefghijklmnopqrstuv",
           "conn": "mysql://admin:topsecret@10.0.0.5:3306/app",
           "jwt": "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.abcdefghijklmnop"}
    out, _ = redact(cfg)
    assert out["note"] == REDACTED
    assert out["config"] == REDACTED
    assert out["conn"] == "mysql://admin:" + REDACTED + "@10.0.0.5:3306/app"  # keep host, hide password
    assert out["jwt"] == REDACTED


def test_normal_config_is_untouched():
    cfg = {"storageClass": "STANDARD", "location": "US", "labels": {"env": "dev"},
           "status": {"url": "https://order-api-xyz.a.run.app"},
           "serviceAccountName": "order-sa@p.iam.gserviceaccount.com",
           "iamConfiguration": {"publicAccessPrevention": "enforced"},
           "keyRing": "projects/p/locations/us/keyRings/main"}  # a KMS key *name*, not key material
    out, paths = redact(cfg)
    assert out == cfg
    assert paths == []


def test_input_is_not_modified():
    cfg = {"env": [{"name": "A", "value": "1"}]}
    original = copy.deepcopy(cfg)
    redact(cfg)
    assert cfg == original  # pure function: returns a new dict


# --- Found by auditing real snapshot data (2026-12-23): Cloud Build and OS policy configs ---

def test_cloud_build_env_as_key_equals_value_strings():
    cfg = {"steps": [{"env": ["MODE=prod", "DB_PASS=x"]}], "options": {"env": ["A=1"]}}
    out, _ = redact(cfg)
    assert out["steps"][0]["env"] == [f"MODE={REDACTED}", f"DB_PASS={REDACTED}"]
    assert out["options"]["env"] == [f"A={REDACTED}"]


def test_inline_scripts_are_redacted():
    cfg = {"steps": [{"name": "gcr.io/cloud-builders/gcloud", "script": "echo $TOKEN"}],
           "exec": {"enforce": {"script": "curl -H 'x: y' ..."}, "validate": {"interpreter": "SHELL"}}}
    out, _ = redact(cfg)
    assert out["steps"][0]["script"] == REDACTED
    assert out["steps"][0]["name"] == "gcr.io/cloud-builders/gcloud"
    assert out["exec"]["enforce"]["script"] == REDACTED
    assert out["exec"]["validate"]["interpreter"] == "SHELL"


def test_secret_flags_in_args():
    cfg = {"args": ["run", "deploy", "--password=abc", "--token", "xyz", "--image", "gcr.io/x"]}
    out, _ = redact(cfg)
    assert out["args"] == ["run", "deploy", f"--password={REDACTED}", "--token", REDACTED,
                           "--image", "gcr.io/x"]


def test_secret_flag_inside_any_command_string():
    out, _ = redact({"cmd": "mysql -h db --password=hunter2 app"})
    assert out["cmd"] == f"mysql -h db --password={REDACTED} app"


def test_user_defined_build_substitutions_redacted_builtins_kept():
    cfg = {"substitutions": {"SHORT_SHA": "abc123", "BRANCH_NAME": "main", "_REGION": "asia"}}
    out, _ = redact(cfg)
    assert out["substitutions"] == {"SHORT_SHA": "abc123", "BRANCH_NAME": "main", "_REGION": REDACTED}
