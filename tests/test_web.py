"""Web API tests: fake collector, fake Gemini, fake Google sign-in, temp cache. Includes attacks."""

from types import SimpleNamespace as NS

import pytest
from authlib.integrations.starlette_client import OAuthError
from fastapi.responses import RedirectResponse
from fastapi.testclient import TestClient
from google.api_core import exceptions as gexc

from app.agent.prompts import SECTIONS
from app.config import AuthSettings
from app.web.main import create_app
from tests.test_agent import ScriptedModels, reply
from tests.test_projectmap import snapshot

PROJECT = "proj-test"                       # belongs to organization 111 = example.com
OTHER_ORG_PROJECT = "other-company-proj"    # organization 222 = client.com
NO_ORG_PROJECT = "no-org-project"
UNREADABLE = "not-granted-proj"             # the agent has no role there
ORGS = {PROJECT: "111", OTHER_ORG_PROJECT: "222", NO_ORG_PROJECT: None}
AUTH = AuthSettings("client-id", "client-secret", "s" * 40, {"111": "example.com", "222": "client.com"}, None)
ANA = {"email": "ana@example.com", "email_verified": True, "hd": "example.com", "name": "Ana"}
BOB = {"email": "bob@example.com", "email_verified": True, "hd": "example.com", "name": "Bob"}


def fake_collector(settings):
    snap = snapshot()
    snap.project_id = settings.target_project
    return snap


def fake_org_lookup(project):
    if project not in ORGS:
        raise gexc.PermissionDenied("no access")
    return ORGS[project]


class FakeLogin:
    """Stands in for Google: 'redirect' jumps straight to our callback, 'claims' returns a test user."""
    def __init__(self):
        self.next_claims = ANA

    async def redirect(self, request, redirect_uri):
        self.redirect_uri = redirect_uri
        return RedirectResponse("/auth/callback?code=fake", status_code=302)

    async def claims(self, request):
        if isinstance(self.next_claims, Exception):
            raise self.next_claims
        return self.next_claims


def tour_reply(extra=""):
    body = "\n\n".join(f"## {s}\nAbout `web`." for s in SECTIONS)
    return NS(text=f"# Tour of {PROJECT}\n\n{body}{extra}",
              candidates=[NS(finish_reason=NS(name="STOP"))],
              usage_metadata=NS(prompt_token_count=1, candidates_token_count=1, thoughts_token_count=0))


def sign_in(client, claims=ANA):
    client.login.next_claims = claims
    return client.get("/auth/login")            # follows: Google (fake) -> /auth/callback -> /


@pytest.fixture
def make_client(tmp_path, monkeypatch):
    monkeypatch.setenv("CACHE_DIR", str(tmp_path))

    def make(replies=(), signed_in=True, lister=None):
        login = FakeLogin()
        app = create_app(collector=fake_collector, gemini_client=NS(models=ScriptedModels(replies)),
                         auth=AUTH, login=login, org_lookup=fake_org_lookup,
                         project_lister=lister or (lambda: [PROJECT, OTHER_ORG_PROJECT, NO_ORG_PROJECT,
                                                            UNREADABLE, "Bad_Id"]))
        client = TestClient(app)
        client.login = login
        if signed_in:
            sign_in(client)
        return client
    return make


def test_health_and_security_headers(make_client):
    r = make_client(signed_in=False).get("/api/health")
    assert r.status_code == 200 and r.json() == {"ok": True}      # public, and reveals nothing
    csp = r.headers["content-security-policy"]
    assert "script-src 'self'" in csp and "unsafe-inline" not in csp
    assert r.headers["x-content-type-options"] == "nosniff"


def test_project_list_shows_only_my_organization(make_client):
    r = make_client().get("/api/projects")
    assert r.status_code == 200 and r.json() == {"projects": [PROJECT]}


def test_project_list_needs_sign_in(make_client):
    assert make_client(signed_in=False).get("/api/projects").status_code == 401


def test_project_list_failure_does_not_break_the_page(make_client):
    def broken():
        raise RuntimeError("API not enabled: secret detail")
    r = make_client(lister=broken).get("/api/projects")
    assert r.status_code == 200 and r.json()["projects"] == []
    assert "type a project ID" in r.json()["warning"] and "secret detail" not in r.text


def test_page_is_served(make_client):
    r = make_client(signed_in=False).get("/")
    assert r.status_code == 200 and "/static/app.js" in r.text   # the page itself is public (shows sign-in)
    assert r.headers["cache-control"] == "no-cache"              # new deploys show at once, no stale CSS
    assert "/static/app.css?v=" in r.text and "{{v}}" not in r.text   # versioned: a new deploy = a new URL


@pytest.mark.parametrize("bad", ["Bad_Project", "ab", "x" * 40, "..%2F..%2Fetc", "proj-"])
def test_invalid_project_ids_rejected(make_client, bad):
    r = make_client().get(f"/api/projects/{bad}")
    assert r.status_code in (400, 404)      # 404 when the router itself rejects the path
    assert "etc" not in r.text or r.status_code == 404


def test_not_collected_then_collect_then_overview(make_client):
    client = make_client()
    r = client.get(f"/api/projects/{PROJECT}")
    assert r.status_code == 404 and "Collect" in r.json()["detail"]
    r = client.post(f"/api/projects/{PROJECT}/collect")
    assert r.status_code == 200 and r.json()["coverage"]["resources_total"] > 0
    assert client.get(f"/api/projects/{PROJECT}").json()["has_tour"] is False


def test_tour_is_generated_then_served_from_cache(make_client):
    client = make_client([tour_reply()])        # only ONE model reply available
    client.post(f"/api/projects/{PROJECT}/collect")
    first = client.post(f"/api/projects/{PROJECT}/tour", json={}).json()
    assert "<h2>" in first["html"] and first["run"]["finish_reason"] == "STOP"
    # The fake tour only mentions `web`, so the check rightly reports missing top resources:
    # the API must pass that verdict to the page, not hide it.
    assert first["check"]["passed"] is False and first["check"]["top_missing"]
    second = client.post(f"/api/projects/{PROJECT}/tour", json={})   # cached: no 2nd model call
    assert second.status_code == 200 and second.json()["markdown"] == first["markdown"]


def test_xss_in_model_output_is_neutralised(make_client):
    attack = '\n\n<script>alert(1)</script>\n\n<img src=x onerror=alert(2)>\n\n[click](javascript:alert(3))'
    client = make_client([tour_reply(attack)])
    client.post(f"/api/projects/{PROJECT}/collect")
    html = client.post(f"/api/projects/{PROJECT}/tour", json={}).json()["html"]
    assert "<script>" not in html and "&lt;script&gt;" in html     # shown as text, not run
    assert "<img" not in html
    assert 'href="javascript:' not in html


def test_chat_keeps_session_and_validates_input(make_client):
    client = make_client([reply(text="First answer."), reply(text="Follow-up answer.")])
    client.post(f"/api/projects/{PROJECT}/collect")
    a = client.post(f"/api/projects/{PROJECT}/chat", json={"message": "Hi"}).json()
    b = client.post(f"/api/projects/{PROJECT}/chat",
                    json={"message": "And?", "session_id": a["session_id"]}).json()
    assert a["session_id"] == b["session_id"] and "Follow-up" in b["html"]
    assert client.post(f"/api/projects/{PROJECT}/chat", json={"message": "x" * 2001}).status_code == 422
    assert client.post(f"/api/projects/{PROJECT}/chat", json={"message": ""}).status_code == 422


def test_chat_before_collect_is_a_clear_404(make_client):
    r = make_client().post(f"/api/projects/{PROJECT}/chat", json={"message": "Hi"})
    assert r.status_code == 404 and "Collect" in r.json()["detail"]


# ---- login: who may sign in ------------------------------------------------------------------

def test_sign_in_flow_sets_session_and_me(make_client):
    client = make_client(signed_in=False)
    assert client.get("/api/me").status_code == 401
    r = sign_in(client)
    assert r.status_code == 200 and str(r.url).endswith("/")
    assert client.login.redirect_uri == "http://testserver/auth/callback"
    me = client.get("/api/me").json()
    assert (me["email"], me["domain"]) == ("ana@example.com", "example.com")


@pytest.mark.parametrize("claims, message", [
    ({**ANA, "hd": None}, "Personal Google accounts"),
    ({**ANA, "email_verified": False}, "did not confirm"),
    ({**ANA, "hd": "random.org"}, "isn't set up"),
    (OAuthError("mismatching_state"), "Sign-in failed"),           # forged / replayed callback
])
def test_refused_sign_ins_get_no_session(make_client, claims, message):
    client = make_client(signed_in=False)
    r = sign_in(client, claims)
    assert "login_error=" in str(r.url) and message.split()[0] in r.url.params["login_error"]
    assert client.get("/api/me").status_code == 401


def test_every_api_route_needs_sign_in(make_client):
    client = make_client(signed_in=False)
    for method, path in [("GET", f"/api/projects/{PROJECT}"), ("POST", f"/api/projects/{PROJECT}/collect"),
                         ("POST", f"/api/projects/{PROJECT}/tour"), ("POST", f"/api/projects/{PROJECT}/chat")]:
        r = client.request(method, path, json={"message": "hi"})
        assert r.status_code == 401, path


def test_forged_cookie_is_ignored(make_client):
    client = make_client(signed_in=False)
    client.cookies.set("projecttour_session", "eyJ1c2VyIjogeyJlbWFpbCI6ICJldmUifX0=.forged.signature")
    assert client.get("/api/me").status_code == 401


def test_sign_out(make_client):
    client = make_client()
    assert client.get("/api/me").status_code == 200
    assert client.post("/auth/logout").json() == {"ok": True}
    assert client.get("/api/me").status_code == 401


# ---- access: which projects ------------------------------------------------------------------

@pytest.mark.parametrize("project, text", [
    (OTHER_ORG_PROJECT, "doesn't belong to your organization"),
    (NO_ORG_PROJECT, "doesn't belong to your organization"),
    (UNREADABLE, "cloudasset.viewer"),
])
def test_projects_outside_your_organization_are_refused(make_client, project, text):
    r = make_client().get(f"/api/projects/{project}")
    assert r.status_code == 403 and text in r.json()["detail"]


def test_other_company_user_cannot_see_our_project(make_client):
    client = make_client(signed_in=False)
    sign_in(client, {**ANA, "email": "carl@client.com", "hd": "client.com"})
    assert client.get(f"/api/projects/{PROJECT}").status_code == 403
    assert client.get(f"/api/projects/{OTHER_ORG_PROJECT}").status_code == 404   # allowed: just not collected


def test_cross_site_post_is_refused(make_client):
    client = make_client()
    r = client.post(f"/api/projects/{PROJECT}/collect", headers={"Origin": "https://evil.example"})
    assert r.status_code == 403 and "Cross-site" in r.json()["detail"]
    ok = client.post(f"/api/projects/{PROJECT}/collect", headers={"Origin": "http://testserver"})
    assert ok.status_code == 200


def test_chat_session_cannot_be_continued_by_another_user(make_client):
    client = make_client([reply(text="Ana's answer."), reply(text="Bob's own answer.")])
    client.post(f"/api/projects/{PROJECT}/collect")
    ana = client.post(f"/api/projects/{PROJECT}/chat", json={"message": "Hi"}).json()
    sign_in(client, BOB)
    bob = client.post(f"/api/projects/{PROJECT}/chat", json={"message": "Hi", "session_id": ana["session_id"]}).json()
    assert bob["session_id"] != ana["session_id"]      # Bob got a NEW chat, not Ana's history
