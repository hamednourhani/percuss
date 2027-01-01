.PHONY: help check-docs setup test benchmark run-rules run-ai replay

RESET_TIMEOUT ?= 60
OUT ?= runs/001
RUNS ?= 5
MAX_SECONDS ?= 25

help: ## Show available helper targets
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-12s\033[0m %s\n", $$1, $$2}'

check-docs: ## Verify docs links, heading anchors, and CLAUDE.md symlink
	python3 scripts/check_docs.py

setup: ## Install Python dependencies via uv (after Step 1A adds pyproject.toml)
	uv sync

test: ## Run test suite against mocks/stubs and sample_service.py
	uv run pytest

benchmark: ## Run D5 planted-bug benchmark (RUNS, MAX_SECONDS)
	uv run python scripts/run_benchmark.py --runs "$(RUNS)" --max-seconds "$(MAX_SECONDS)"

run-rules: ## Run non-AI baseline (SCHEMA, LIMITS, URL, RESET, optional OUT, RESET_TIMEOUT)
	@test -n "$(SCHEMA)" || (echo "SCHEMA is required"; exit 1)
	@test -n "$(LIMITS)" || (echo "LIMITS is required"; exit 1)
	@test -n "$(URL)" || (echo "URL is required"; exit 1)
	@test -n "$(RESET)" || (echo "RESET is required"; exit 1)
	uv run percuss run \
		--schema "$(SCHEMA)" \
		--limits "$(LIMITS)" \
		--url "$(URL)" \
		--reset "$(RESET)" \
		--reset-timeout "$(RESET_TIMEOUT)" \
		--planner rules \
		--out "$(OUT)"

run-ai: ## Run single-round AI mode (adds API_BASE_URL, API_KEY_ENV, MODEL)
	@test -n "$(SCHEMA)" || (echo "SCHEMA is required"; exit 1)
	@test -n "$(LIMITS)" || (echo "LIMITS is required"; exit 1)
	@test -n "$(URL)" || (echo "URL is required"; exit 1)
	@test -n "$(RESET)" || (echo "RESET is required"; exit 1)
	@test -n "$(API_BASE_URL)" || (echo "API_BASE_URL is required"; exit 1)
	@test -n "$(API_KEY_ENV)" || (echo "API_KEY_ENV is required"; exit 1)
	@test -n "$(MODEL)" || (echo "MODEL is required"; exit 1)
	uv run percuss run \
		--schema "$(SCHEMA)" \
		--limits "$(LIMITS)" \
		--url "$(URL)" \
		--reset "$(RESET)" \
		--reset-timeout "$(RESET_TIMEOUT)" \
		--planner rules+ai \
		--api-base-url "$(API_BASE_URL)" \
		--api-key-env "$(API_KEY_ENV)" \
		--model "$(MODEL)" \
		--out "$(OUT)"

replay: ## Replay a saved reproducer (URL, LIMITS, REPRODUCER)
	@test -n "$(URL)" || (echo "URL is required"; exit 1)
	@test -n "$(LIMITS)" || (echo "LIMITS is required"; exit 1)
	@test -n "$(REPRODUCER)" || (echo "REPRODUCER is required"; exit 1)
	uv run percuss replay \
		--url "$(URL)" \
		--limits "$(LIMITS)" \
		--reproducer "$(REPRODUCER)"
