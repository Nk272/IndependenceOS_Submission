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
