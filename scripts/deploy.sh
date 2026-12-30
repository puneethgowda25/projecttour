#!/usr/bin/env bash
# Build the container with Cloud Build and deploy it to Cloud Run. Safe to re-run: each run
# creates a new revision. Run scripts/setup_service_account.sh and scripts/setup_login_secrets.sh first.
#
# Key choices (see README "Phase 7" and "Phase 8" notes):
#   --service-account        runs as the read-only identity, not the default compute SA (often broad)
#   --allow-unauthenticated  the URL is reachable by anyone, because the APP now enforces
#                            "Sign in with Google" + the organization rule on every /api route.
#   --set-secrets            the 2 login secrets come from Secret Manager, never from a file.
#   --max-instances 1        chat sessions + cache live in memory; one instance keeps them
#                            consistent and caps cost.
#   --timeout 300            Collect and a new tour run inside one request.
#   OAUTH_CLIENT_ID, ALLOWED_ORGS are read from .env (not secret); .env itself is never uploaded.
set -euo pipefail

cd "$(dirname "$0")/.."
if [[ -f .env ]]; then set -a; . ./.env; set +a; fi

HOST_PROJECT="${HOST_PROJECT:-${GOOGLE_CLOUD_PROJECT:?set GOOGLE_CLOUD_PROJECT in .env}}"
TARGET_PROJECT="${TARGET_PROJECT:-$HOST_PROJECT}"
REGION="${REGION:-asia-south1}"
SERVICE="projecttour"
SA="projecttour-agent@${HOST_PROJECT}.iam.gserviceaccount.com"
MODEL="${GEMINI_MODEL:-gemini-3.8-flash}"
: "${OAUTH_CLIENT_ID:?set OAUTH_CLIENT_ID in .env (from the Cloud Console OAuth client)}"
: "${ALLOWED_ORGS:?set ALLOWED_ORGS in .env, e.g. 111111111111=example.com}"
PROJECT_NUMBER="$(gcloud projects describe "$HOST_PROJECT" --format 'value(projectNumber)')"
PUBLIC_URL="https://${SERVICE}-${PROJECT_NUMBER}.${REGION}.run.app"

gcloud run deploy "$SERVICE" \
  --project "$HOST_PROJECT" \
  --region "$REGION" \
  --source . \
  --service-account "$SA" \
  --allow-unauthenticated \
  --memory 1Gi --cpu 1 \
  --min-instances 0 --max-instances 1 \
  --timeout 300 \
  --labels app=projecttour \
  --set-secrets "OAUTH_CLIENT_SECRET=projecttour-oauth-client-secret:latest,SESSION_SECRET=projecttour-session-key:latest" \
  --set-env-vars "^|^GOOGLE_CLOUD_PROJECT=${HOST_PROJECT}|TARGET_PROJECT_ID=${TARGET_PROJECT}|GOOGLE_CLOUD_LOCATION=global|GOOGLE_GENAI_USE_VERTEXAI=True|GEMINI_MODEL=${MODEL}|OAUTH_CLIENT_ID=${OAUTH_CLIENT_ID}|ALLOWED_ORGS=${ALLOWED_ORGS}|PUBLIC_URL=${PUBLIC_URL}" \
  --quiet

echo
echo "Deployed. Open ${PUBLIC_URL} and sign in with your company Google account."
