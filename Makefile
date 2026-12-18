# Thin wrapper over scripts/check.py (the source of truth, works without make).
# On Windows without make, run: python scripts/check.py <target>
PYTHON ?= python

# Performance (spec.md, «Продуктивність і DI»): extra options via ARGS, e.g.
#   make load ARGS="--label baseline --workers 25"
ARGS ?=

.PHONY: setup lint test check mutation build docker-build perf-seed load profile

setup:
	$(PYTHON) scripts/check.py setup

lint:
	$(PYTHON) scripts/check.py lint

test:
	$(PYTHON) scripts/check.py test

check:
	$(PYTHON) scripts/check.py check


mutation:
	$(PYTHON) scripts/check.py mutation

build:
	$(PYTHON) scripts/check.py build

docker-build:
	$(PYTHON) scripts/check.py docker-build

perf-seed:
	$(PYTHON) scripts/check.py perf-seed $(ARGS)

load:
	$(PYTHON) scripts/check.py load $(ARGS)

profile:
	$(PYTHON) scripts/check.py profile $(ARGS)
