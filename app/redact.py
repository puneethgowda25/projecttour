"""Remove secret values from resource configs before they are stored or sent to Gemini.

Principle: keep NAMES, drop VALUES. "This service has an env var called DATABASE_URL" is
useful for a tour; the value is not, and may be a password. When unsure, redact:
over-redacting loses a detail, under-redacting leaks a secret.

Rules, applied while walking the whole config tree:
  1. Sensitive key names (password, secret, token, apiKey, ...) -> value redacted.
  2. Env-var maps (environmentVariables: {NAME: value}) -> every value redacted.
  3. Name/value lists (env: [{name, value}], metadata.items: [{key, value}]) -> value redacted;
     "KEY=VALUE" strings in env lists (Cloud Build) -> "KEY=[REDACTED]".
  4. Inline scripts (script, startupScript, userData) -> redacted whole.
  5. User-defined Cloud Build substitutions (_NAME) -> redacted; built-ins (COMMIT_SHA) kept.
  6. Secret flags in commands/args (--password=x, --token x) -> value redacted.
  7. Secret-looking strings anywhere (private keys, API keys, JWTs, URL passwords).

Rules 3b-6 were added after auditing a real snapshot (README Phase 2b notes): always audit
redaction against real data, then pin each finding with a test.

Pure function: returns a new dict plus the list of redacted paths; the input is untouched.
"""

import re

REDACTED = "[REDACTED]"

_SENSITIVE_KEY = re.compile(
    r"password|passwd|secret|token|api_?key|private_?key|credential|auth_?key", re.IGNORECASE
)
# Keys that mention "secret"/"token" but hold a reference or a setting, not the secret itself,
# e.g. secretKeyRef (points to Secret Manager), tokenType, secretVersion.
_SAFE_KEY_SUFFIXES = ("ref", "name", "names", "id", "ids", "version", "type", "enabled",
                      "count", "policy", "uri", "url")

_ENV_MAP_KEY = re.compile(r"env(ironment)?_?variables|envvars", re.IGNORECASE)
_NAME_VALUE_LIST_KEYS = {"env", "items", "environment", "envVars", "secretEnv"}
_SCRIPT_KEY = re.compile(r"^(script|startup[-_]?script\w*|shutdown[-_]?script\w*|user[-_]?data)$",
                         re.IGNORECASE)
_SECRET_WORD = r"[\w-]*(?:pass(?:word|wd)?|secret|token|api[-_]?key|credential)[\w-]*"
_SECRET_FLAG_ALONE = re.compile(rf"^--?{_SECRET_WORD}$", re.IGNORECASE)        # "--token" (value is next arg)
_SECRET_FLAG_INLINE = re.compile(rf"(--?{_SECRET_WORD}=)([^\s\"']+)", re.IGNORECASE)  # "--password=x"

_SECRET_VALUE_PATTERNS = [
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),        # PEM private key
    re.compile(r"AIza[0-9A-Za-z_\-]{35}"),                     # Google API key
    re.compile(r"eyJ[\w-]{5,}\.[\w-]{5,}\.[\w-]{5,}"),         # JWT
    re.compile(r"AKIA[0-9A-Z]{16}"),                           # AWS access key id
    re.compile(r"gh[pousr]_[0-9A-Za-z]{30,}"),                 # GitHub token
    re.compile(r"xox[baprs]-[0-9A-Za-z-]{10,}"),               # Slack token
]
_URL_PASSWORD = re.compile(r"([a-zA-Z][\w+.-]*://[^:/@\s]+:)([^@\s]+)(@)")  # scheme://user:PASS@host


def _is_sensitive_key(key: str) -> bool:
    return bool(_SENSITIVE_KEY.search(key)) and not key.lower().endswith(_SAFE_KEY_SUFFIXES)


def _redact_string(value: str, path: str, found: list[str]) -> str:
    if any(p.search(value) for p in _SECRET_VALUE_PATTERNS):
        found.append(path)
        return REDACTED
    cleaned = _URL_PASSWORD.sub(rf"\1{REDACTED}\3", value)
    cleaned = _SECRET_FLAG_INLINE.sub(rf"\1{REDACTED}", cleaned)
    if cleaned != value:
        found.append(path)
    return cleaned


def _walk(value, path: str, parent_key: str, found: list[str]):
    if isinstance(value, dict):
        out = {}
        for key, child in value.items():
            child_path = f"{path}.{key}" if path else key
            if _is_sensitive_key(key):
                out[key] = REDACTED
                found.append(child_path)
            elif _ENV_MAP_KEY.search(key) and isinstance(child, dict):
                out[key] = {name: REDACTED for name in child}
                found.extend(f"{child_path}.{name}" for name in child)
            elif _SCRIPT_KEY.match(key) and isinstance(child, str):
                out[key] = REDACTED
                found.append(child_path)
            elif key == "substitutions" and isinstance(child, dict):
                out[key] = {}
                for name, sub in child.items():
                    if name.startswith("_"):  # user-defined: may be a secret
                        out[key][name] = REDACTED
                        found.append(f"{child_path}.{name}")
                    else:                     # built-in (COMMIT_SHA, BRANCH_NAME...)
                        out[key][name] = _walk(sub, f"{child_path}.{name}", name, found)
            else:
                out[key] = _walk(child, child_path, key, found)
        return out

    if isinstance(value, list):
        out = []
        for i, item in enumerate(value):
            item_path = f"{path}[{i}]"
            if (parent_key in _NAME_VALUE_LIST_KEYS and isinstance(item, dict)
                    and "value" in item and ("name" in item or "key" in item)):
                rest = {k: v for k, v in item.items() if k != "value"}
                cleaned = _walk(rest, item_path, parent_key, found)
                cleaned["value"] = REDACTED
                found.append(f"{item_path}.value")
                out.append({k: cleaned[k] for k in item})  # keep original key order
            elif parent_key in _NAME_VALUE_LIST_KEYS and isinstance(item, str) and "=" in item:
                out.append(item.split("=", 1)[0] + "=" + REDACTED)   # Cloud Build "KEY=VALUE"
                found.append(item_path)
            elif (i > 0 and isinstance(item, str) and isinstance(value[i - 1], str)
                    and _SECRET_FLAG_ALONE.match(value[i - 1])):
                out.append(REDACTED)                                 # value after "--token"
                found.append(item_path)
            else:
                out.append(_walk(item, item_path, parent_key, found))
        return out

    if isinstance(value, str):
        return _redact_string(value, path, found)

    return value  # numbers, booleans, None


def redact(config: dict) -> tuple[dict, list[str]]:
    """Return (redacted copy of config, list of paths that were redacted)."""
    found: list[str] = []
    return _walk(config, "", "", found), found
