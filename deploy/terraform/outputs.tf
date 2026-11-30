output "service_url" {
  description = "HTTPS URL of the Cloud Run service. Callers need roles/run.invoker (see invoker_members)."
  value       = google_cloud_run_v2_service.app.uri
}

output "image" {
  description = "Container image currently deployed. Pass it back with -var image=... when applying locally."
  value       = google_cloud_run_v2_service.app.template[0].containers[0].image
}

output "artifact_registry_repo" {
  description = "Docker repository path (REGION-docker.pkg.dev/PROJECT/REPO). Push images to <repo>/<service_name>:<tag>."
  value       = "${google_artifact_registry_repository.images.location}-docker.pkg.dev/${var.project_id}/${google_artifact_registry_repository.images.repository_id}"
}

output "runtime_service_account" {
  description = "Email of the least-privilege service account the Cloud Run service runs as."
  value       = google_service_account.runtime.email
}

output "wif_provider" {
  description = "Full workload identity provider name for the GCP_WIF_PROVIDER GitHub secret (null when enable_github_wif is false)."
  value       = one(google_iam_workload_identity_pool_provider.github[*].name)
}

output "deployer_service_account" {
  description = "Deployer service account email for the GCP_SA_EMAIL GitHub secret (null when enable_github_wif is false)."
  value       = one(google_service_account.deployer[*].email)
}

output "github_actions_secrets" {
  description = "Repository secrets used by .github/workflows/deploy.yml (TF_STATE_BUCKET is the state bucket you created)."
  value = {
    GCP_PROJECT_ID   = var.project_id
    GCP_SA_EMAIL     = one(google_service_account.deployer[*].email)
    GCP_WIF_PROVIDER = one(google_iam_workload_identity_pool_provider.github[*].name)
  }
}
