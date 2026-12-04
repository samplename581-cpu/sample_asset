.PHONY: setup validate-seed seed index dev test lint typecheck evaluate open container-config container-up container-down

COMPOSE ?= docker compose

setup:
	cp -n .env.example .env || true
	uv sync --extra dev

validate-seed:
	uv run python backend/scripts/import_business_tools.py validate

seed:
	uv run python backend/scripts/import_business_tools.py export

index:
	uv run python backend/scripts/build_index.py

dev:
	uv run uvicorn helpdesk.main:app --app-dir backend/src --reload --host 127.0.0.1 --port 8000

test:
	uv run pytest backend/tests -v

lint:
	uv run ruff check backend/src backend/scripts backend/tests --fix

typecheck:
	uv run mypy backend/src --ignore-missing-imports

# 判定の案の精度を測り docs/fde/ai_quality.md を作り直す
# 例: make evaluate EVAL_ARGS='"<11/19分の管理シート.xlsx>" --history-dir "<過去分のフォルダ>"'
evaluate:
	uv run python backend/scripts/evaluate_assist.py assets/source/business_tools/inquiry_management.xlsx $(EVAL_ARGS)

container-config:
	APP_ENV_FILE=$${APP_ENV_FILE:-.env} $(COMPOSE) config

container-up:
	APP_ENV_FILE=$${APP_ENV_FILE:-.env} $(COMPOSE) up --build -d

container-down:
	APP_ENV_FILE=$${APP_ENV_FILE:-.env} $(COMPOSE) down
