"""The login rules as pure functions: who may sign in, and who may see which project."""

import pytest

from app.config import AuthSettings, parse_allowed_orgs
from app.web.auth import LoginRefused, can_view, user_from_claims

ORGS = {"111": "example.com", "222": "client.com"}
DOMAINS = set(ORGS.values())


def claims(**overrides):
    return {"email": "Ana@Example.com", "email_verified": True, "hd": "example.com", "name": "Ana", **overrides}


def test_company_account_is_accepted_and_normalised():
    user = user_from_claims(claims(), DOMAINS)
    assert (user.email, user.domain, user.name) == ("ana@example.com", "example.com", "Ana")


@pytest.mark.parametrize("bad, reason", [
    ({"hd": None}, "Personal Google accounts"),          # gmail.com or a personal account using a work address
    ({"email_verified": False}, "did not confirm"),
    ({"email": ""}, "did not confirm"),
    ({"hd": "random.org"}, "isn't set up"),               # a Workspace we don't serve
])
def test_accounts_we_refuse(bad, reason):
    with pytest.raises(LoginRefused, match=reason):
        user_from_claims(claims(**bad), DOMAINS)


def test_can_view_only_own_organizations_projects():
    assert can_view("example.com", "111", ORGS)
    assert not can_view("example.com", "222", ORGS)       # another company's project
    assert not can_view("example.com", None, ORGS)        # project with no organization
    assert not can_view("example.com", "999", ORGS)       # organization not configured


def test_allowed_orgs_parsing_and_errors():
    assert parse_allowed_orgs("111111111111=example.com, 2=Client.COM") == {"111111111111": "example.com", "2": "client.com"}
    for bad in ("example.com", "abc=example.com", "1=nodot"):
        with pytest.raises(RuntimeError):
            parse_allowed_orgs(bad)


def test_login_fails_closed_when_not_configured(monkeypatch):
    for name in ("OAUTH_CLIENT_ID", "OAUTH_CLIENT_SECRET", "SESSION_SECRET", "ALLOWED_ORGS"):
        monkeypatch.setenv(name, "")
    with pytest.raises(RuntimeError, match="Login is not configured"):
        AuthSettings.from_env()
    monkeypatch.setenv("OAUTH_CLIENT_ID", "id"); monkeypatch.setenv("OAUTH_CLIENT_SECRET", "s")
    monkeypatch.setenv("ALLOWED_ORGS", "1=a.com"); monkeypatch.setenv("SESSION_SECRET", "short")
    with pytest.raises(RuntimeError, match="too short"):
        AuthSettings.from_env()
