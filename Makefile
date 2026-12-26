SHELL := /bin/sh
export TIKTOKEN_CACHE_DIR := $(CURDIR)/.cache/tiktoken
RUN := uv run --frozen --offline

.PHONY: setup fmt lint type test check live-check setup-lingua test-lingua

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

# Every branch of the memory path check must run under its own tests.
.PHONY: coverage-paths
coverage-paths:
	$(RUN) coverage run --branch --include='src/ctxlayer/memory/paths.py' -m pytest -q \
		tests/unit/test_paths.py
	$(RUN) coverage report -m --fail-under=100

# The lingua extra, the pinned LLMLingua-2 model and the token encodings. Downloads about 1 GB.
setup-lingua:
	uv sync --frozen --inexact --extra eval --extra lingua
	mkdir -p "$(TIKTOKEN_CACHE_DIR)"
	$(RUN) python -c "import tiktoken; tiktoken.get_encoding('o200k_base')"
	$(RUN) python -c "from ctxlayer.compressors.lingua import download; download()"

# The real model, offline. Needs setup-lingua.
test-lingua:
	HF_HUB_OFFLINE=1 $(RUN) pytest -m lingua

# Rebuild the published synthetic and cross-session reports from the committed cassettes and
# compare every byte.
# No network and no model.
.PHONY: bench-replay
REPLAY_DIR := .cache/bench-replay
PUBLISHED_DIR := bench/results/tier1/synthetic
SESSIONS_DIR := bench/results/tier3/sessions
SESSION_FILES := rows.jsonl report.json report.md session-backup-move.packet.txt \
	session-choir-tour.packet.txt
bench-replay:
	rm -rf $(REPLAY_DIR)
	$(RUN) ctxlayer bench run --split test --provider replay --budgets 0.25,0.10 \
		--compressors truncate_recent,random_turns,summary,ledger \
		--results-dir $(REPLAY_DIR) --run-id synthetic
	cmp $(REPLAY_DIR)/synthetic/rows.jsonl $(PUBLISHED_DIR)/rows.jsonl
	cmp $(REPLAY_DIR)/synthetic/report.json $(PUBLISHED_DIR)/report.json
	cmp $(REPLAY_DIR)/synthetic/report.md $(PUBLISHED_DIR)/report.md
	$(RUN) ctxlayer bench sessions --provider replay --results-dir $(REPLAY_DIR) --run-id sessions
	for file in $(SESSION_FILES); do \
		cmp $(REPLAY_DIR)/sessions/$$file $(SESSIONS_DIR)/$$file || exit 1; \
	done

# Real model calls. Only run when a phase allows it.
live-check:
	$(RUN) pytest -m live

.PHONY: skill skill-check

# Regenerate the skill's copy of the pack code from src/.
skill:
	python3 scripts/build_skill.py

skill-check:
	uvx --from skills-ref==0.1.1 agentskills validate skills/compress-context
