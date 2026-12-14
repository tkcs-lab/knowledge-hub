"""The pure parts of scripts/bench_search.py and the syntax of scripts/bench_sample.sh."""
from __future__ import annotations

import importlib.util
import subprocess
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
pytestmark = pytest.mark.unit


def _load():
    spec = importlib.util.spec_from_file_location("bench_search", SCRIPTS / "bench_search.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


bench = _load()


def test_percentile_nearest_rank() -> None:
    values = [float(i) for i in range(1, 101)]
    assert bench.percentile(values, 50) == 50.0
    assert bench.percentile(values, 95) == 95.0
    assert bench.percentile(values, 99) == 99.0
    assert bench.percentile(values, 100) == 100.0


def test_percentile_edges() -> None:
    assert bench.percentile([], 95) == 0.0
    assert bench.percentile([7.0], 99) == 7.0
    assert bench.percentile([3.0, 1.0, 2.0], 0) == 1.0


def test_summarise_counts_modes_and_errors() -> None:
    samples = [
        {"ms": 10.0, "mode": "hybrid", "error": False},
        {"ms": 20.0, "mode": "hybrid", "error": False},
        {"ms": 30.0, "mode": "keyword", "error": False},
        {"ms": 999.0, "mode": None, "error": True},
    ]
    out = bench.summarise(samples)
    assert out["requests"] == 4
    assert out["errors"] == 1
    assert out["p50_ms"] == 20.0
    assert out["p99_ms"] == 30.0
    assert out["modes"] == {"hybrid": 2, "keyword": 1}


def test_summarise_empty() -> None:
    out = bench.summarise([])
    assert out == {"requests": 0, "errors": 0, "p50_ms": 0.0, "p95_ms": 0.0, "p99_ms": 0.0, "modes": {}}


def test_bench_sample_syntax_and_usage() -> None:
    script = str(SCRIPTS / "bench_sample.sh")
    assert subprocess.run(["sh", "-n", script], check=False).returncode == 0
    assert subprocess.run(["sh", script], check=False, capture_output=True).returncode == 2
