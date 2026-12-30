"""ProjectTour web app: a small JSON API + one static page, behind "Sign in with Google".

Run locally (login secrets as shell variables, see README "Phase 8"):
    .venv/bin/uvicorn --factory app.web.main:create_app --host 127.0.0.1 --port 8080
On Cloud Run the container listens on 0.0.0.0; the service is publicly reachable and THIS app
enforces sign-in, so every /api route depends on current_user() + the organization check.

Security:
  - Login: Google sign-in (app/web/auth.py). Session = signed cookie (HttpOnly, SameSite=Lax,
    Secure on https, 8 hours). Fails closed: no login settings -> the app won't start.
  - Access: a project is shown only if its organization maps to the user's Workspace domain.
  - Cross-site requests: SameSite cookie + POSTs with a foreign Origin are refused.
  - XSS: tour/chat markdown is rendered HERE with raw HTML disabled; the page inserts other
    text with textContent. A strict Content-Security-Policy allows only our own script file.
  - Path traversal: project ids are validated (pipeline.validate) before touching files.
  - Errors return a short message, never a stack trace.
"""

import hashlib
import logging
import threading
import time
import uuid
from collections import OrderedDict
from pathlib import Path
from urllib.parse import quote

from authlib.integrations.starlette_client import OAuthError
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from google.api_core import exceptions as gexc
from markdown_it import MarkdownIt
from pydantic import BaseModel, Field
from starlette.middleware.sessions import SessionMiddleware

from app import pipeline
from app.agent.chat import ChatSession
from app.agent.tools import ProjectTools
from app.collectors import collect_snapshot
from app.collectors.assets import organization_of
from app.config import AuthSettings, Settings
from app.projectmap.build import build_project_map
from app.projects import readable_projects
from app.web.auth import GoogleLogin, LoginRefused, User, can_view, user_from_claims

# Uvicorn configures only its own loggers; without this our INFO lines (sign-ins, chat steps)
# would be dropped. On Cloud Run, stdout/stderr go to Cloud Logging automatically.
logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
log = logging.getLogger("projecttour")
STATIC = Path(__file__).parent / "static"
MAX_SESSIONS = 100
SESSION_HOURS = 8
ORG_CACHE_SECONDS = 600      # project -> organization rarely changes; re-check every 10 minutes
LIST_CACHE_SECONDS = 300     # a newly granted project shows in the dropdown within 5 minutes
# "commonmark" + html=False: raw <script>/<img onerror> in markdown is escaped, not rendered.
# markdown-it also refuses javascript: links by default.
MARKDOWN = MarkdownIt("commonmark", {"html": False}).enable("table")
SECURITY_HEADERS = {
    "Content-Security-Policy": "default-src 'self'; script-src 'self'; style-src 'self'; "
                               "img-src 'self' data:; object-src 'none'; frame-ancestors 'none'; "
                               "base-uri 'none'; form-action 'self'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}
# Fingerprint of our CSS + JS. The page links app.css?v=<this>, so every deploy that changes them
# gets a new URL and browsers can never mix a new page with an old cached stylesheet.
ASSET_VERSION = hashlib.sha256(b"".join((STATIC / f).read_bytes() for f in ("app.css", "app.js"))).hexdigest()[:12]
PAGE = (STATIC / "app.html").read_text().replace("{{v}}", ASSET_VERSION)


class TourRequest(BaseModel):
    refresh: bool = False


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    session_id: str | None = Field(default=None, max_length=64)


def create_app(collector=collect_snapshot, gemini_client=None, auth: AuthSettings | None = None,
               login: GoogleLogin | None = None, org_lookup=organization_of,
               project_lister=readable_projects) -> FastAPI:
    """App factory: tests pass a fake collector, Gemini, login and Google lookups."""
    auth = auth or AuthSettings.from_env()          # fail closed: raises if login isn't configured
    login = login or GoogleLogin(auth.client_id, auth.client_secret)
    allowed_domains = set(auth.allowed_orgs.values())

    app = FastAPI(title="ProjectTour", docs_url=None, redoc_url=None, openapi_url=None)
    app.mount("/static", StaticFiles(directory=STATIC), name="static")

    sessions: OrderedDict[str, tuple[str, str, ChatSession]] = OrderedDict()  # id -> (user, project, chat)
    tools_cache: dict[str, ProjectTools] = {}
    org_cache: dict[str, tuple[str | None, float]] = {}
    collect_locks: dict[str, threading.Lock] = {}
    project_list: list[tuple[list[str], float]] = []      # at most one cached entry
    lock = threading.Lock()

    def origin_of(request: Request) -> str:
        return auth.public_url or f"{request.url.scheme}://{request.url.netloc}"

    # -- who is signed in, and may they see this project? ------------------------------------
    def current_user(request: Request) -> User:
        data = request.session.get("user")
        if not data:
            raise HTTPException(401, "Please sign in.")
        return User(**data)

    def settings_for(project: str) -> Settings:
        try:
            return Settings.from_env(target_project=pipeline.validate(project))
        except pipeline.InvalidProjectId as exc:
            raise HTTPException(400, str(exc))

    def organization(project: str) -> str | None:
        cached = org_cache.get(project)
        if cached and time.monotonic() - cached[1] < ORG_CACHE_SECONDS:
            return cached[0]
        try:
            org = org_lookup(project)
        except (gexc.PermissionDenied, gexc.Forbidden, gexc.NotFound):
            raise HTTPException(403, f"ProjectTour can't read {project}. If it is your organization's project, "
                                     "ask its admin to grant roles/cloudasset.viewer to the ProjectTour service account.")
        org_cache[project] = (org, time.monotonic())
        return org

    def may_view(user: User, project: str) -> bool:
        return can_view(user.domain, organization(project), auth.allowed_orgs)

    def allowed_project(project: str, user: User = Depends(current_user)) -> Settings:
        settings = settings_for(project)                 # 400 for anything that isn't a project id
        if not may_view(user, project):
            log.warning("refused %s -> %s (organization %s)", user.email, project, organization(project))
            raise HTTPException(403, f"{project} doesn't belong to your organization ({user.domain}).")
        return settings

    # -- middleware ----------------------------------------------------------------------------
    @app.middleware("http")
    async def guard(request: Request, call_next):
        # Another website can make your browser send a POST here; browsers always add its Origin.
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            origin = request.headers.get("origin")
            if origin and origin != origin_of(request):
                response = JSONResponse({"detail": "Cross-site request refused."}, status_code=403)
                response.headers.update(SECURITY_HEADERS)
                return response
        response = await call_next(request)
        response.headers.update(SECURITY_HEADERS)
        if request.url.path == "/" or request.url.path.startswith("/static/"):
            response.headers["Cache-Control"] = "no-cache"   # revalidate (cheap 304) so new deploys show at once
        return response

    # Added last = outermost, so request.session works everywhere, including the guard above.
    app.add_middleware(SessionMiddleware, secret_key=auth.session_secret, session_cookie="projecttour_session",
                       max_age=SESSION_HOURS * 3600, same_site="lax",
                       https_only=bool(auth.public_url and auth.public_url.startswith("https://")))

    @app.exception_handler(pipeline.NotCollected)
    async def not_collected(_, exc):
        return JSONResponse({"detail": f"{exc}. Click Collect first."}, status_code=404)

    @app.exception_handler(Exception)
    async def unexpected(_, exc):   # log the details for us, show a short message to the user
        log.exception("unhandled error")
        return JSONResponse({"detail": f"Something went wrong ({type(exc).__name__}). See server log."},
                            status_code=500)

    # -- public: the page, a health check, and the sign-in steps -------------------------------
    @app.get("/", include_in_schema=False)
    def index():
        return HTMLResponse(PAGE)

    @app.get("/api/health")
    def health():
        return {"ok": True}

    @app.get("/auth/login")
    async def sign_in(request: Request):
        return await login.redirect(request, f"{origin_of(request)}/auth/callback")

    @app.get("/auth/callback")
    async def sign_in_callback(request: Request):
        try:
            user = user_from_claims(await login.claims(request), allowed_domains)
        except (OAuthError, LoginRefused) as exc:
            message = str(exc) if isinstance(exc, LoginRefused) else "Sign-in failed or expired. Please try again."
            log.warning("sign-in refused: %s", exc)
            return RedirectResponse(f"/?login_error={quote(message)}", status_code=303)
        request.session.clear()          # fresh session after sign-in (no fixation)
        request.session["user"] = vars(user)
        log.info("sign-in %s", user.email)
        return RedirectResponse("/", status_code=303)

    @app.post("/auth/logout")
    def sign_out(request: Request):
        request.session.clear()
        return {"ok": True}

    # -- signed in ----------------------------------------------------------------------------
    @app.get("/api/me")
    def me(user: User = Depends(current_user)):
        s = Settings.from_env()
        return {**vars(user), "model": s.model, "default_project": s.target_project}

    def tools_for(project: str) -> ProjectTools:
        if project not in tools_cache:
            snapshot = pipeline.load_snapshot(project)
            tools_cache[project] = ProjectTools(build_project_map(snapshot), snapshot)
        return tools_cache[project]

    def all_readable() -> list[str]:
        if not project_list or time.monotonic() - project_list[0][1] >= LIST_CACHE_SECONDS:
            project_list[:] = [(project_lister(), time.monotonic())]
        return project_list[0][0]

    @app.get("/api/projects")
    def list_projects(user: User = Depends(current_user)):
        """Only the projects this user may open: same organization rule as every other route."""
        try:
            readable = all_readable()
        except Exception:                      # the box still works by typing, so don't fail the page
            log.exception("could not list projects")
            return {"projects": [], "warning": "Couldn't list projects. You can still type a project ID."}
        mine = []
        for project in readable:
            try:
                settings_for(project)          # skip ids the app can't handle
                if may_view(user, project):
                    mine.append(project)
            except (HTTPException, gexc.GoogleAPIError):
                continue                       # not readable by the agent, or the lookup failed
        return {"projects": mine}

    @app.get("/api/projects/{project}")
    def get_overview(project: str, settings: Settings = Depends(allowed_project)):
        return pipeline.overview(project)

    @app.post("/api/projects/{project}/collect")
    def collect(project: str, settings: Settings = Depends(allowed_project),
                user: User = Depends(current_user)):   # plain def: runs in a thread, server stays responsive
        with lock:
            project_lock = collect_locks.setdefault(project, threading.Lock())
        if not project_lock.acquire(blocking=False):
            raise HTTPException(409, f"{project} is already being collected")
        try:
            log.info("collect %s by %s", project, user.email)
            result = pipeline.collect(settings, collector=collector)
        finally:
            project_lock.release()
        tools_cache.pop(project, None)      # chat must use the new data
        return result

    @app.post("/api/projects/{project}/tour")
    def tour(project: str, body: TourRequest, settings: Settings = Depends(allowed_project)):
        result = pipeline.get_tour(settings, refresh=body.refresh, client=gemini_client)
        return {**result, "html": MARKDOWN.render(result["markdown"])}

    @app.post("/api/projects/{project}/chat")
    def chat(project: str, body: ChatRequest, settings: Settings = Depends(allowed_project),
             user: User = Depends(current_user)):
        with lock:
            entry = sessions.get(body.session_id or "")
            if entry and entry[0] == user.email and entry[1] == project:   # only YOUR chat continues
                session_id, session = body.session_id, entry[2]
                sessions.move_to_end(session_id)
            else:
                session_id = uuid.uuid4().hex
                session = ChatSession(tools_for(project), settings, client=gemini_client)
                sessions[session_id] = (user.email, project, session)
                while len(sessions) > MAX_SESSIONS:
                    sessions.popitem(last=False)     # evict the least recently used
        started = time.monotonic()
        answer = session.ask(body.message)
        log.info("chat %s by %s: %d steps, %d tokens in, %.1fs", project, user.email, len(answer.steps),
                 answer.input_tokens, time.monotonic() - started)
        return {
            "session_id": session_id,
            "html": MARKDOWN.render(answer.text),
            "steps": [vars(s) for s in answer.steps],
            "input_tokens": answer.input_tokens,
            "output_tokens": answer.output_tokens,
            "seconds": answer.seconds,
            "hit_step_limit": answer.hit_step_limit,
        }

    return app
