variable "project_id" {
  description = "Google Cloud project ID to deploy into."
  type        = string

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{4,28}[a-z0-9]$", var.project_id))
    error_message = "The project_id must be a 6-30 character project ID: lowercase letters, digits and hyphens, starting with a letter."
  }
}

variable "region" {
  description = "Region for Cloud Run and Artifact Registry. Also used for Vertex AI unless vertex_ai_location is set."
  type        = string
  default     = "us-central1"
}

variable "vertex_ai_location" {
  description = "Optional Vertex AI location for Gemini calls (GOOGLE_CLOUD_LOCATION). Null means \"same as region\"; set \"global\" if your models are only served from the global endpoint."
  type        = string
  default     = null
}

variable "service_name" {
  description = "Cloud Run service name. Also names the Artifact Registry repository, the service accounts and the workload identity pool."
  type        = string
  default     = "pantry-to-plate"

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{2,19}[a-z0-9]$", var.service_name))
    error_message = "The service_name must be 4-21 lowercase letters, digits or hyphens, because it prefixes service account IDs (30 characters max)."
  }
}

variable "image" {
  description = "Full container image URI, e.g. us-central1-docker.pkg.dev/PROJECT/pantry-to-plate/pantry-to-plate:TAG. The public sample default lets the first apply succeed before any image has been pushed."
  type        = string
  default     = "us-docker.pkg.dev/cloudrun/container/hello"
}

variable "min_instances" {
  description = "Minimum number of Cloud Run instances. 0 scales to zero when idle."
  type        = number
  default     = 0

  validation {
    condition     = var.min_instances >= 0
    error_message = "The min_instances value must be zero or greater."
  }
}

variable "max_instances" {
  description = "Maximum number of Cloud Run instances. Caps both spend and Vertex AI traffic."
  type        = number
  default     = 3

  validation {
    condition     = var.max_instances >= 1
    error_message = "The max_instances value must be at least 1."
  }
}

variable "cpu" {
  description = "CPU limit per instance."
  type        = string
  default     = "1"

  validation {
    condition     = contains(["1", "2", "4", "6", "8"], var.cpu)
    error_message = "The cpu value must be one of 1, 2, 4, 6 or 8."
  }
}

variable "memory" {
  description = "Memory limit per instance, e.g. 512Mi or 1Gi."
  type        = string
  default     = "1Gi"

  validation {
    condition     = can(regex("^[0-9]+(Mi|Gi)$", var.memory))
    error_message = "The memory value must be a quantity such as 512Mi or 2Gi."
  }
}

variable "fast_model" {
  description = "Fast-tier model (PANTRY_FAST_MODEL): extraction, verification, formatting and summaries."
  type        = string
  default     = "gemini-3.5-flash-lite"
}

variable "default_model" {
  description = "Balanced-tier model (PANTRY_MODEL): conversation, tool orchestration and first planning attempts."
  type        = string
  default     = "gemini-3.5-flash"
}

variable "smart_model" {
  description = "Smart-tier model (PANTRY_SMART_MODEL): planner retries and heavily constrained profiles."
  type        = string
  default     = "gemini-3.5-pro"
}

variable "invoker_members" {
  description = "IAM members granted roles/run.invoker, e.g. [\"user:you@example.com\", \"group:team@example.com\"]. The default (empty) keeps the service private."
  type        = list(string)
  default     = []

  validation {
    condition     = alltrue([for m in var.invoker_members : can(regex("^(allUsers|allAuthenticatedUsers|[a-zA-Z]+:.+)$", m))])
    error_message = "Each invoker member must be an IAM member string such as user:alice@example.com or group:team@example.com."
  }
}

variable "github_repository" {
  description = "GitHub repository (owner/name, exact case) whose Actions workflows may deploy through Workload Identity Federation."
  type        = string
  default     = "knbharat-cloud/pantry-to-plate"

  validation {
    condition     = can(regex("^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$", var.github_repository))
    error_message = "The github_repository must look like owner/name."
  }
}

variable "enable_github_wif" {
  description = "Create the GitHub OIDC workload identity pool and provider, plus the deployer service account used by .github/workflows/deploy.yml."
  type        = bool
  default     = true
}

variable "labels" {
  description = "Extra labels for the Cloud Run service and Artifact Registry repository, merged over the defaults (app, managed-by)."
  type        = map(string)
  default     = {}
}
