SHELL := /bin/sh
export TIKTOKEN_CACHE_DIR := $(CURDIR)/.cache/tiktoken
RUN := uv run --frozen --offline

.PHONY: setup fmt lint type test check live-check

setup:
	uv sync --frozen --extra eval
	mkdir -p "$(TIKTOKEN_CACHE_DIR)"
	$(RUN) python -c "import tiktoken; tiktoken.get_encoding('o200k_base')"

fmt:
	$(RUN) ruff format .
	$(RUN) ruff check --fix .

lint:
	$(RUN) ruff check .
	$(RUN) ruff format --check .

type:
	$(RUN) mypy src

test:
	$(RUN) pytest

check: lint type test

# Real model calls. Only run when a phase allows it.
live-check:
	$(RUN) pytest -m live
