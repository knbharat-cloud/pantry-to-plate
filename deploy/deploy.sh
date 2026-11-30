#!/usr/bin/env bash
# Deploy Pantry-to-Plate to Cloud Run from source (Cloud Build builds the Dockerfile).
#
# Usage:
#   PROJECT_ID=my-project [REGION=us-central1] [SERVICE=pantry-to-plate] ./deploy/deploy.sh
#
# Optional:
#   ALLOW_UNAUTHENTICATED=true   expose the service publicly (default: private, IAM-protected)
#   PANTRY_MODEL=gemini-2.5-flash
#
# Alternative (ADK-native packaging, also enables Cloud Trace export):
#   adk deploy cloud_run --project "$PROJECT_ID" --region "$REGION" \
#     --service_name "$SERVICE" --trace_to_cloud --with_ui ./pantry_to_plate
set -euo pipefail

: "${PROJECT_ID:?PROJECT_ID must be set}"
REGION="${REGION:-us-central1}"
SERVICE="${SERVICE:-pantry-to-plate}"
PANTRY_MODEL="${PANTRY_MODEL:-gemini-2.5-flash}"
ALLOW_UNAUTHENTICATED="${ALLOW_UNAUTHENTICATED:-false}"

cd "$(dirname "$0")/.."

echo ">> Enabling required APIs in ${PROJECT_ID}"
gcloud services enable \
  run.googleapis.com \
  artifactregistry.googleapis.com \
  cloudbuild.googleapis.com \
  aiplatform.googleapis.com \
  cloudtrace.googleapis.com \
  --project "${PROJECT_ID}"

if [[ "${ALLOW_UNAUTHENTICATED}" == "true" ]]; then
  AUTH_FLAG="--allow-unauthenticated"
else
  AUTH_FLAG="--no-allow-unauthenticated"
fi

echo ">> Deploying ${SERVICE} to Cloud Run (${REGION})"
gcloud run deploy "${SERVICE}" \
  --source . \
  --project "${PROJECT_ID}" \
  --region "${REGION}" \
  --port 8080 \
  --memory 1Gi \
  "${AUTH_FLAG}" \
  --set-env-vars "GOOGLE_GENAI_USE_VERTEXAI=TRUE,GOOGLE_CLOUD_PROJECT=${PROJECT_ID},GOOGLE_CLOUD_LOCATION=${REGION},ENABLE_CLOUD_TRACE=true,PANTRY_MODEL=${PANTRY_MODEL},LOG_LEVEL=INFO"

URL="$(gcloud run services describe "${SERVICE}" --project "${PROJECT_ID}" \
  --region "${REGION}" --format 'value(status.url)')"
echo ">> Deployed: ${URL}"
