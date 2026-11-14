PYTHON := .venv/bin/python
PIP := .venv/bin/pip

.PHONY: venv install init seed run-cli test lint docker-build docker-up docker-logs config

venv:
	python3 -m venv .venv

install: venv
	$(PIP) install --upgrade pip
	$(PIP) install -r requirements-dev.txt

init:
	$(PYTHON) -m scripts.init_db

seed:
	$(PYTHON) -m scripts.seed_test_client

config:
	$(PYTHON) -m scripts.configurar_env

run-cli:
	$(PYTHON) -m agents.nexus_core --cli

test:
	$(PYTHON) -m pytest -q

lint:
	.venv/bin/ruff check .

docker-build:
	docker compose build

docker-up:
	docker compose up -d

docker-logs:
	docker compose logs -f nexus
