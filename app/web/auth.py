"""Sign in with Google, and the access rule: people from a company see that company's projects.

Two separate questions, two separate checks:
  1. WHO are you?            Google sign-in (OAuth 2.0 / OpenID Connect). Google verifies the
                             password and 2-step; we receive a signed ID token and Authlib
                             verifies it (signature, issuer, audience = our client, expiry, nonce).
  2. WHAT may you see?       can_view(): the project's organization must be mapped, in
                             ALLOWED_ORGS, to the user's verified Workspace domain.

Why the "hd" claim and not the email text: anyone can create a personal Google account with an
address ending in @example.com. Only accounts that really belong to the example.com Google Workspace
carry hd="example.com", and Google signs that.

The rules are pure functions (user_from_claims, can_view) so tests cover them without Google.
"""

from dataclasses import dataclass

from authlib.integrations.starlette_client import OAuth

GOOGLE_METADATA = "https://accounts.google.com/.well-known/openid-configuration"
SCOPES = "openid email profile"      # only "who are you": nothing about the user's files or projects


class LoginRefused(Exception):
    """Google signed the user in, but we don't accept this account (shown to the user)."""


@dataclass(frozen=True)
class User:
    email: str
    name: str
    domain: str                      # verified Google Workspace domain (the "hd" claim)


def user_from_claims(claims: dict, allowed_domains: set[str]) -> User:
    email = (claims.get("email") or "").lower()
    if not email or claims.get("email_verified") is not True:
        raise LoginRefused("Google did not confirm this email address.")
    domain = (claims.get("hd") or "").lower()
    if not domain:
        raise LoginRefused("Please sign in with your company Google account. Personal Google accounts can't be used.")
    if domain not in allowed_domains:
        raise LoginRefused(f"Your organization ({domain}) isn't set up for ProjectTour.")
    return User(email=email, name=claims.get("name") or email, domain=domain)


def can_view(user_domain: str, project_org: str | None, allowed_orgs: dict[str, str]) -> bool:
    """True only if the project belongs to an organization mapped to the user's domain.
    Projects without an organization are never shown (we can't tell whose they are)."""
    return bool(project_org) and allowed_orgs.get(project_org) == user_domain


class GoogleLogin:
    """Thin wrapper around Authlib, so tests can swap in a fake that never calls Google."""

    def __init__(self, client_id: str, client_secret: str):
        oauth = OAuth()
        oauth.register("google", server_metadata_url=GOOGLE_METADATA, client_id=client_id,
                       client_secret=client_secret, client_kwargs={"scope": SCOPES})
        self._google = oauth.google

    async def redirect(self, request, redirect_uri: str):
        """Send the browser to Google's sign-in page. Authlib stores a random state + nonce in the
        session so the callback can prove it answers OUR request (stops login CSRF and replay)."""
        return await self._google.authorize_redirect(request, redirect_uri, prompt="select_account")

    async def claims(self, request) -> dict:
        """Back from Google: check state, swap the one-time code for tokens, verify the ID token."""
        token = await self._google.authorize_access_token(request)
        return dict(token["userinfo"])
