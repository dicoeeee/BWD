UV ?= uv
PNPM ?= pnpm
COMPOSE ?= docker compose
# Optional per-checkout daemon, without changing the user's global Docker context.
ifeq ($(strip $(DOCKER_HOST)$(DOCKER_CONTEXT)),)
ifneq ($(wildcard .local_runtime/docker-context),)
export DOCKER_CONTEXT := $(strip $(shell cat .local_runtime/docker-context))
endif
endif
PY = cd backend && $(UV) run --locked
WEB = $(PNPM) --dir web
NODE_VERSION := v$(strip $(shell cat web/.node-version))
LOCAL_NODE_BIN := $(CURDIR)/.local_runtime/node/bin
ifeq ($(shell "$(LOCAL_NODE_BIN)/node" --version 2>/dev/null),$(NODE_VERSION))
export PATH := $(LOCAL_NODE_BIN):$(PATH)
endif
export UV_CACHE_DIR ?= $(CURDIR)/.local_runtime/uv-cache

.PHONY: up down docker-ready api-dev worker-dev web-dev db-upgrade db-migrate seed demo demo-prepare demo-reset arch-check test openapi web-deps web-verify

docker-ready:
	@docker info >/dev/null 2>&1 || { echo "Docker daemon unavailable. On macOS, run: colima start --cpu 4 --memory 6" >&2; exit 1; }

up: docker-ready
	sh scripts/prepare_minio.sh $(COMPOSE)
	$(COMPOSE) up -d --wait pg redis minio
	$(COMPOSE) run --rm --no-deps minio-init

down:
	$(COMPOSE) down

api-dev:
	$(PY) python -m bwd.apps.api.main

worker-dev:
	$(PY) celery -A bwd.apps.worker.main:app worker --beat --scheduler=celery.beat:Scheduler --loglevel=INFO

web-dev: web-deps
	$(WEB) dev

db-upgrade:
	$(PY) alembic upgrade head
	$(PY) alembic current

db-migrate:
	$(PY) python ../scripts/migrate_scratch.py

seed:
	$(PY) python ../scripts/seed_demo.py

demo-prepare: docker-ready
	$(PY) python ../scripts/seed_demo.py --check-config
	$(MAKE) up
	$(MAKE) db-upgrade

demo: demo-prepare
	$(MAKE) seed
	$(MAKE) web-deps
	$(PY) python ../scripts/demo.py

demo-reset: demo-prepare
	$(PY) python ../scripts/seed_demo.py --reset

.PHONY: kb-ci
kb-ci:
	$(PY) python ../scripts/validate_kb.py $(KB_COMMITS)

.PHONY: node-ready
node-ready:
	@actual=$$(node --version 2>/dev/null || echo missing); \
	if [ "$$actual" != "$(NODE_VERSION)" ]; then \
		echo "BWD requires Node $(NODE_VERSION) (current: $$actual). Select it in your shell or install the matching distribution at .local_runtime/node/bin/node." >&2; \
		exit 1; \
	fi

web-deps: node-ready
	$(WEB) install --frozen-lockfile

arch-check: web-deps
	$(PY) lint-imports
	$(PY) pytest -q tests/arch
	$(PY) ruff check src tests alembic ../scripts
	$(PY) mypy --strict src alembic/env.py alembic/versions/*.py ../scripts/*.py \
		tests/parallel_runner tests/parallel_worker.py tests/run_parallel.py \
		tests/affected tests/run_affected.py
	$(WEB) lint

test:
	$(PY) pytest -q $(PYTEST_ARGS)

.PHONY: test-parallel test-affected
TEST_WORKERS ?= 6
PARALLEL_RUNNER := $(abspath $(dir $(lastword $(MAKEFILE_LIST)))backend/tests/run_parallel.py)
test-parallel test-affected: export TEST_WORKERS := $(value TEST_WORKERS)
test-parallel test-affected: export PYTEST_ARGS := $(value PYTEST_ARGS)
test-parallel:
	cd backend && exec $(UV) run --locked python -B "$(PARALLEL_RUNNER)"

test-affected: export BASE_REF := $(value BASE_REF)
test-affected:
	cd backend && exec $(UV) run --locked python -B tests/run_affected.py

openapi: web-deps
	$(PY) python ../scripts/export_openapi.py
	$(WEB) openapi

web-verify: web-deps
	$(WEB) typecheck
	$(WEB) build
	$(MAKE) web-e2e

.PHONY: web-e2e
web-e2e: node-ready
	cd backend && PYTHONPATH=tests:../scripts $(UV) run --locked python -u ../web/e2e/verify.py

.PHONY: kb-benchmark
kb-benchmark:
	$(PY) python ../scripts/benchmark_kb.py

.PHONY: guide
guide: web-deps
	node web/build-guide.mjs

.PHONY: discussion-live-verify
discussion-live-verify: web-deps
	cd backend && PYTHONPATH=tests:../scripts $(UV) run --locked python -u ../web/e2e/discussion_live.py

.PHONY: draft-live-verify
draft-live-verify:
	$(PY) pytest -q -s tests/workbench/live_draft_review.py

.PHONY: rework-live-verify
rework-live-verify:
	$(PY) pytest -q -s tests/workbench/live_candidate_rework.py
