"""Turn the many ways GCP configs refer to resources into ONE standard key format.

GCP configs point at other resources in about six formats:
  https://www.googleapis.com/compute/v1/projects/p/global/networks/default   (API URL)
  projects/p/global/networks/default                                         (relative path)
  logging.googleapis.com/projects/p/... or //run.googleapis.com/projects/... (with service host)
  someone@p.iam.gserviceaccount.com, projects/p/serviceAccounts/<email>      (service account)
  asia-docker.pkg.dev/p/repo/image@sha256:...                                (container image)
  gs://bucket/path, https://svc-xyz.a.run.app                                (bucket, service URL)
and mix project IDs with project NUMBERS. Normalizing all of them to keys like
"path:projects/<id>/...", "email:...", "bucket:...", "url:<host>" lets one generic matcher
find relationships for every resource type. Pure logic, no network: see tests/test_references.py.
"""

import re

_TOKEN = re.compile(
    r"https?://[^\s\"',\]\[]+"                       # URLs
    r"|gs://[^\s\"',\]]+"                             # bucket paths
    r"|(?:serviceAccount:)?[\w.+-]+@[\w.-]+\.gserviceaccount\.com"  # service account emails
    r"|[a-z0-9-]+-docker\.pkg\.dev/[^\s\"',@:\]]+"   # container images
    r"|(?://)?(?:[\w-]+\.googleapis\.com/)?(?:projects|apps)/[^\s\"',\]]+"  # resource paths
)
_API_URL = re.compile(r"^https?://[\w.-]*googleapis\.com/[\w]+/v[\w]+/")
_HOST = re.compile(r"^(?://)?[\w-]+\.googleapis\.com/")
_IMAGE = re.compile(r"^([a-z0-9-]+)-docker\.pkg\.dev/([^/]+)/([^/]+)")


class Resolver:
    def __init__(self, project_numbers: dict[str, str]):
        """project_numbers maps project NUMBER -> project ID (both forms appear in names)."""
        self._numbers = project_numbers

    def path(self, raw: str) -> str:
        """Canonical relative path: no host prefix, project numbers replaced by IDs."""
        p = _API_URL.sub("", raw)
        p = _HOST.sub("", p).lstrip("/").rstrip("/")
        parts = p.split("/")
        if len(parts) > 1 and parts[0] == "projects" and parts[1] in self._numbers:
            parts[1] = self._numbers[parts[1]]
        return "/".join(parts)

    def value_keys(self, value: str) -> list[str]:
        """Every resource reference found inside one config string, as standard keys."""
        keys = []
        for token in _TOKEN.findall(value):
            key = self._token_key(token)
            if key and key not in keys:
                keys.append(key)
        return keys

    def _token_key(self, token: str) -> str | None:
        if "gserviceaccount.com" in token:
            return "email:" + token.rsplit("/", 1)[-1].removeprefix("serviceAccount:").lower()
        if token.startswith("gs://"):
            return "bucket:" + token[5:].split("/", 1)[0]
        if m := _IMAGE.match(token):
            location, project, repo = m.groups()
            return "path:" + self.path(f"projects/{project}/locations/{location}/repositories/{repo}")
        if token.startswith("http") and not _API_URL.match(token):
            return "url:" + token.split("://", 1)[1].split("/", 1)[0]
        return "path:" + self.path(token)

    def resource_keys(self, name: str, config: dict) -> list[str]:
        """All keys under which OTHER resources might refer to this one."""
        rel = self.path(name)
        keys = [f"path:{rel}"]
        rid = str(config.get("id", ""))
        if rid and "/" in rel and rid != rel.rsplit("/", 1)[-1]:
            keys.append(f"path:{rel.rsplit('/', 1)[0]}/{rid}")  # some refs use the numeric id
        if "gserviceaccount.com" in str(config.get("email", "")):
            keys.append("email:" + config["email"].lower())
        if name.startswith("//storage.googleapis.com/"):
            keys.append("bucket:" + str(config.get("name") or rel))
        status = config.get("status")
        urls = [status.get("url", "")] if isinstance(status, dict) else []
        urls.append(str(config.get("metadata", {}).get("annotations", {}).get("run.googleapis.com/urls", ""))
                    if isinstance(config.get("metadata"), dict) else "")
        for u in urls:
            keys.extend(k for k in self.value_keys(u) if k.startswith("url:") and k not in keys)
        if name.startswith("//run.googleapis.com/") and "/domainmappings/" in name:
            keys.append("url:" + rel.rsplit("/", 1)[-1])  # custom domain
        return keys
