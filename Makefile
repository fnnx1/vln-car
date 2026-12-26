.PHONY: fmt-check fmt fmt-install

fmt-check:
	python3 tools/format/check.py --check

fmt:
	python3 tools/format/check.py --write

fmt-install:
	python3 -m venv runs/format/venv
	runs/format/venv/bin/python -m pip install ruff==0.17.8 clang-format==23.1.8
	cp tools/format/package.json tools/format/package-lock.json runs/format/
	npm ci --prefix runs/format --ignore-scripts --no-audit --no-fund
