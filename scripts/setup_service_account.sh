#!/usr/bin/env bash
# Phase 7: create the agent's own identity with READ-ONLY access. Run with YOUR login (an admin).
# Safe to re-run: every step checks or overwrites the same state.
#
# What it grants (and nothing else): THREE roles.
#   target project:  roles/cloudasset.viewer   every resource + full config + IAM policies
#                                              (Cloud Asset Inventory: the agent's only data source)
#   target project:  custom role "projectTourProjectViewer" = ONLY resourcemanager.projects.get
#                    (so the project appears in the app's dropdown). A project-level custom role
#                    only works in its own project, so it is created in each target.
#   host project:    custom role "projectTourGeminiCaller" = ONLY aiplatform.endpoints.predict
#                    (calls Gemini). Not roles/aiplatform.user: that has 208 create/update/delete
#                    permissions on Vertex AI resources we never need.
# Never: any BigQuery data/job role, editor, owner.
#
# Usage: HOST_PROJECT=... TARGET_PROJECT=... bash scripts/setup_service_account.sh
set -euo pipefail

if [[ -f "$(dirname "$0")/../.env" ]]; then set -a; . "$(dirname "$0")/../.env"; set +a; fi
HOST_PROJECT="${HOST_PROJECT:-${GOOGLE_CLOUD_PROJECT:?set GOOGLE_CLOUD_PROJECT in .env}}"
TARGET_PROJECT="${TARGET_PROJECT:-$HOST_PROJECT}"
SA_NAME="projecttour-agent"
SA="${SA_NAME}@${HOST_PROJECT}.iam.gserviceaccount.com"
ROLE_ID="projectTourGeminiCaller"

echo "== 1. Service account ${SA}"
if gcloud iam service-accounts describe "$SA" --project "$HOST_PROJECT" >/dev/null 2>&1; then
  echo "   exists"
else
  gcloud iam service-accounts create "$SA_NAME" --project "$HOST_PROJECT" \
    --display-name "ProjectTour agent (read-only)" \
    --description "Runs the ProjectTour web app. Read-only metadata access + Gemini calls."
fi

custom_role() {   # project role_id title description permission  (one-permission role)
  if gcloud iam roles describe "$2" --project "$1" >/dev/null 2>&1; then
    gcloud iam roles update "$2" --project "$1" --permissions "$5" --quiet >/dev/null
    echo "   $1  $2 exists (permissions re-applied: $5)"
  else
    gcloud iam roles create "$2" --project "$1" --title "$3" --description "$4" \
      --permissions "$5" --stage GA >/dev/null
    echo "   $1  $2 created ($5)"
  fi
}

echo "== 2. Custom role: Gemini caller (one permission)"
custom_role "$HOST_PROJECT" "$ROLE_ID" "ProjectTour Gemini caller" \
  "Call Gemini on Vertex AI. Nothing else." aiplatform.endpoints.predict

grant() {   # project role
  gcloud projects add-iam-policy-binding "$1" --member "serviceAccount:${SA}" --role "$2" \
    --condition None --quiet >/dev/null
  echo "   $1  $2"
}

echo "== 3. Read-only role on the target project"
grant "$TARGET_PROJECT" roles/cloudasset.viewer

custom_role "$TARGET_PROJECT" projectTourProjectViewer "ProjectTour project viewer" \
  "See that this project exists (for the app's project list). Nothing else." resourcemanager.projects.get
grant "$TARGET_PROJECT" "projects/${TARGET_PROJECT}/roles/projectTourProjectViewer"

echo "== 4. Gemini on the host project"
grant "$HOST_PROJECT" "projects/${HOST_PROJECT}/roles/${ROLE_ID}"

echo "== 5. Verify: every role this service account holds"
for p in $(printf '%s\n' "$HOST_PROJECT" "$TARGET_PROJECT" | sort -u); do
  gcloud projects get-iam-policy "$p" --flatten "bindings[].members" \
    --filter "bindings.members:serviceAccount:${SA}" --format "value(bindings.role)" \
    | sed "s/^/   ${p}  /"
done
