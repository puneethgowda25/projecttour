#!/usr/bin/env bash
# Phase 8: store the 2 login secrets in Secret Manager and let ONLY the agent read them.
# Run with YOUR login. Safe to re-run (adds a new secret version each time you enter a value).
#
#   projecttour-oauth-client-secret  the OAuth client secret from the Cloud Console (you paste it,
#                                    hidden; it never goes into a file or your shell history)
#   projecttour-session-key          random key that signs login cookies (generated here, never shown)
#
# The agent gets roles/secretmanager.secretAccessor on these two secrets only, not project-wide.
set -euo pipefail

if [[ -f "$(dirname "$0")/../.env" ]]; then set -a; . "$(dirname "$0")/../.env"; set +a; fi
HOST_PROJECT="${HOST_PROJECT:-${GOOGLE_CLOUD_PROJECT:?set GOOGLE_CLOUD_PROJECT in .env}}"
SA="projecttour-agent@${HOST_PROJECT}.iam.gserviceaccount.com"

ensure_secret() {
  gcloud secrets describe "$1" --project "$HOST_PROJECT" >/dev/null 2>&1 || \
    gcloud secrets create "$1" --project "$HOST_PROJECT" --replication-policy automatic \
      --labels app=projecttour >/dev/null
  gcloud secrets add-iam-policy-binding "$1" --project "$HOST_PROJECT" \
    --member "serviceAccount:${SA}" --role roles/secretmanager.secretAccessor --condition None >/dev/null
  echo "   $1 (agent can read it)"
}

echo "== 1. Secrets"
ensure_secret projecttour-oauth-client-secret
ensure_secret projecttour-session-key

echo "== 2. Session key"
if gcloud secrets versions list projecttour-session-key --project "$HOST_PROJECT" --filter state=ENABLED \
     --format "value(name)" 2>/dev/null | grep -q .; then
  echo "   already set (keeping it, so existing sign-ins stay valid)"
else
  python3 -c "import secrets; print(secrets.token_urlsafe(48), end='')" | \
    gcloud secrets versions add projecttour-session-key --project "$HOST_PROJECT" --data-file=- >/dev/null
  echo "   generated a random key"
fi

echo "== 3. OAuth client secret"
if [[ "${1:-}" == "--skip-client-secret" ]]; then
  echo "   skipped"
else
  read -rsp "   Paste the Client secret (hidden), then Enter: " CLIENT_SECRET; echo
  [[ -n "$CLIENT_SECRET" ]] || { echo "   nothing entered, stopping"; exit 1; }
  printf '%s' "$CLIENT_SECRET" | \
    gcloud secrets versions add projecttour-oauth-client-secret --project "$HOST_PROJECT" --data-file=- >/dev/null
  unset CLIENT_SECRET
  echo "   stored"
fi
