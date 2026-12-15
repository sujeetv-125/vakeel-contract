.PHONY: help install lint typecheck test cov check run up down integration audit

PYTHON ?= python

help:           ## Show this help
	@grep -E '^[a-z-]+:.*##' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  %-12s %s\n", $$1, $$2}'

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

up:             ## Start MongoDB in Docker
	docker compose up -d mongodb

down:           ## Stop the Docker stack
	docker compose --profile app down

integration:    ## Real-MongoDB tests in a disposable container
	bash tests/run_mongodb_integration.sh

audit:          ## Check pinned dependencies for known vulnerabilities
	pip-audit -r requirements.txt
