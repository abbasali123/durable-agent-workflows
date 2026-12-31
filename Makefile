.PHONY: install test lint up down logs seed demo crash-demo web-test

install:
	uv venv --python 3.12 && uv pip install -e ".[dev]" && npm --prefix frontend ci

test:
	pytest -q
	npm --prefix frontend test

lint:
	ruff check src tests scripts && ruff format --check src tests scripts
	npm --prefix frontend run typecheck

up:           ## whole stack: http://localhost:3000 (UI), :8233 (Temporal UI), :8000 (API)
	docker compose up -d --build

down:
	docker compose down -v

logs:
	docker compose logs -f api worker

seed:
	durable seed

crash-demo:   ## kill the worker mid-run and watch the workflow resume (needs `make up`)
	python scripts/crash_demo.py
