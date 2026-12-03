# FIESTA developer workflows.
#
# Stack selection and ports come from .env (see .env.example); every target
# honors the same variables, e.g.:
#   make up FIESTA_NODE=karar
#   make e2e API_PORT=18000

# `make up` layers the hot-reload overlay (Vite dev server, uvicorn --reload,
# watchfiles worker) so a `git pull` is live without rebuilding images.
# PROD=1 runs the built images exactly as deployed (CI's e2e job does this).
# (The dev overlay mounts a named volume at fiesta/frontend/node_modules; `up` creates
# that directory first so Docker does not leave a root-owned one behind.)
# ENV_FILE=.env.prod adds fiesta/docker-compose.remote.yml: the API uses that file's
# Postgres/OpenSearch/S3 (no `fiesta init`, no worker) instead of the local
# containers, so login and data are the remote deployment's.

# Read the local .env so FIESTA_NODE / port / ENV_FILE overrides are visible to make.
-include .env

# ENV_FILE set in .env makes it the default for the stack targets (up, down,
# ps, logs, build, infra); `make up ENV_FILE=` runs a local stack for once.
# init, user, rebuild and fiesta write to whatever they point at, so they take
# ENV_FILE only from the command line or the shell, never from .env.
OPS_ENV_FILE := $(if $(filter command line environment,$(origin ENV_FILE)),$(ENV_FILE))
compose = docker compose --project-directory . -f fiesta/docker-compose.yml$(if $(PROD),, -f fiesta/docker-compose.dev.yml)$(if $1, -f fiesta/docker-compose.remote.yml$(if $(wildcard .env), --env-file .env) --env-file $1)
COMPOSE := $(call compose,$(ENV_FILE))
COMPOSE_OPS := $(call compose,$(OPS_ENV_FILE))

# FIESTA_NODE is a comma-separated node list (magic,karar,cdr), or `all` (the
# default, also when empty): every node configurations/fiesta.yaml lists, so a new node
# is served as soon as it is added there. The one API, worker and frontend
# serve every listed node (the frontend at http://localhost:$(FRONTEND_PORT)/<Key>/);
# the first is the default node.
ALL_NODES := $(shell sed -n 's/^ *- *\([A-Za-z0-9_-]*\)\.yaml *$$/\1/p' configurations/fiesta.yaml | paste -sd, -)
FIESTA_NODE ?= all
ifneq ($(filter-out all,$(strip $(FIESTA_NODE))),)
else
override FIESTA_NODE := $(ALL_NODES)
endif
export FIESTA_NODE

.DEFAULT_GOAL := help

.PHONY: help
help: ## List available targets
	@awk 'BEGIN {FS = ":.*## "} /^[a-zA-Z0-9_-]+:.*## / {printf "  \033[36m%-18s\033[0m %s\n", $$1, $$2}' $(MAKEFILE_LIST)

## ---- Docker Compose stack -------------------------------------------------

.PHONY: up
up: ## Start infra + the API + worker + the frontend (every node in FIESTA_NODE at /<Key>/), hot reload, then `make seed` (SEED=0 skips it; PROD=1 for the built images, ENV_FILE=.env.prod for remote data)
	@mkdir -p fiesta/frontend/node_modules
	$(COMPOSE) up -d --build --remove-orphans --wait
	@$(if $(SKIP_SEED),,$(MAKE) --no-print-directory seed || \
		echo "make up: the stack is up, but the seed did not finish (above); \`make seed\` retries")

# `make up` seeds a local stack (only what dev published since the last seed), but
# not one on remote data (ENV_FILE), in CI (its e2e stack must not depend on
# dev.earthref.org), or with SEED=0.
SKIP_SEED = $(ENV_FILE)$(CI)$(filter 0,$(SEED))

.PHONY: down
down: ## Stop the stack (keep data volumes)
	$(COMPOSE) down

.PHONY: clean
clean: ## Stop the stack and DELETE all data volumes
	$(COMPOSE) down -v

.PHONY: build
build: ## Build all images
	$(COMPOSE) build

.PHONY: ps
ps: ## Show container status
	$(COMPOSE) ps

.PHONY: logs
logs: ## Tail logs (use SERVICE=api to narrow)
	$(COMPOSE) logs -f $(SERVICE)

## ---- Operations (run inside the backend image, for every node in FIESTA_NODE) --

comma := ,
NODES := $(subst $(comma), ,$(FIESTA_NODE))
NODE1 := $(word 1,$(NODES))

.PHONY: init
init: ## Apply migrations + job schema, ensure bucket + index (all nodes)
	$(COMPOSE_OPS) run --rm api fiesta init

.PHONY: user
user: ## Create an account: make user EMAIL=you@example.org NAME="Your Name"
	$(COMPOSE_OPS) run --rm api fiesta create-user $(EMAIL) "$(NAME)"

.PHONY: rebuild
rebuild: ## Rebuild search from Postgres + immutable revision files (all nodes)
	$(COMPOSE_OPS) run --rm api fiesta rebuild --yes

## ---- Local development (outside docker) ------------------------------------

.PHONY: infra
infra: ## Start only the infrastructure (postgres, opensearch, rustfs, mailpit)
	$(COMPOSE) up -d --wait postgres opensearch rustfs mailpit

# The host-run API and worker (and `make fiesta` without ENV_FILE) get what
# docker-compose.yml gives the containers, pointed at the host ports `make infra`
# publishes (overridable in .env), so they share the compose stack's data and
# local login and seeding work. With ENV_FILE, `make fiesta` reads only that file.
HOST_DEV := backend-dev worker-dev outbox-dev $(if $(OPS_ENV_FILE),,fiesta)
$(HOST_DEV): export FIESTA_ENVIRONMENT := development
$(HOST_DEV): export FIESTA_S3_BUCKET := fiesta-local
$(HOST_DEV): export FIESTA_DATABASE_URL := postgresql+asyncpg://fiesta:$(or $(POSTGRES_PASSWORD),fiesta)@localhost:$(or $(POSTGRES_PORT),5432)/fiesta
$(HOST_DEV): export FIESTA_OPENSEARCH_URL := http://localhost:$(or $(OPENSEARCH_PORT),9200)
$(HOST_DEV): export FIESTA_S3_ENDPOINT := http://localhost:$(or $(RUSTFS_API_PORT),9000)
$(HOST_DEV): export FIESTA_S3_ACCESS_KEY := $(or $(RUSTFS_ACCESS_KEY),fiesta)
$(HOST_DEV): export FIESTA_S3_SECRET_KEY := $(or $(RUSTFS_SECRET_KEY),fiesta-secret)
$(HOST_DEV): export FIESTA_SECRET_KEY := $(or $(FIESTA_SECRET_KEY),dev-only-change-me)
$(HOST_DEV): export FIESTA_SMTP_PORT := $(or $(MAILPIT_SMTP_PORT),1025)
$(HOST_DEV): export FIESTA_SEED_PUBLIC := $(or $(FIESTA_SEED_PUBLIC),50)

.PHONY: backend-dev
backend-dev: infra ## Run the API locally with reload (every node in FIESTA_NODE, :API_PORT, default 8000)
	cd fiesta/backend && uv sync && FIESTA_CONFIG_FILE=../../configurations/fiesta.yaml FIESTA_NODE=$(FIESTA_NODE) FIESTA_CONTRIBUTIONS_MODE=$(or $(FIESTA_CONTRIBUTIONS_MODE),public) \
		uv run sh -c "fiesta init && uvicorn fiesta.apps.api:create_app --factory --reload --port $(or $(API_PORT),8000)"

.PHONY: fiesta
fiesta: ## Run the CLI on the host: make fiesta ARGS="legacy-inventory karar --out ../migration/karar" [ENV_FILE=.env.prod] [NODE=karar] [CMD=python]
	cd fiesta/backend && $(if $(OPS_ENV_FILE),FIESTA_ENV_FILE=$(abspath $(OPS_ENV_FILE))) \
		FIESTA_CONFIG_FILE=../../configurations/fiesta.yaml $(if $(NODE),FIESTA_NODE=$(NODE)) uv run $(or $(CMD),fiesta) $(ARGS)

.PHONY: worker-dev
worker-dev: ## Run the job worker locally (every node in FIESTA_NODE)
	cd fiesta/backend && FIESTA_CONFIG_FILE=../../configurations/fiesta.yaml FIESTA_NODE=$(FIESTA_NODE) FIESTA_CONTRIBUTIONS_MODE=$(or $(FIESTA_CONTRIBUTIONS_MODE),public) uv run fiesta worker

.PHONY: outbox-dev
outbox-dev: ## Run the outbox worker locally (validation and search indexing, every node in FIESTA_NODE)
	cd fiesta/backend && FIESTA_CONFIG_FILE=../../configurations/fiesta.yaml FIESTA_NODE=$(FIESTA_NODE) FIESTA_CONTRIBUTIONS_MODE=$(or $(FIESTA_CONTRIBUTIONS_MODE),public) uv run fiesta outbox-worker

.PHONY: frontend-dev
frontend-dev: ## Run the Vite dev server on :5173 for every node in FIESTA_NODE (/<Key>/; proxies /v2 to localhost:API_PORT)
	cd fiesta/frontend && npm install && FIESTA_NODES=$(FIESTA_NODE) \
		VITE_API_TARGET=$${VITE_API_TARGET:-http://localhost:$(or $(API_PORT),8000)} npm run dev

## ---- Tests & linting --------------------------------------------------------

.PHONY: test
test: test-backend test-frontend ## Run all tests/builds

.PHONY: test-backend
test-backend: ## Backend unit tests (pytest)
	cd fiesta/backend && uv run pytest

.PHONY: test-frontend
test-frontend: ## Frontend type-check + production build + node --test unit tests
	cd fiesta/frontend && npm run build && npm test

.PHONY: e2e
e2e: ## End-to-end workflow test against a running `make up FIESTA_NODE=magic` stack
	API_PORT=$(or $(API_PORT),8000) \
	MAILPIT_PORT=$(or $(MAILPIT_WEB_PORT),8025) bash fiesta/scripts/e2e.sh

.PHONY: lint
lint: ## Lint everything (ruff + biome)
	cd fiesta/backend && uv run ruff check . ../../configurations/sources ../../configurations/plugins
	cd fiesta/frontend && npx biome check . ../../configurations/plugins

.PHONY: fix
fix: ## Auto-fix lint issues (ruff --fix + biome --write)
	cd fiesta/backend && uv run ruff check --fix . ../../configurations/sources ../../configurations/plugins
	cd fiesta/frontend && npx biome check --write . ../../configurations/plugins

.PHONY: seed
seed: ## Seed the enabled nodes: demo accounts, private fixtures, dev.earthref.org's 50 (FIESTA_SEED_PUBLIC) newest public contributions not yet local [ARGS="--public 10" | --source URL | --fixtures]
	$(COMPOSE_OPS) run --rm api fiesta seed $(ARGS)

.PHONY: import-public
import-public: ## Copy public contributions into local dev: make import-public NODE=magic IDS="20818 20848" [ARGS=--versions]
	@test -n "$(NODE)" -a -n "$(IDS)" || { echo 'usage: make import-public NODE=magic IDS="20818 20848" [ARGS=--versions]'; exit 2; }
	$(COMPOSE_OPS) run --rm api fiesta import-public $(NODE) $(IDS) $(ARGS)

.PHONY: test-integration
test-integration: ## Run all-node seeds and migration/revision integration tests without external services
	docker compose -p fiesta-integration-test --project-directory . -f fiesta/compose.integration-test.yml run --build --rm tests

.PHONY: test-integration-restore
test-integration-restore: ## Rehearse a logical database restore against the isolated integration test bucket
	bash fiesta/scripts/rehearse-restore.sh
