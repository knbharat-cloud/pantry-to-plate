# Pantry-to-Plate on Cloud Run: project APIs, an Artifact Registry repository, a
# least-privilege runtime identity and the Cloud Run service itself.
# Keyless GitHub Actions deployment (Workload Identity Federation) is in github_wif.tf.

locals {
  # Runtime (Cloud Run, Vertex AI, Trace, Logging, Monitoring), build (Cloud Build, Artifact
  # Registry), keyless CI auth (IAM, IAM Credentials, Security Token Service) and project IAM
  # management (Cloud Resource Manager, needed by the *_iam_member resources on fresh projects).
  services = toset([
    "aiplatform.googleapis.com",
    "artifactregistry.googleapis.com",
    "cloudbuild.googleapis.com",
    "cloudresourcemanager.googleapis.com",
    "cloudtrace.googleapis.com",
    "iam.googleapis.com",
    "iamcredentials.googleapis.com",
    "logging.googleapis.com",
    "monitoring.googleapis.com",
    "run.googleapis.com",
    "sts.googleapis.com",
  ])

  # What the running service needs, and nothing more: call Gemini on Vertex AI, export
  # traces, write logs and write metrics.
  runtime_roles = toset([
    "roles/aiplatform.user",
    "roles/cloudtrace.agent",
    "roles/logging.logWriter",
    "roles/monitoring.metricWriter",
  ])

  labels = merge(
    {
      app        = var.service_name
      managed-by = "terraform"
    },
    var.labels,
  )

  # Non-secret runtime configuration. The app reaches Vertex AI as the runtime service
  # account, so no API key is deployed.
  container_env = {
    ENABLE_CLOUD_TRACE        = "true"
    GOOGLE_CLOUD_LOCATION     = coalesce(var.vertex_ai_location, var.region)
    GOOGLE_CLOUD_PROJECT      = var.project_id
    GOOGLE_GENAI_USE_VERTEXAI = "TRUE"
    LOG_LEVEL                 = "INFO"
    PANTRY_FAST_MODEL         = var.fast_model
    PANTRY_MODEL              = var.default_model
    PANTRY_SMART_MODEL        = var.smart_model
    PII_REDACTION             = "true"
  }
}

# ---------------------------------------------------------------------------------------------
# Project APIs
# ---------------------------------------------------------------------------------------------

resource "google_project_service" "services" {
  for_each = local.services

  project = var.project_id
  service = each.value

  # Leave APIs enabled on destroy: other workloads in the project may rely on them.
  disable_on_destroy = false
}

# ---------------------------------------------------------------------------------------------
# Container registry
# ---------------------------------------------------------------------------------------------

resource "google_artifact_registry_repository" "images" {
  project       = var.project_id
  location      = var.region
  repository_id = var.service_name
  description   = "Container images for ${var.service_name}"
  format        = "DOCKER"
  labels        = local.labels

  cleanup_policy_dry_run = false

  # Keep the 10 newest images as rollback targets; delete anything else after 30 days.
  cleanup_policies {
    id     = "keep-recent"
    action = "KEEP"

    most_recent_versions {
      keep_count = 10
    }
  }

  cleanup_policies {
    id     = "delete-old"
    action = "DELETE"

    condition {
      tag_state  = "ANY"
      older_than = "2592000s"
    }
  }

  depends_on = [google_project_service.services]
}

# ---------------------------------------------------------------------------------------------
# Runtime identity (least privilege)
# ---------------------------------------------------------------------------------------------

resource "google_service_account" "runtime" {
  project      = var.project_id
  account_id   = "${var.service_name}-run"
  display_name = "${var.service_name} runtime"
  description  = "Identity of the ${var.service_name} Cloud Run service: Vertex AI, Cloud Trace, Logging and Monitoring only."

  depends_on = [google_project_service.services]
}

resource "google_project_iam_member" "runtime" {
  for_each = local.runtime_roles

  project = var.project_id
  role    = each.value
  member  = "serviceAccount:${google_service_account.runtime.email}"

  depends_on = [google_project_service.services]
}

# ---------------------------------------------------------------------------------------------
# Cloud Run service
# ---------------------------------------------------------------------------------------------

resource "google_cloud_run_v2_service" "app" {
  project  = var.project_id
  name     = var.service_name
  location = var.region
  ingress  = "INGRESS_TRAFFIC_ALL"
  labels   = local.labels

  # Lets `terraform destroy` remove the demo. Set to true for long-lived environments.
  deletion_protection = false

  template {
    service_account  = google_service_account.runtime.email
    timeout          = "300s"
    session_affinity = true

    scaling {
      min_instance_count = var.min_instances
      max_instance_count = var.max_instances
    }

    containers {
      image = var.image

      ports {
        container_port = 8080
      }

      resources {
        limits = {
          cpu    = var.cpu
          memory = var.memory
        }
        cpu_idle          = true
        startup_cpu_boost = true
      }

      dynamic "env" {
        for_each = local.container_env
        content {
          name  = env.key
          value = env.value
        }
      }

      # Probes reach the container directly, so /healthz works here even though *.run.app
      # reserves URL paths ending in "z" for external requests.
      startup_probe {
        initial_delay_seconds = 5
        period_seconds        = 10
        timeout_seconds       = 5
        failure_threshold     = 12

        http_get {
          path = "/healthz"
          port = 8080
        }
      }

      liveness_probe {
        period_seconds    = 30
        timeout_seconds   = 5
        failure_threshold = 3

        http_get {
          path = "/healthz"
          port = 8080
        }
      }
    }
  }

  traffic {
    type    = "TRAFFIC_TARGET_ALLOCATION_TYPE_LATEST"
    percent = 100
  }

  lifecycle {
    # gcloud stamps these on out-of-band deploys; they carry no configuration.
    ignore_changes = [client, client_version]

    precondition {
      condition     = var.min_instances <= var.max_instances
      error_message = "The min_instances value must not exceed max_instances."
    }
  }

  depends_on = [
    google_project_service.services,
    google_project_iam_member.runtime,
  ]
}

# Private by default: besides var.invoker_members, only principals whose project roles include
# run.routes.invoke (Owner, Editor, Cloud Run Admin, e.g. the CI deployer) can call the service.
resource "google_cloud_run_v2_service_iam_member" "invokers" {
  for_each = toset(var.invoker_members)

  project  = google_cloud_run_v2_service.app.project
  location = google_cloud_run_v2_service.app.location
  name     = google_cloud_run_v2_service.app.name
  role     = "roles/run.invoker"
  member   = each.value
}
