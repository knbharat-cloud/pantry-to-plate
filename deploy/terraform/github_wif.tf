# Keyless CI/CD: GitHub Actions trades its OIDC token for short-lived Google credentials
# (Workload Identity Federation) and impersonates a dedicated deployer service account.
# No service account keys are created, downloaded or stored as GitHub secrets.

locals {
  # Enough to build images (Cloud Build -> Artifact Registry), deploy Cloud Run revisions and
  # use the Terraform state bucket, plus read-only Viewer so `terraform plan` can refresh every
  # resource in this configuration. The deployer cannot edit project IAM, enable APIs or change
  # this identity pool: those changes go through an administrator's `terraform apply`.
  # serviceAccountUser is project-wide so Cloud Build can run as the project's default build
  # service account; scope it to the runtime account if your builds use a dedicated one.
  deployer_roles = toset([
    "roles/artifactregistry.writer",
    "roles/cloudbuild.builds.editor",
    "roles/iam.serviceAccountUser",
    "roles/run.admin",
    "roles/serviceusage.serviceUsageConsumer",
    "roles/storage.admin",
    "roles/viewer",
  ])
}

resource "google_iam_workload_identity_pool" "github" {
  count = var.enable_github_wif ? 1 : 0

  project                   = var.project_id
  workload_identity_pool_id = "${var.service_name}-github"
  display_name              = "GitHub Actions"
  description               = "OIDC federation for GitHub Actions workflows in ${var.github_repository}."

  depends_on = [google_project_service.services]
}

resource "google_iam_workload_identity_pool_provider" "github" {
  count = var.enable_github_wif ? 1 : 0

  project                            = var.project_id
  workload_identity_pool_id          = google_iam_workload_identity_pool.github[0].workload_identity_pool_id
  workload_identity_pool_provider_id = "github-oidc"
  display_name                       = "GitHub OIDC"
  description                        = "Trusts the GitHub Actions OIDC issuer for ${var.github_repository} only."

  attribute_mapping = {
    "google.subject"       = "assertion.sub"
    "attribute.actor"      = "assertion.actor"
    "attribute.ref"        = "assertion.ref"
    "attribute.repository" = "assertion.repository"
  }

  # Every GitHub repository shares this issuer, so reject tokens minted for any other repo.
  attribute_condition = "assertion.repository == \"${var.github_repository}\""

  oidc {
    issuer_uri = "https://token.actions.githubusercontent.com"
  }
}

resource "google_service_account" "deployer" {
  count = var.enable_github_wif ? 1 : 0

  project      = var.project_id
  account_id   = "${var.service_name}-deployer"
  display_name = "${var.service_name} GitHub deployer"
  description  = "Impersonated by GitHub Actions in ${var.github_repository} via Workload Identity Federation to build and deploy."

  depends_on = [google_project_service.services]
}

resource "google_project_iam_member" "deployer" {
  for_each = var.enable_github_wif ? local.deployer_roles : toset([])

  project = var.project_id
  role    = each.value
  member  = "serviceAccount:${google_service_account.deployer[0].email}"

  depends_on = [google_project_service.services]
}

# Only workflows running in var.github_repository may impersonate the deployer.
resource "google_service_account_iam_member" "deployer_wif" {
  count = var.enable_github_wif ? 1 : 0

  service_account_id = google_service_account.deployer[0].name
  role               = "roles/iam.workloadIdentityUser"
  member             = "principalSet://iam.googleapis.com/${google_iam_workload_identity_pool.github[0].name}/attribute.repository/${var.github_repository}"
}
