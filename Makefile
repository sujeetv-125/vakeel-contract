.PHONY: help install lint typecheck test cov check run demo eval up down integration audit

PYTHON ?= python

help:           ## Show this help
	@grep -E '^[a-z-]+:.*##' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  %-12s %s\n", $$1,$$2}'

install:        ## Install runtime + dev dependencies
	$(PYTHON) -m pip install -r requirements-dev.txt

lint:           ## Ruff
	ruff check app tests scripts

typecheck:      ## Mypy
	mypy

test:           ## Unit and API tests (real-MongoDB tests are skipped)
	pytest

cov:            ## Tests with a coverage report and the CI gate
	pytest --cov=app --cov-report=term-missing --cov-fail-under=85

check: lint typecheck cov   ## Everything CI runs, locally

run:            ## Start the API with auto-reload
	uvicorn app.main:app --reload

demo:           ## Run an offline rules-engine demo on samples/indian_msa.txt (no API keys needed)
	MONGODB_URI=mongodb://localhost:27017 ANALYZER=rules \
		$(PYTHON) -m scripts.analyze_contract samples/indian_msa.txt --perspective "the Vendor"

eval:           ## Run precision/recall evaluation on eval/cuad_sample.json (rules baseline)
	MONGODB_URI=mongodb://localhost:27017 \
		$(PYTHON) -m scripts.evaluate --engines rules

up:             ## Start MongoDB in Docker
	docker compose up -d mongodb

down:           ## Stop the Docker stack
	docker compose --profile app down

integration:    ## Real-MongoDB tests in a disposable container
	bash tests/run_mongodb_integration.sh

audit:          ## Check pinned dependencies for known vulnerabilities
	pip-audit -r requirements.txt