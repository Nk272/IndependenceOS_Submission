# ABOUTME: Provides the local clinic, reproducible evaluation and offline replay entry points.
# ABOUTME: Installs pinned Python dependencies into a project-local virtual environment.
export UV_CACHE_DIR := .runtime/uv
python := .venv/bin/python
.PHONY: demo eval replay setup test walkthrough

demo: setup
	$(python) -m uvicorn app.api:api --host 127.0.0.1 --port 8765

setup: .venv/.installed

.venv/.installed: requirements.txt
	uv venv --allow-existing --python 3.12
	uv pip install -r requirements.txt
	touch $@

eval: setup
	$(python) evaluate.py

replay: setup
	$(python) evaluate.py reports/first

test: setup
	$(python) -m unittest discover -s tests -v

walkthrough: setup
	$(python) walkthrough.py

.PHONY: web
web:
	mkdir -p .runtime
	tsc --strict --target ES2022 --lib ES2022,DOM --outDir .runtime web/clinic.ts
	head -2 web/clinic.ts > web/clinic.js
	cat .runtime/clinic.js >> web/clinic.js

.PHONY: replay-all eval-context eval-openrouter eval-deepseek demo-deepseek
replay-all: setup
	@for run in first verified paired-rules llama three-rules three-llama hybrid deepseek-first deepseek-context; do \
		$(python) evaluate.py reports/$$run || exit 1; \
	done

eval-context: export INDEPENDENCE_CONTEXT_TRIAL=1
eval-context: eval-deepseek
eval-deepseek demo-deepseek: export INDEPENDENCE_DEEPSEEK=1
eval-deepseek: eval-openrouter
demo-deepseek: demo

eval-openrouter: setup
	$(python) -u evaluate.py openrouter

.PHONY: eval-hybrid replay-hybrid
eval-hybrid: setup
	$(python) -u evaluate.py hybrid

replay-hybrid: setup
	$(python) evaluate.py reports/hybrid

.PHONY: eval-llm replay-llm
eval-llm: setup
	$(python) -u evaluate.py llama

replay-llm: setup
	$(python) evaluate.py reports/llama

.PHONY: challenge-hybrid
challenge-hybrid: setup
	$(python) challenge.py hybrid

.PHONY: test-llm challenge-llm
test-llm: setup
	PYTHONPATH=. $(python) tests/live_llama.py

challenge-llm: setup
	$(python) challenge.py llama

.PHONY: compare-three
compare-three: setup
	mkdir -p runs
	$(python) three_way.py > runs/three-way.html

.PHONY: compare
compare: setup
	mkdir -p runs
	$(python) compare.py > runs/comparison.html
