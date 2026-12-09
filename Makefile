# Thin wrapper over scripts/check.py (the source of truth, works without make).
# On Windows without make, run: python scripts/check.py <target>
PYTHON ?= python

.PHONY: setup lint test check mutation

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
