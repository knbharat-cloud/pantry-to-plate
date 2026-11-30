# Example values for a development project. Replace the placeholder project ID (or override
# it on the command line, where a later -var wins), then:
#   terraform apply -var-file=envs/dev.tfvars
# The image defaults to the public "hello" sample until you pass -var image=... (see README).

project_id   = "your-dev-project"
region       = "us-central1"
service_name = "pantry-to-plate"

# Scale to zero when idle and keep the instance cap low.
min_instances = 0
max_instances = 2
cpu           = "1"
memory        = "1Gi"

fast_model    = "gemini-3.5-flash-lite"
default_model = "gemini-3.5-flash"
smart_model   = "gemini-3.5-pro"

# Private service: grant yourself access, then call it with an identity token.
invoker_members = [
  # "user:you@example.com",
]

# Dev is applied from a workstation; only prod gets the GitHub Actions deployer identity.
enable_github_wif = false

labels = {
  env = "dev"
}
