"""All settings in one place, read from environment variables (.env locally).

Why one place: the rest of the code asks `Settings` for values and never reads os.environ
itself, so changing a setting (model name, limits) never means hunting through files.
"""

import os
from dataclasses import dataclass

from dotenv import load_dotenv


@dataclass(frozen=True)  # frozen: settings can't be changed by accident at runtime
class Settings:
    host_project: str          # where Gemini runs and is billed
    target_project: str        # the project being toured
    location: str              # Vertex AI region for Gemini
    model: str                 # Gemini model name
    max_assets: int            # safety cap so huge projects can't hang the tool

    @classmethod
    def from_env(cls, target_project: str | None = None) -> "Settings":
        load_dotenv()
        host = os.environ.get("GOOGLE_CLOUD_PROJECT", "")
        if not host:
            raise RuntimeError("GOOGLE_CLOUD_PROJECT is not set. Copy .env.example to .env.")
        return cls(
            host_project=host,
            target_project=target_project or os.getenv("TARGET_PROJECT_ID") or host,
            location=os.getenv("GOOGLE_CLOUD_LOCATION", "global"),
            model=os.getenv("GEMINI_MODEL", "gemini-3.8-flash"),
            max_assets=int(os.getenv("MAX_ASSETS", "5000")),
        )


@dataclass(frozen=True)
class AuthSettings:
    """Sign-in settings for the web app (Phase 8). Secrets come from Secret Manager on Cloud Run
    (mounted as env vars) and from your shell locally: never from a file in the repo.

    No "login off" switch on purpose: if anything is missing the app refuses to start
    (fail closed), so a config mistake can never publish the app without login.
    """
    client_id: str                 # OAuth client ID (public, like the app's name)
    client_secret: str             # OAuth client secret (Secret Manager)
    session_secret: str            # key that signs the login cookie (Secret Manager)
    allowed_orgs: dict[str, str]   # organization id -> the Workspace domain allowed to see its projects
    public_url: str | None         # e.g. https://projecttour-....run.app; None locally (use the request URL)

    @classmethod
    def from_env(cls) -> "AuthSettings":
        load_dotenv()
        names = ("OAUTH_CLIENT_ID", "OAUTH_CLIENT_SECRET", "SESSION_SECRET", "ALLOWED_ORGS")
        missing = [n for n in names if not os.getenv(n)]
        if missing:
            raise RuntimeError(f"Login is not configured, missing: {', '.join(missing)}. See README 'Phase 8'.")
        secret = os.environ["SESSION_SECRET"]
        if len(secret) < 32:
            raise RuntimeError("SESSION_SECRET is too short (need 32+ random characters).")
        return cls(
            client_id=os.environ["OAUTH_CLIENT_ID"],
            client_secret=os.environ["OAUTH_CLIENT_SECRET"],
            session_secret=secret,
            allowed_orgs=parse_allowed_orgs(os.environ["ALLOWED_ORGS"]),
            public_url=(os.getenv("PUBLIC_URL") or "").rstrip("/") or None,
        )


def parse_allowed_orgs(text: str) -> dict[str, str]:
    """"111111111111=example.com,123=client.com" -> {"111111111111": "example.com", ...}"""
    orgs = {}
    for part in filter(None, (p.strip() for p in text.split(","))):
        org, sep, domain = part.partition("=")
        if not sep or not org.strip().isdigit() or "." not in domain:
            raise RuntimeError(f"ALLOWED_ORGS entry {part!r} must look like 111111111111=example.com")
        orgs[org.strip()] = domain.strip().lower()
    return orgs
