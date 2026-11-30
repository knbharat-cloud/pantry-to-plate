# Terraform: Pantry-to-Plate on Cloud Run

This folder declares everything Pantry-to-Plate needs on Google Cloud. It is the
**recommended** way to deploy, and it is what `.github/workflows/deploy.yml` applies on every
`v*` tag. `deploy/deploy.sh` is still there as a one-command quick start for throwaway demo
projects. See [docs/deployment.md](../../docs/deployment.md) for how the two compare, the
architecture, and the security and observability notes.

| File | Contents |
|---|---|
| `versions.tf`, `providers.tf` | Terraform >= 1.5, `hashicorp/google ~> 6.0`, project and region from variables |
| `main.tf` | Project APIs, Artifact Registry repository (with cleanup policies), runtime service account and its 4 roles, the Cloud Run v2 service, invoker IAM |
| `github_wif.tf` | GitHub OIDC workload identity pool and provider, deployer service account, `roles/iam.workloadIdentityUser` binding scoped to one repository |
| `variables.tf`, `outputs.tf` | Inputs (with validation) and outputs |
| `backend.tf.example` | GCS remote-state backend (partial configuration) |
| `envs/dev.tfvars`, `envs/prod.tfvars` | Example per-environment values (placeholder project IDs) |

## What gets created

| Resource | Purpose |
|---|---|
| `google_project_service.services` | Enables Cloud Run, Artifact Registry, Cloud Build, Vertex AI, Cloud Trace, Logging, Monitoring, IAM, IAM Credentials, STS and Cloud Resource Manager. APIs stay enabled on destroy. |
| `google_artifact_registry_repository.images` | Docker repository `REGION-docker.pkg.dev/PROJECT/pantry-to-plate`. Keeps the 10 newest images and deletes anything else after 30 days. |
| `google_service_account.runtime` + `google_project_iam_member.runtime` | The identity the service runs as. It holds only `roles/aiplatform.user`, `roles/cloudtrace.agent`, `roles/logging.logWriter` and `roles/monitoring.metricWriter`. |
| `google_cloud_run_v2_service.app` | The service: port 8080, CPU/memory limits, min/max instances, startup CPU boost, session affinity, startup and liveness probes on `/healthz`, Vertex AI and model env vars. |
| `google_cloud_run_v2_service_iam_member.invokers` | `roles/run.invoker` for each entry in `invoker_members`. The default is an empty list, so the service is private. |
| `google_iam_workload_identity_pool[_provider].github` | Trust for GitHub's OIDC issuer, limited by `attribute_condition` to `github_repository`. |
| `google_service_account.deployer` (+ roles, + WIF binding) | What GitHub Actions impersonates to build and deploy. No keys are ever created. |

## Prerequisites

- Terraform >= 1.5 and the gcloud CLI (`gcloud auth login && gcloud auth application-default login`).
- A Google Cloud project with billing enabled.
- For the **first** apply (bootstrap), an identity that can enable APIs and manage IAM in the
  project, such as Owner, or Service Usage Admin + Project IAM Admin + Service Account Admin +
  Workload Identity Pool Admin + Artifact Registry Admin + Cloud Run Admin.

## Quick start

All commands run from `deploy/terraform/`. Equivalent `make tf-*` targets are listed below.

```bash
export PROJECT_ID=your-prod-project

# 1. One-time: a versioned bucket for remote state (CI shares it).
gcloud storage buckets create "gs://${PROJECT_ID}-tfstate" --project="${PROJECT_ID}" \
  --location=us-central1 --uniform-bucket-level-access
gcloud storage buckets update "gs://${PROJECT_ID}-tfstate" --versioning

# 2. Initialise with the GCS backend.
cp backend.tf.example backend.tf
terraform init -backend-config="bucket=${PROJECT_ID}-tfstate"

# 3. Bootstrap. The first apply deploys the public "hello" sample image, because no
#    application image exists yet.
terraform plan  -var-file=envs/prod.tfvars -var "project_id=${PROJECT_ID}"
terraform apply -var-file=envs/prod.tfvars -var "project_id=${PROJECT_ID}"

# 4. Build and push the real image to the new repository, then roll it out.
TAG="$(git rev-parse --short HEAD)"
IMAGE="$(terraform output -raw artifact_registry_repo)/pantry-to-plate:${TAG}"
gcloud builds submit ../.. --project "${PROJECT_ID}" --tag "${IMAGE}"
terraform apply -var-file=envs/prod.tfvars -var "project_id=${PROJECT_ID}" -var "image=${IMAGE}"
```

You can also build locally instead of with Cloud Build:
`gcloud auth configure-docker us-central1-docker.pkg.dev && docker build -t "$IMAGE" ../.. && docker push "$IMAGE"`.

> **Terraform owns the image tag.** Every apply sets the service to `var.image`. When you apply
> from a workstation after CI has deployed, pass the running image back so you don't roll back
> to the sample: `-var image="$(terraform output -raw image)"`.

## Wire up GitHub Actions (keyless)

The bootstrap apply creates the workload identity provider and the deployer service account.
Copy the outputs into repository secrets, either in the GitHub UI (*Settings → Secrets and
variables → Actions*) or with the GitHub CLI:

```bash
terraform output github_actions_secrets          # shows all three values

gh secret set GCP_PROJECT_ID   --body "${PROJECT_ID}"
gh secret set GCP_WIF_PROVIDER --body "$(terraform output -raw wif_provider)"
gh secret set GCP_SA_EMAIL     --body "$(terraform output -raw deployer_service_account)"
gh secret set TF_STATE_BUCKET  --body "${PROJECT_ID}-tfstate"
```

`GCP_WIF_PROVIDER` looks like
`projects/123456789/locations/global/workloadIdentityPools/pantry-to-plate-github/providers/github-oidc`.
None of these values is a credential. Workflows outside `github_repository` can't use them,
because the provider's `attribute_condition` and the `principalSet` binding both pin the
repository.

From then on, pushing a tag such as `v0.2.0` (or running the workflow by hand) does the
following: runs the tests, builds `REGION-docker.pkg.dev/PROJECT/pantry-to-plate/pantry-to-plate:<sha>`
with Cloud Build, runs `terraform apply -var-file=envs/prod.tfvars -var image=...`, and then
smoke-tests the new revision with a Google-signed ID token.

## Who applies what

| Change | Applied by | Why |
|---|---|---|
| New image, scaling, env vars, model choices, invokers | CI (deployer SA) or a developer | `roles/run.admin` + `roles/iam.serviceAccountUser` cover the Cloud Run service and its IAM |
| APIs, service accounts, project IAM, workload identity | A project admin, from a workstation | The deployer holds read-only `roles/viewer` for these, so a compromised workflow can't grant itself more access |

If CI's plan includes a platform change it can't make, the apply fails with a 403. To fix
it, apply the change as an admin first, then re-run the workflow.

## Make targets

```bash
make tf-init     TF_STATE_BUCKET=your-tf-state-bucket          # copies backend.tf.example if needed
make tf-fmt                                                    # terraform fmt -recursive
make tf-validate                                               # fmt -check + init -backend=false + validate (what CI runs)
make tf-plan     PROJECT_ID=your-project TF_VAR_FILE=envs/dev.tfvars
make tf-apply    PROJECT_ID=your-project TF_VAR_FILE=envs/dev.tfvars TF_IMAGE=REGION-docker.pkg.dev/...:tag
make tf-output
```

## Inputs

| Variable | Default | Notes |
|---|---|---|
| `project_id` | (required) | Target project. |
| `region` | `us-central1` | Cloud Run and Artifact Registry region. |
| `vertex_ai_location` | `null` (= region) | Set `global` if your Gemini models are only served there. |
| `service_name` | `pantry-to-plate` | Also names the repository, the service accounts and the pool (4-21 chars). |
| `image` | `us-docker.pkg.dev/cloudrun/container/hello` | Full image URI. CI passes the freshly built one. |
| `min_instances` / `max_instances` | `0` / `3` | Scale-to-zero by default; the max caps spend and Vertex AI QPS. |
| `cpu` / `memory` | `"1"` / `"1Gi"` | Per-instance limits. |
| `fast_model` / `default_model` / `smart_model` | `gemini-3.5-flash-lite` / `gemini-3.5-flash` / `gemini-3.5-pro` | Become `PANTRY_FAST_MODEL` / `PANTRY_MODEL` / `PANTRY_SMART_MODEL`. |
| `invoker_members` | `[]` | e.g. `["user:you@example.com"]`. `["allUsers"]` makes the service public (org policy permitting). |
| `github_repository` | `knbharat-cloud/pantry-to-plate` | Exact `owner/name` allowed to deploy. |
| `enable_github_wif` | `true` | Set `false` where CI doesn't deploy (e.g. dev). |
| `labels` | `{}` | Merged over `app` and `managed-by`. |

## Outputs

`service_url`, `image`, `artifact_registry_repo`, `runtime_service_account`, `wif_provider`,
`deployer_service_account` (the last two are `null` when `enable_github_wif = false`) and
`github_actions_secrets`.

## Troubleshooting

- **"already exists" for the Cloud Run service.** It was created earlier by `deploy.sh`.
  Either delete it, or import it:
  `terraform import google_cloud_run_v2_service.app projects/PROJECT/locations/REGION/services/pantry-to-plate`.
  Don't keep deploying the same service with both tools. The next apply reverts whatever
  `deploy.sh` changed.
- **`terraform destroy` then re-apply fails on the workload identity pool.** Deleted pools are
  soft-deleted for 30 days and their IDs can't be reused in that time. Undelete the pool with
  `gcloud iam workload-identity-pools undelete`, or use a different `service_name`.
- **Cloud Build can't push the image (new projects).** Recent projects may run builds as the
  Compute Engine default service account without any roles. Grant that account
  `roles/artifactregistry.writer` and `roles/logging.logWriter`, or configure a dedicated build
  service account.
- **`curl https://...run.app/healthz` returns a Google 404.** `*.run.app` reserves paths ending
  in `z`. The Cloud Run probes still use `/healthz`, because they reach the container
  directly. Use `/list-apps` for external checks.
- **Permission denied from `google-github-actions/auth`.** Check that `github_repository`
  matches the repository's exact case. Also check that the workflow has `id-token: write`.
