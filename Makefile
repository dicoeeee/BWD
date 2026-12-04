UV ?= uv
PNPM ?= pnpm
COMPOSE ?= docker compose
PY = cd backend && $(UV) run --locked
WEB = $(PNPM) --dir web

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
	$(PY) celery -A bwd.apps.worker.main:app worker --loglevel=INFO

web-dev: web-deps
	$(WEB) dev

db-upgrade:
	$(PY) alembic upgrade head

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

web-deps:
	$(WEB) install --frozen-lockfile

arch-check: web-deps
	$(PY) lint-imports
	$(PY) pytest -q tests/arch
	$(PY) ruff check src tests alembic ../scripts
	$(PY) mypy src alembic/env.py ../scripts/*.py
	$(WEB) lint

test:
	$(PY) pytest -q

openapi: web-deps
	$(PY) python ../scripts/export_openapi.py
	$(WEB) openapi

web-verify: web-deps
	$(WEB) typecheck
	$(WEB) build
