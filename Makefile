.PHONY: help install lint fmt test eval web cli docker-build docker-run deploy

IMAGE ?= pantry-to-plate
PORT ?= 8080

help:
	@echo "Targets: install lint fmt test eval web cli docker-build docker-run deploy"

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
