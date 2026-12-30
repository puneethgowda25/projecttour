# CLAUDE.md: ProjectTour

Guidance for AI coding assistants working in this folder. Read README.md for the full
architecture, phase plan, and decision log.

## What this is
A read-only agent that gives a plain-language guided tour of **every resource** in a Google
Cloud project: full config and IAM for all types from **Cloud Asset Inventory (the only data
source)**, plus relationships derived from those configs. Gemini on Vertex AI writes the tour
(a summary) and answers follow-ups via tool calling (depth on demand).

Design rule: **simplest generic design.** The owner's goal is to list everything in a project,
simply. Logic must work for any asset type (config scanning, lookup tables). **Do not add
per-service collectors, APIs or roles** (BigQuery enrichers were deliberately removed on
2026-12-24) unless the owner asks for a fact Asset Inventory can't give.

## How we work
- **Learning project.** The owner is building their first agent. Explain the *what* and *why*
  of every step and point out best practices; don't just produce code.
- **Phase by phase.** Only work on the current phase (see README §6). Finish, verify, and
  explain it, then wait for the owner's go-ahead before the next phase.
- **Document everything.** After each phase, update README.md: phase status, phase notes
  (what/why), folder structure, decision log, and glossary if new terms appear. Update this
  file if rules or commands change.

## Hard rules (security)
- **Read-only, always.** Never call any API method that creates, modifies, or deletes cloud
  resources from app code.
- **Configuration and metadata only.** Never read table rows, bucket objects, database rows
  or secret values.
- **Least-privilege IAM.** Service account `projecttour-agent` has exactly three roles (set by
  `scripts/setup_service_account.sh`): `cloudasset.viewer` (target project), custom
  `projectTourProjectViewer` (only `resourcemanager.projects.get`, target project, for the project
  dropdown) and custom
  `projectTourGeminiCaller` (only `aiplatform.endpoints.predict`, host project). Never any
  BigQuery data/job role, `aiplatform.user`, editor, or owner.
  A new API need → add the single permission to a custom role, after reading the permission
  list of any predefined role you consider (names mislead).
- **Test permissions as the service account**, not with an Owner login (Owner hides gaps).
- **Redact before store or prompt.** Every resource config passes through `app/redact.py`
  before it is saved or sent to Gemini. Keep names, drop values. When unsure, redact. Any new
  sensitive pattern needs a unit test in `tests/test_redact.py`.
- **No API keys or secrets** in code or `.env`. Google Cloud auth is ADC only. The 2 login
  secrets live in Secret Manager; never print them or write them to a file.
- **This repo is public.** Committed files hold no real project ids, organization numbers,
  domains, service names or security findings: use placeholders (`my-project`, `example.com`).
  Real values stay in git-ignored `.env` and `evals/chat_*.json`. Scan before every push.
- Enforce safety with IAM and code, not with prompts.
- **Exception:** `scripts/create_sample_data.sh` is a dev-only setup script that writes sample
  data using the developer's own login. It is never imported or called by app code.

## Conventions
- Python 3.11+, type hints, short docstrings that explain *why*.
- Config comes from environment variables (`.env` locally); no hard-coded project IDs or
  model names.
- Facts come from code; the LLM only explains and reasons over tool results.
- Collectors must handle disabled APIs and permission errors gracefully (report, continue).
- Paginate API calls; cap what is sent to Gemini (summarize first).
- No agent framework in v1: the agent loop is hand-written.
- Pin exact dependency versions in `requirements.txt` once verified.

## Code layout
- `app/projects.py`: `readable_projects()` finds project ids for the dropdown (Resource Manager
  `projects:search`). Ids only; `/api/projects` filters them with the same organization rule.
- `app/config.py`: `Settings.from_env()`. The only place that reads env vars (besides `CACHE_DIR` in `pipeline.cache_dir()`).
- `app/models.py`: dataclasses. Collectors return these; nothing downstream sees raw API objects.
- `app/collectors/<source>.py`: each exposes `collect(settings) -> (items, warnings)`. Register
  new collectors in `app/collectors/__init__.py` (`_run` + `NEEDED_ROLE`).
  Only two: `assets.py` (every resource + full config) and `iam.py` (IAM policies), both Asset Inventory.
- `app/redact.py`: `redact(config) -> (clean_copy, redacted_paths)`. Called inside
  `assets.py` on every config. Any new collector that returns free-form config must call it.
- After changing redaction or touring a new project, run `scripts.audit_redaction` and
  review every flag. A real miss becomes a failing test first, then a rule.
- `app/projectmap/`: `build_project_map(snapshot) -> ProjectMap`, `summarize(map) -> dict`.
  Works offline from `.cache/snapshot-*.json`.
  - New GCP type → add a line to `categories.TYPE_INFO` (and optionally `facts.FACT_PATHS`).
    Don't add per-type logic unless config can't express the link (only 2 such cases exist:
    `build.add_short_name_edges`).
  - Every Edge must carry `evidence`. Never present `iam` ("allowed to") as actual use.
  - Scores and unused flags must always come with a human-readable reason.
  - Never group IAM connections in the summary (it hides which roles were granted).
- Read pipeline output critically after changes (as the end user would); a "working" run
  found 7 real issues in Phase 3. Pin real bugs with regression tests.
- `app/agent/`: `gemini.make_client(settings)`, `prompts.TOUR_SYSTEM` / `build_tour_prompt()`,
  `tour.generate_tour(summary, settings, client=None)` and `tour.check_tour(markdown, summary)`.
  - Prompt changes: bump `PROMPT_VERSION` (with a comment saying why), regenerate, require
    `check_tour` PASS **and** `finish_reason == STOP`, then human-review the meaning.
  - Data for the model always goes inside tags and is treated as untrusted (prompt injection).
  - Keep the Gemini client injectable; tests use a fake and never call the real model.
  - Resource names are NOT unique (VM and disk can share a name): look up by full id or type + name.
- Agent (Phase 5): `tools.ProjectTools` (6 read-only tools over saved data) + `tools.DECLARATIONS`
  (explicit JSON Schema) + `chat.ChatSession.ask()` (hand-written loop, `MAX_STEPS = 8`).
  - Tools must stay read-only and never call Google APIs; cap their output size; return
    `{"error": ...}` for bad input instead of raising.
  - Adding a tool: method + entry in `DECLARATIONS` + mention in `CHAT_SYSTEM` if needed + test in
    `tests/test_agent.py`. Prefer a new tool over raising `MAX_STEPS` when a common question
    needs many calls.
  - After prompt/tool changes: bump `CHAT_PROMPT_VERSION`, run `pytest`, then run
    `scripts.eval_chat` at least twice. When an eval fails, decide whether the agent or the eval
    is wrong before changing either.
  - Eval cases live in `evals/chat_<project>.json` (question, must_include, any_of).
- Web (Phase 6): `app/pipeline.py` holds the steps (collect, overview, tour, cache files);
  `app/web/main.py` (`create_app(...)`) only validates input, checks access and formats output.
  - Every project id goes through `pipeline.validate()` before touching a file (path traversal).
  - Model output reaches the browser only as server-rendered markdown with HTML disabled
    (`MARKDOWN`); in `app.js` use `textContent`, never `innerHTML`, for anything else. Keep the CSP.
- Login (Phase 8): the service is public on Cloud Run, so **the app's checks are the only guard**.
  - `app/web/auth.py`: Google sign-in; `hd` must be an allowed Workspace domain.
  - Every new `/api` route depends on `current_user`; anything about a project depends on
    `allowed_project` (organization rule). Only `/api/health` is open.
  - Keep fail-closed config, the Origin check on POSTs, the session cookie flags and the CSP.
  - `create_app` takes fakes for collector, Gemini, login, organization lookup and project
    lister; tests must pass them (no network).
- UI: `hidden` must win over CSS `display` rules. Assets are versioned (`?v=`). White text needs
  4.5:1 contrast (use `--fill`). Controls are at least 44px on touch screens. No endless motion
  except loading indicators. There are no JS tests and no Node here: check changes in a browser.
- Deploy (Phase 7): `scripts/deploy.sh` (Cloud Build from `Dockerfile` → Cloud Run `projecttour`,
  `asia-south1`, runs as `projecttour-agent`, `--max-instances 1`). Config via `--set-env-vars`.
  - Keep `.env`, `.cache`, `.venv` and credentials in both `.gcloudignore` and `.dockerignore`.
  - The image contains only `app/` and runs as a non-root user.
  - A deploy clears the saved snapshots and tours (`/tmp`).
  - After a deploy, verify: page → 200, `/api/me` without sign-in → 401, Collect has no
    `collector_warnings`, tour check PASS with `finish_reason` STOP.
  - New endpoint → test in `tests/test_web.py` with the fake collector/Gemini (no network).
- Keep decision logic in pure functions (like `references.Resolver`, `facts.extract_facts`) and unit-test them in
  `tests/` with fake objects (`types.SimpleNamespace`); tests must not need network access.
- Activity (job history, who read/wrote what) is NOT collected; prompts say so. Evidence kinds
  are only `config`, `name`, `iam`.

## Commands
```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt -r requirements-dev.txt  # setup
cp .env.example .env                                                 # config
.venv/bin/python scripts/check_setup.py                              # verify connections
bash scripts/create_sample_data.sh                                   # dev-only sample data
.venv/bin/python -m scripts.run_collectors [--project ID]            # collect snapshot
.venv/bin/python -m scripts.audit_redaction                          # audit redaction (paths only)
.venv/bin/python -m scripts.build_map [--project ID]                 # map + Gemini summary (offline)
.venv/bin/python -m scripts.generate_tour [--project ID]             # Gemini tour + automatic check
.venv/bin/python -m scripts.chat [--ask "question" ...]              # chat; shows tool steps
.venv/bin/python -m scripts.eval_chat [--only CASE_ID]               # chat eval set (real Gemini)
# web app on your machine (needs the login settings, see README setup step 7e):
OAUTH_CLIENT_SECRET="$(gcloud secrets versions access latest --secret projecttour-oauth-client-secret)" \
SESSION_SECRET="$(python3 -c 'import secrets; print(secrets.token_urlsafe(48))')" \
.venv/bin/uvicorn --factory app.web.main:create_app --host 127.0.0.1 --port 8080
.venv/bin/python -m pytest -q                                        # unit tests
bash scripts/setup_service_account.sh                                # identity + roles (TARGET_PROJECT=... per project)
bash scripts/setup_login_secrets.sh                                  # the 2 login secrets
bash scripts/deploy.sh                                               # build + deploy
```

## Dev data
`my-project` holds sample BigQuery datasets `raw` and `analytics` and a scheduled query
(created by `scripts/create_sample_data.sh`). They are toured as resources like any other.

## Settings (.env)
`GOOGLE_CLOUD_PROJECT` (host), `GOOGLE_CLOUD_LOCATION`, `GOOGLE_GENAI_USE_VERTEXAI`,
`GEMINI_MODEL`, `TARGET_PROJECT_ID` (project opened first), `OAUTH_CLIENT_ID`, `ALLOWED_ORGS`.
Optional limit: `MAX_ASSETS`. From Secret Manager, not `.env`: `OAUTH_CLIENT_SECRET`,
`SESSION_SECRET`.
