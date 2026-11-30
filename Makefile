.PHONY: help install lint fmt test eval web cli docker-build docker-run deploy \
	tf-init tf-fmt tf-validate tf-plan tf-apply tf-output tf-require-project

IMAGE ?= pantry-to-plate
PORT ?= 8080

# Terraform (deploy/terraform), the recommended deployment path. Examples:
#   make tf-init     TF_STATE_BUCKET=my-tf-state
#   make tf-plan     PROJECT_ID=my-project TF_VAR_FILE=envs/dev.tfvars
#   make tf-apply    PROJECT_ID=my-project TF_VAR_FILE=envs/dev.tfvars TF_IMAGE=<full image URI>
# TF_VAR_FILE is relative to TF_DIR. PROJECT_ID is passed after it, so it overrides the file.
TF_DIR ?= deploy/terraform
TF_VAR_FILE ?=
TF_IMAGE ?=
TF_STATE_BUCKET ?=
TF_VARS = $(if $(TF_VAR_FILE),-var-file="$(TF_VAR_FILE)") \
	-var="project_id=$(PROJECT_ID)" \
	$(if $(TF_IMAGE),-var="image=$(TF_IMAGE)")

help:
	@echo "App:        install lint fmt test eval web cli"
	@echo "Container:  docker-build docker-run"
	@echo "Terraform:  tf-init tf-fmt tf-validate tf-plan tf-apply tf-output   (recommended deploy path)"
	@echo "Quick:      deploy   (deploy/deploy.sh: gcloud run deploy --source .)"
	@echo ""
	@echo "Terraform variables: PROJECT_ID=<id> (plan/apply), TF_VAR_FILE=envs/<env>.tfvars,"
	@echo "  TF_IMAGE=<region>-docker.pkg.dev/<project>/pantry-to-plate/pantry-to-plate:<tag>,"
	@echo "  TF_STATE_BUCKET=<bucket> (tf-init), TF_DIR=$(TF_DIR)"

install:
	pip install -r requirements-dev.txt

lint:
	ruff check .

fmt:
	ruff format .
	ruff check --fix .

test:
	pytest -m "not live"

eval:
	python -m tests.eval.run_eval

web:
	adk web .

cli:
	python cli.py

docker-build:
	docker build -t $(IMAGE) .

docker-run:
	docker run --rm -p $(PORT):8080 --env-file .env $(IMAGE)

deploy:
	./deploy/deploy.sh

# --- Terraform ---------------------------------------------------------------------------------

tf-init:
ifneq ($(strip $(TF_STATE_BUCKET)),)
	@test -f $(TF_DIR)/backend.tf || cp $(TF_DIR)/backend.tf.example $(TF_DIR)/backend.tf
	terraform -chdir=$(TF_DIR) init -backend-config="bucket=$(TF_STATE_BUCKET)"
else
	terraform -chdir=$(TF_DIR) init
endif

tf-fmt:
	terraform -chdir=$(TF_DIR) fmt -recursive

tf-validate:
	terraform -chdir=$(TF_DIR) fmt -check -recursive
	terraform -chdir=$(TF_DIR) init -backend=false -input=false
	terraform -chdir=$(TF_DIR) validate

tf-plan: tf-require-project
	terraform -chdir=$(TF_DIR) plan $(TF_VARS)

tf-apply: tf-require-project
	terraform -chdir=$(TF_DIR) apply $(TF_VARS)

tf-output:
	terraform -chdir=$(TF_DIR) output

tf-require-project:
	@test -n "$(PROJECT_ID)" || { echo "PROJECT_ID is required, e.g. make tf-plan PROJECT_ID=my-project"; exit 1; }
