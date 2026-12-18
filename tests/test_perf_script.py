"""Pure helpers of ``scripts/perf.py`` (the numbers in the Task 5 reports come from them)."""

import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def perf() -> ModuleType:
    spec = importlib.util.spec_from_file_location("perf_script", ROOT / "scripts" / "perf.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses resolve annotations through sys.modules
    spec.loader.exec_module(module)
    return module


def test_percentiles_of_1_to_100(perf: ModuleType) -> None:
    stats = perf.percentiles([float(v) for v in range(1, 101)])

    assert stats["p50"] == pytest.approx(50.5)
    assert stats["p95"] == pytest.approx(95.05)
    assert stats["p99"] == pytest.approx(99.01)
    assert stats["max"] == 100.0


def test_percentiles_of_tiny_samples(perf: ModuleType) -> None:
    assert perf.percentiles([])["p99"] == 0.0
    assert perf.percentiles([0.2])["p50"] == 0.2


def test_spread_is_relative_to_median(perf: ModuleType) -> None:
    assert perf.spread([90.0, 100.0, 110.0]) == {
        "min": 90.0,
        "median": 100.0,
        "max": 110.0,
        "spread_pct": 20.0,
    }


def test_server_usage_counts_only_the_window(perf: ModuleType, tmp_path: Path) -> None:
    metrics = tmp_path / "m.jsonl"
    rows = [
        {"t": 0.0, "user": 1.0, "sys": 0.0, "rss": 10 * 2**20},
        {"t": 10.0, "user": 2.0, "sys": 0.0, "rss": 20 * 2**20},  # window start
        {"t": 20.0, "user": 6.0, "sys": 1.0, "rss": 30 * 2**20},  # window end
        {"t": 30.0, "user": 9.0, "sys": 2.0, "rss": 90 * 2**20},
    ]
    metrics.write_text("\n".join(json.dumps(r) for r in rows), "utf-8")

    usage = perf.server_usage(metrics, 10.0, 20.0)

    assert usage["cpu_s"] == 5.0  # (6 - 2) user + (1 - 0) sys
    assert usage["cpu_pct_of_one_core"] == 50.0
    assert usage["rss_mb_max"] == 30.0


def test_summarize_counts_4xx_5xx_and_transport_errors(perf: ModuleType) -> None:
    samples = [
        perf.Sample(0.0, "GET /accounts", 200, 0.010),
        perf.Sample(0.0, "GET /accounts", 503, 0.500),
        perf.Sample(0.0, "POST /transactions", 0, 30.0),
        perf.Sample(0.0, "POST /transactions", 201, 0.020),
    ]

    summary = perf.summarize(samples, 0.0, 2.0)

    assert summary["requests"] == 4
    assert summary["errors"] == 2
    assert summary["rps"] == 2.0
    assert summary["by_endpoint"]["GET /accounts"]["errors"] == 1
