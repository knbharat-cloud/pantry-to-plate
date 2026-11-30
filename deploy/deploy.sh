#!/usr/bin/env bash
# Quick start: deploy Pantry-to-Plate to Cloud Run from source in one command (Cloud Build builds
# the Dockerfile). Good for a throwaway demo project.
#
# RECOMMENDED PATH: Terraform in deploy/terraform (make tf-plan / make tf-apply). It declares the
# same service plus a least-privilege runtime service account, an Artifact Registry repository,
# keyless GitHub Actions deploys (Workload Identity Federation) and remote state, and it is what
# .github/workflows/deploy.yml applies. See docs/deployment.md.
# Don't run this script against a service that Terraform manages: the next `terraform apply`
# reverts whatever it changed.
#
# Usage:
#   PROJECT_ID=my-project [REGION=us-central1] [SERVICE=pantry-to-plate] ./deploy/deploy.sh
#
# Optional:
#   ALLOW_UNAUTHENTICATED=true   expose the service publicly (default: private, IAM-protected)
#   SERVICE_ACCOUNT=<email>      runtime identity (default: the Compute Engine default account)
#   PANTRY_MODEL=gemini-3.5-flash  PANTRY_FAST_MODEL=gemini-3.5-flash-lite
#   PANTRY_SMART_MODEL=gemini-3.5-pro
#   MIN_INSTANCES=0  MAX_INSTANCES=3
#
# Alternative (ADK-native packaging, also enables Cloud Trace export):
#   adk deploy cloud_run --project "$PROJECT_ID" --region "$REGION" \
#     --service_name "$SERVICE" --trace_to_cloud --with_ui ./pantry_to_plate
set -euo pipefail

: "${PROJECT_ID:?PROJECT_ID must be set}"
REGION="${REGION:-us-central1}"
SERVICE="${SERVICE:-pantry-to-plate}"
PANTRY_MODEL="${PANTRY_MODEL:-gemini-3.5-flash}"
PANTRY_FAST_MODEL="${PANTRY_FAST_MODEL:-gemini-3.5-flash-lite}"
PANTRY_SMART_MODEL="${PANTRY_SMART_MODEL:-gemini-3.5-pro}"
MIN_INSTANCES="${MIN_INSTANCES:-0}"
MAX_INSTANCES="${MAX_INSTANCES:-3}"
ALLOW_UNAUTHENTICATED="${ALLOW_UNAUTHENTICATED:-false}"
SERVICE_ACCOUNT="${SERVICE_ACCOUNT:-}"

cd "$(dirname "$0")/.."

echo ">> Enabling required APIs in ${PROJECT_ID}"
gcloud services enable \
  run.googleapis.com \
  artifactregistry.googleapis.com \
  cloudbuild.googleapis.com \
  aiplatform.googleapis.com \
  cloudtrace.googleapis.com \
  logging.googleapis.com \
  monitoring.googleapis.com \
  --project "${PROJECT_ID}"

DEPLOY_FLAGS=()
if [[ "${ALLOW_UNAUTHENTICATED}" == "true" ]]; then
  DEPLOY_FLAGS+=(--allow-unauthenticated)
else
  DEPLOY_FLAGS+=(--no-allow-unauthenticated)
fi
if [[ -n "${SERVICE_ACCOUNT}" ]]; then
  DEPLOY_FLAGS+=(--service-account "${SERVICE_ACCOUNT}")
fi

# Same runtime configuration as deploy/terraform (Vertex AI via IAM, no API key).
ENV_VARS="GOOGLE_GENAI_USE_VERTEXAI=TRUE,GOOGLE_CLOUD_PROJECT=${PROJECT_ID},GOOGLE_CLOUD_LOCATION=${REGION}"
ENV_VARS+=",ENABLE_CLOUD_TRACE=true,PII_REDACTION=true,LOG_LEVEL=INFO"
ENV_VARS+=",PANTRY_MODEL=${PANTRY_MODEL},PANTRY_FAST_MODEL=${PANTRY_FAST_MODEL},PANTRY_SMART_MODEL=${PANTRY_SMART_MODEL}"

echo ">> Deploying ${SERVICE} to Cloud Run (${REGION})"
gcloud run deploy "${SERVICE}" \
  --source . \
  --project "${PROJECT_ID}" \
  --region "${REGION}" \
  --port 8080 \
  --cpu 1 \
  --memory 1Gi \
  --cpu-boost \
  --session-affinity \
  --min-instances "${MIN_INSTANCES}" \
  --max-instances "${MAX_INSTANCES}" \
  "${DEPLOY_FLAGS[@]}" \
  --set-env-vars "${ENV_VARS}"

URL="$(gcloud run services describe "${SERVICE}" --project "${PROJECT_ID}" \
  --region "${REGION}" --format 'value(status.url)')"
echo ">> Deployed: ${URL}"
