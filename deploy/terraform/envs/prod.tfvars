# Example values for production. .github/workflows/deploy.yml applies this file and overrides
# project_id, region, service_name and image from the workflow, so CI never uses the
# placeholder below. To apply locally:
#   terraform apply -var-file=envs/prod.tfvars -var project_id=YOUR_PROJECT \
#     -var image="$(terraform output -raw image)"

project_id   = "your-prod-project"
region       = "us-central1"
service_name = "pantry-to-plate"

# One warm instance avoids cold starts (billed at the idle rate); cap spend at 5 instances.
min_instances = 1
max_instances = 5
cpu           = "1"
memory        = "1Gi"

fast_model    = "gemini-3.5-flash-lite"
default_model = "gemini-3.5-flash"
smart_model   = "gemini-3.5-pro"

# Private by default. List the users, groups or service accounts allowed to call the API.
invoker_members = [
  # "group:pantry-to-plate-users@example.com",
]

github_repository = "knbharat-cloud/pantry-to-plate"
enable_github_wif = true

labels = {
  env = "prod"
}
