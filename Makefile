.DEFAULT_GOAL := help
PYTHON ?= python3
VENV ?= .venv
BIN := $(VENV)/bin
IMAGE ?= healthcare-analytics-pipeline

.PHONY: help
help: ## Show available targets
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-14s\033[0m %s\n", $$1, $$2}'

$(BIN)/activate:
	$(PYTHON) -m venv $(VENV)
	$(BIN)/pip install --upgrade pip

.PHONY: install
install: $(BIN)/activate ## Create a virtualenv and install the package with dev tools
	$(BIN)/pip install -e ".[dev]"
	$(BIN)/pre-commit install

.PHONY: lint
lint: ## Lint and check formatting
	$(BIN)/ruff check .
	$(BIN)/ruff format --check .

.PHONY: format
format: ## Auto-format and fix lint issues
	$(BIN)/ruff format .
	$(BIN)/ruff check --fix .

.PHONY: typecheck
typecheck: ## Static type checking
	$(BIN)/mypy

.PHONY: test
test: ## Run the test suite with coverage
	$(BIN)/pytest --cov --cov-report=term-missing

.PHONY: check
check: lint typecheck test ## Everything CI runs

.PHONY: run
run: ## Run the full pipeline (generate -> ingest -> transform -> quality -> train)
	$(BIN)/hcpipeline run

.PHONY: report
report: ## Show readmission rates by facility from the warehouse
	$(BIN)/hcpipeline query "select facility_name, sum(index_discharges) as discharges, \
	round(sum(readmissions_30d) / sum(index_discharges), 3) as readmit_rate \
	from marts.mart_readmission_summary group by 1 order by 3 desc"

.PHONY: docker-build
docker-build: ## Build the container image
	docker build -t $(IMAGE):latest .

.PHONY: docker-run
docker-run: ## Run the pipeline in Docker, persisting outputs to ./data and ./artifacts
	docker run --rm -v "$(CURDIR)/data:/app/data" -v "$(CURDIR)/artifacts:/app/artifacts" \
		--env-file .env.example $(IMAGE):latest run

.PHONY: clean
clean: ## Remove generated data, artifacts and caches
	rm -rf data/raw data/*.duckdb* artifacts/* .pytest_cache .mypy_cache .ruff_cache .coverage
