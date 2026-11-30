# Deploying Pantry-to-Plate

Pantry-to-Plate runs on **Cloud Run**, calls **Gemini on Vertex AI** through the service's own IAM
identity, and exports traces, logs and metrics to Google Cloud's operations suite. There are two
ways to deploy it:

| | **Path A: Terraform** (recommended) | **Path B: `deploy/deploy.sh`** (quick start) |
|---|---|---|
| Style | Declarative IaC in [`deploy/terraform/`](../deploy/terraform/): reviewed in PRs, `plan` before `apply` | Imperative `gcloud` commands |
| Manages | APIs, Artifact Registry (+ cleanup policies), least-privilege runtime SA, Cloud Run service (probes, scaling, env), invoker IAM, GitHub Workload Identity Federation + deployer SA | APIs + a source-built Cloud Run service |
| Runtime identity | Dedicated SA with 4 narrow roles | Compute Engine default SA (unless `SERVICE_ACCOUNT` is set) |
| Drift detection / review | `terraform plan`, remote state in GCS | None |
| CI/CD | [`.github/workflows/deploy.yml`](../.github/workflows/deploy.yml) on every `v*` tag | Manual |
| Use it for | Any environment you keep | A throwaway demo project, in one command |

Pick one path per service. Terraform reverts any changes that `deploy.sh` made to a service it
manages.

## Cloud architecture

```mermaid
flowchart LR
    subgraph GH["GitHub"]
        DEV([Maintainer]) -->|"push tag v*"| WF["deploy.yml<br/>GitHub Actions"]
        PR([Pull request]) --> CI["ci.yml<br/>ruff + pytest, docker build,<br/>terraform fmt + validate"]
    end

    subgraph GCP["Google Cloud project"]
        subgraph KEYLESS["Keyless CI identity"]
            WIP["Workload identity pool<br/>+ GitHub OIDC provider<br/>(repository-pinned)"]
            DSA["Deployer SA"]
        end
        CB["Cloud Build"]
        AR[("Artifact Registry<br/>pantry-to-plate")]
        GCS[("GCS bucket<br/>Terraform state")]
        RUN["Cloud Run: pantry-to-plate<br/>private, /healthz probes,<br/>0..N instances"]
        RSA["Runtime SA<br/>aiplatform.user, cloudtrace.agent,<br/>logging.logWriter, monitoring.metricWriter"]
        VAI["Vertex AI Gemini<br/>flash-lite / flash / pro tiers"]
        OBS["Cloud Trace<br/>Cloud Logging<br/>Cloud Monitoring"]
    end

    WF -->|"GitHub OIDC token"| WIP
    WIP -->|"short-lived token,<br/>impersonation"| DSA
    DSA -->|"gcloud builds submit"| CB
    CB -->|"push image:sha"| AR
    DSA -->|"terraform apply"| GCS
    DSA -->|"terraform apply"| RUN
    AR -->|"pull"| RUN
    RUN -.->|"runs as"| RSA
    RSA -->|"IAM, no API key"| VAI
    RUN -->|"spans, JSON logs, metrics"| OBS
    CALLER(["Caller with<br/>roles/run.invoker"]) -->|"HTTPS + ID token"| RUN
```

| Resource (Terraform address) | Why it exists |
|---|---|
| `google_project_service.services` | Enables Cloud Run, Artifact Registry, Cloud Build, Vertex AI, Cloud Trace, Logging, Monitoring, IAM, IAM Credentials, STS and Cloud Resource Manager. They stay enabled on destroy. |
| `google_artifact_registry_repository.images` | Holds images tagged by commit SHA. Keeps the 10 newest (rollback targets) and deletes the rest after 30 days. |
| `google_service_account.runtime` | The identity of the running service, with exactly four roles (see [Security](#security)). |
| `google_cloud_run_v2_service.app` | Port 8080, `cpu`/`memory` limits, `min_instances`..`max_instances`, startup CPU boost, session affinity (ADK sessions are in memory by default), startup + liveness probes on `/healthz`, and the env vars listed below. |
| `google_cloud_run_v2_service_iam_member.invokers` | `roles/run.invoker` for `invoker_members`, which is empty by default. |
| `google_iam_workload_identity_pool[_provider].github`, `google_service_account.deployer` | Keyless GitHub Actions deploys (see [Security](#security)). |

Runtime environment set by both paths: `GOOGLE_GENAI_USE_VERTEXAI=TRUE`, `GOOGLE_CLOUD_PROJECT`,
`GOOGLE_CLOUD_LOCATION`, `ENABLE_CLOUD_TRACE=true`, `PII_REDACTION=true`, `LOG_LEVEL=INFO`,
`PANTRY_FAST_MODEL`, `PANTRY_MODEL` and `PANTRY_SMART_MODEL` (default `gemini-3.5-flash-lite`,
`gemini-3.5-flash` and `gemini-3.5-pro`).

## Path A: Terraform (recommended)

The full walkthrough is in [`deploy/terraform/README.md`](../deploy/terraform/README.md). In short:

```bash
cd deploy/terraform
export PROJECT_ID=your-prod-project

# One-time: remote state bucket + backend
gcloud storage buckets create "gs://${PROJECT_ID}-tfstate" --project="${PROJECT_ID}" \
  --location=us-central1 --uniform-bucket-level-access
gcloud storage buckets update "gs://${PROJECT_ID}-tfstate" --versioning
cp backend.tf.example backend.tf
terraform init -backend-config="bucket=${PROJECT_ID}-tfstate"

# Bootstrap (run by a project admin). The first apply serves the public "hello" sample image.
terraform apply -var-file=envs/prod.tfvars -var "project_id=${PROJECT_ID}"

# Ship the real image
IMAGE="$(terraform output -raw artifact_registry_repo)/pantry-to-plate:$(git rev-parse --short HEAD)"
gcloud builds submit ../.. --project "${PROJECT_ID}" --tag "${IMAGE}"
terraform apply -var-file=envs/prod.tfvars -var "project_id=${PROJECT_ID}" -var "image=${IMAGE}"

# Wire GitHub Actions (values aren't credentials)
terraform output github_actions_secrets   # GCP_PROJECT_ID, GCP_WIF_PROVIDER, GCP_SA_EMAIL
```

Add those three values, plus `TF_STATE_BUCKET`, as repository secrets. After that, `git tag v0.2.0 &&
git push --tags` deploys the release. The same flow is available as Make targets:
`make tf-init TF_STATE_BUCKET=...`, `make tf-plan PROJECT_ID=... TF_VAR_FILE=envs/prod.tfvars` and
`make tf-apply ... TF_IMAGE=...`.

**Environments.** [`envs/dev.tfvars`](../deploy/terraform/envs/dev.tfvars) scales to zero and has
no CI identity. [`envs/prod.tfvars`](../deploy/terraform/envs/prod.tfvars) keeps one warm instance,
caps at 5 and enables GitHub federation. Use a separate project per environment. Each one gets its
own state bucket, or its own `prefix` in a shared bucket.

**Day-2 operations.**

- *Config change* (scaling, models, invokers): edit the tfvars file, review `make tf-plan`, then
  merge and tag. CI applies it.
- *Rollback*: re-run **Deploy to Cloud Run** from an older tag (`workflow_dispatch`), or apply the
  previous image yourself with `-var image=...:<old-sha>`. Artifact Registry keeps the last 10
  images. For an instant rollback, `gcloud run services update-traffic pantry-to-plate
  --to-revisions=<rev>=100` works too. Follow it with a Terraform apply of the old image, because
  Terraform routes 100% of traffic to the latest revision.
- *Local applies after CI*: pass `-var image="$(terraform output -raw image)"`. Otherwise
  Terraform rolls the service back to the default sample image.
- *Tear down*: `terraform destroy -var-file=envs/dev.tfvars -var project_id=...`. Deletion
  protection is off for this demo, and APIs stay enabled. Workload identity pools are soft-deleted
  for 30 days.

## Path B: `deploy.sh` quick start

```bash
gcloud auth login
PROJECT_ID=your-demo-project ./deploy/deploy.sh          # or: make deploy
```

The script enables the APIs and runs `gcloud run deploy --source .`. Cloud Build builds the
`Dockerfile` into the `cloud-run-source-deploy` repository that gcloud manages. The service gets
the same env vars, port, CPU boost, session affinity and instance limits as the Terraform path.
Optional variables: `REGION`, `SERVICE`, `SERVICE_ACCOUNT`, `ALLOW_UNAUTHENTICATED=true`,
`MIN_INSTANCES`, `MAX_INSTANCES`, `PANTRY_MODEL`, `PANTRY_FAST_MODEL` and `PANTRY_SMART_MODEL`.

Trade-offs: deploy.sh has no state, no plan and no drift detection. It doesn't create a
least-privilege identity: without `SERVICE_ACCOUNT`, the service runs as the Compute Engine default
service account, which is often a broad Editor. There are no probes and no keyless CI setup. Use it
to try the app, then move to Terraform.

## CI/CD

| Workflow | Trigger | What it does |
|---|---|---|
| `ci.yml` | PRs and pushes to `main` | Ruff + offline pytest on Python 3.11/3.12. Docker image build. **`terraform fmt -check`, `init -backend=false` and `validate`** on `deploy/terraform`. Live Gemini eval on `main` when `GOOGLE_API_KEY` is set. |
| `deploy.yml` | `v*` tags, manual dispatch | Tests. Then Workload Identity Federation login, `gcloud builds submit --tag REGION-docker.pkg.dev/PROJECT/pantry-to-plate/pantry-to-plate:$GITHUB_SHA` and `terraform apply -var-file=envs/prod.tfvars -var image=...`. Finally an authenticated smoke test (`/list-apps` with an ID token for the service URL). |

`deploy.yml` runs in the `production` GitHub environment. Add required reviewers there to get a
manual approval gate. It is serialized by a concurrency group, so two applies never race on the
state. The GCS backend also locks the state.

## Security

- **Private by default.** The Terraform config has no `allUsers` binding. Requests need an ID
  token from a principal with `roles/run.invoker` (the `invoker_members` variable) or a project
  role that includes `run.routes.invoke`. To call the service yourself:

  ```bash
  URL="$(terraform -chdir=deploy/terraform output -raw service_url)"
  curl -H "Authorization: Bearer $(gcloud auth print-identity-token)" "${URL}/list-apps"
  # ADK web UI on http://localhost:8080 (older SDKs: gcloud beta run services proxy)
  gcloud run services proxy pantry-to-plate --region us-central1 --project "${PROJECT_ID}"
  ```

  Setting `invoker_members = ["allUsers"]` makes the service public, if org policy allows it.
  Only do that if you accept anonymous traffic that spends your Vertex AI quota.
- **No long-lived keys (WIF).** GitHub Actions exchanges its short-lived OIDC token at Google's
  STS for a federated token, then impersonates the deployer SA for about an hour. No JSON key
  exists anywhere. Two independent checks pin the trust to one repository: the provider's
  `attribute_condition` (`assertion.repository == "<owner>/<repo>"`) and the `principalSet://...
  /attribute.repository/<owner>/<repo>` binding. To harden further, add `assertion.ref` or
  `assertion.repository_owner_id` (immutable) to the condition. `attribute.ref` is already mapped.
- **Least-privilege runtime SA.** The service runs as `pantry-to-plate-run@` with only
  `roles/aiplatform.user` (call Gemini), `roles/cloudtrace.agent`, `roles/logging.logWriter` and
  `roles/monitoring.metricWriter`. It doesn't use the Compute Engine default account, and no API key
  is deployed: Vertex AI is reached through the metadata server credentials.
- **Scoped deployer.** The deployer can push images, run Cloud Build, deploy Cloud Run revisions
  and read/write the state bucket. It gets read-only `roles/viewer`, so `terraform plan` can
  refresh the platform resources. It cannot edit project IAM, enable APIs or change the identity
  pool; an admin applies those changes. `roles/iam.serviceAccountUser` is project-wide so Cloud
  Build can use the project's default build account. Narrow it to the runtime SA if your builds
  use a dedicated account.
- **State and supply chain.** Keep the state bucket private and versioned, with uniform
  bucket-level access. It holds resource metadata but no secrets. Images are immutable, tagged by
  commit SHA. Dependabot updates the pip packages and GitHub Actions; for stricter supply-chain
  control, pin actions to commit SHAs.
- **Secrets.** The production service needs no secrets. If you add one later (for example a
  database URL for `SESSION_DB_URL`), store it in Secret Manager and reference it with
  `env.value_source.secret_key_ref` rather than a plain env var.
- **Data.** `PII_REDACTION=true` is set in production, and all recipe and price data is synthetic.

## Observability in production

- **Cloud Trace.** `ENABLE_CLOUD_TRACE=true` makes `main.py` start ADK with `trace_to_cloud`.
  Every agent run, LLM call and tool call becomes an OpenTelemetry span, exported to Cloud Trace
  under the runtime SA (`roles/cloudtrace.agent`). Open *Trace Explorer* and filter by the
  `pantry-to-plate` service to see the concierge → pipeline → planner/critic loop → grocery
  waterfall, with per-call latency. The service uses request-based billing (`cpu_idle = true`),
  so if spans show up late, set `cpu_idle = false` to give the exporter CPU between requests.
- **Cloud Logging (structured JSON).** The app writes one JSON object per line, with `severity`,
  `message`, `event`, `trace_id` and event-specific fields such as agent, tool, latency and
  tokens. Cloud Run's logging agent turns each line into a `jsonPayload` entry and maps
  `severity`, so you can filter on fields directly:

  ```text
  resource.type="cloud_run_revision"
  resource.labels.service_name="pantry-to-plate"
  jsonPayload.event=("guardrail_block" OR "model_fallback" OR "model_fallback_failed")
  ```

  The same filter works on the CLI:
  `gcloud logging read '<filter>' --project "${PROJECT_ID}" --limit 20`. Use a log line's
  `trace_id` to jump to its trace. `LOG_LEVEL` controls verbosity, and `PII_REDACTION=true`
  keeps personal details out of logs.
- **Cloud Monitoring.** Cloud Run publishes request count by response code class, request
  latencies, instance count and CPU/memory utilization without extra setup. Useful alert policies: 5xx ratio
  above 2%, p95 latency above 30 s, instance count at `max_instances` (saturation), and log-based
  metrics on `guardrail_block` and `model_fallback` events. `/metrics` exposes in-process counters
  (LLM calls, tokens, tool errors, routing tiers); it is IAM-protected like the rest of the
  service.
- **Health.** Cloud Run's startup probe (up to about 2 minutes) and liveness probe (every 30 s)
  call `/healthz` directly on the container. From outside, `*.run.app` reserves paths ending in
  `z`, so external checks such as the CD smoke test call `/list-apps`.
