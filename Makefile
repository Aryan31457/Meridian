.PHONY: up down test lint typecheck seed bench chaos format

PYTHON ?= python

up:
	docker compose -f deploy/compose/docker-compose.yml up -d --build

down:
	docker compose -f deploy/compose/docker-compose.yml down -v

test:
	$(PYTHON) -m pytest -q

lint:
	$(PYTHON) -m ruff check .

format:
	$(PYTHON) -m ruff format .

typecheck:
	$(PYTHON) -m mypy packages sdk

seed:
	$(PYTHON) scripts/seed.py

bench:
	$(PYTHON) -m locust -f loadtest/locustfile.py --headless -u 50 -r 10 -t 30s --host http://localhost:8000

chaos:
	$(PYTHON) -m pytest -m chaos -v
