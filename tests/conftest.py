"""Shared fixtures."""

import io
import json
import logging
from collections.abc import Callable, Iterator
from typing import Any

import pytest

from fintrack.logs import LOGGER_NAME, configure_logging

LogLines = Callable[[], list[dict[str, Any]]]


@pytest.fixture
def log_lines() -> Iterator[LogLines]:
    """Capture the real JSON log output; returns a callable parsing every line emitted so far."""
    stream = io.StringIO()
    handler = configure_logging(logging.DEBUG, stream)

    def lines() -> list[dict[str, Any]]:
        return [json.loads(line) for line in stream.getvalue().splitlines()]

    yield lines
    logging.getLogger(LOGGER_NAME).removeHandler(handler)
