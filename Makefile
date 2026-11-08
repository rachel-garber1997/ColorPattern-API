.PHONY: install test lint format openapi build local local-db local-db-init local-db-down deploy deploy-guided deploy-prod invoke clean

# Scoped to this directory specifically (not `git rev-parse HEAD` /
# `git describe --dirty`, which are repo-global): keeps this version string
# meaningful even if this project ever moves into a larger monorepo.
GIT_SHA := $(shell git log -1 --format=%h -- . 2>/dev/null || echo dev)
GIT_DIRTY := $(shell git diff --quiet -- . 2>/dev/null && git diff --cached --quiet -- . 2>/dev/null || echo -dirty)
GIT_VERSION := $(GIT_SHA)$(GIT_DIRTY)

# Each stage's shared-secret API key is generated once and cached in a
# gitignored file, so it stays stable across redeploys instead of rotating
# (and breaking every caller) every time you deploy.
API_KEY_FILE_DEV := .api-key.dev
API_KEY_FILE_PROD := .api-key.prod

# The two SNS platform application ARNs backing APNs push (sandbox and
# production - see template.yaml's ApnsSandboxPlatformApplicationArn/
# ApnsProductionPlatformApplicationArn). Unlike the API key, these can't be
# generated on demand - they come from `aws sns create-platform-application`
# using the Apple-issued .p8 keys in Certs/, a one-time manual step.
APNS_SANDBOX_ARN_FILE := Certs/sandbox-platform-application-arn.txt
APNS_PRODUCTION_ARN_FILE := Certs/production-platform-application-arn.txt

install:
	python3 -m venv .venv
	.venv/bin/pip install --upgrade pip
	.venv/bin/pip install -r requirements-dev.txt

test:
	.venv/bin/pytest --cov=src/app --cov-report=term-missing

lint:
	.venv/bin/ruff check src tests

format:
	.venv/bin/ruff format src tests

# Regenerates openapi.json from src/app/openapi_spec.py - commit the result.
openapi:
	.venv/bin/python scripts/generate_openapi.py

build:
	sam build --use-container

local-db:
	docker compose up -d dynamodb-local

local-db-init:
	.venv/bin/python scripts/create_local_table.py

local-db-down:
	docker compose down

local: build
	sam local start-api --env-vars env.local.json

invoke: build
	sam local invoke ApiFunction --event events/create_room.json --env-vars env.local.json

deploy-guided: build
	sam deploy --guided

# `confirm_changeset = true` in samconfig.toml means this always stops and
# shows you the changeset before applying it - run this yourself in your own
# terminal so you actually see and approve it.
deploy: build
	@test -f $(API_KEY_FILE_DEV) || openssl rand -hex 32 > $(API_KEY_FILE_DEV)
	@test -f $(APNS_SANDBOX_ARN_FILE) && test -f $(APNS_PRODUCTION_ARN_FILE) || \
		(echo "Missing $(APNS_SANDBOX_ARN_FILE) / $(APNS_PRODUCTION_ARN_FILE) - run 'aws sns create-platform-application' for both APNs environments first (see README's Push notifications section)." && exit 1)
	sam deploy --parameter-overrides "Stage=dev Version=$(GIT_VERSION) ApiKeyValue=$$(cat $(API_KEY_FILE_DEV)) ApnsSandboxPlatformApplicationArn=$$(cat $(APNS_SANDBOX_ARN_FILE)) ApnsProductionPlatformApplicationArn=$$(cat $(APNS_PRODUCTION_ARN_FILE))"
	@echo "Dev API key (send as the x-api-key header): $$(cat $(API_KEY_FILE_DEV))"

# Separate stack (color-pattern-api-prod, see samconfig.toml) - its own
# DynamoDB table and API key, not shared with dev.
deploy-prod: build
	@test -f $(API_KEY_FILE_PROD) || openssl rand -hex 32 > $(API_KEY_FILE_PROD)
	@test -f $(APNS_SANDBOX_ARN_FILE) && test -f $(APNS_PRODUCTION_ARN_FILE) || \
		(echo "Missing $(APNS_SANDBOX_ARN_FILE) / $(APNS_PRODUCTION_ARN_FILE) - run 'aws sns create-platform-application' for both APNs environments first (see README's Push notifications section)." && exit 1)
	sam deploy --config-env prod --parameter-overrides "Stage=prod Version=$(GIT_VERSION) ApiKeyValue=$$(cat $(API_KEY_FILE_PROD)) ApnsSandboxPlatformApplicationArn=$$(cat $(APNS_SANDBOX_ARN_FILE)) ApnsProductionPlatformApplicationArn=$$(cat $(APNS_PRODUCTION_ARN_FILE))"
	@echo "Prod API key (send as the x-api-key header): $$(cat $(API_KEY_FILE_PROD))"

clean:
	rm -rf .aws-sam .venv .pytest_cache
	find . -name "__pycache__" -type d -exec rm -rf {} +
