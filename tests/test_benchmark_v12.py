"""Regression coverage for the V12 benchmark CLI."""

import os
from pathlib import Path
import subprocess
import sys

import pytest

from scripts import benchmark_v12


def _run_cli(tmp_path, *args):
    script = Path(__file__).resolve().parents[1] / "scripts" / "benchmark_v12.py"
    return subprocess.run(
        [
            sys.executable, str(script), "--registry-size", "20",
            "--iterations", "3", "--warmup", "1", *args,
        ],
        env={**os.environ, "TMPDIR": str(tmp_path), "TMP": str(tmp_path), "TEMP": str(tmp_path)},
        capture_output=True,
        text=True,
        timeout=30,
    )


def test_v12_benchmark_removes_storage_when_a_budget_fails(tmp_path):
    result = _run_cli(tmp_path, "--max-event-storm-ms", "0")

    assert result.returncode == 1, result.stderr
    assert "event_storm_1000:" in result.stdout
    assert "budget=0 ms" in result.stdout
    assert list(tmp_path.iterdir()) == []


def test_v12_benchmark_removes_storage_when_measurement_raises(tmp_path, monkeypatch):
    async def fail_after_writing(_args, storage_path):
        storage_path.write_text("{}", encoding="utf-8")
        raise RuntimeError("measurement failed")

    monkeypatch.setattr(benchmark_v12.tempfile, "tempdir", str(tmp_path))
    monkeypatch.setattr(benchmark_v12, "_run", fail_after_writing)
    monkeypatch.setattr(sys, "argv", ["benchmark_v12.py"])

    with pytest.raises(RuntimeError, match="measurement failed"):
        benchmark_v12.main()

    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(("option", "value"), [
    ("--iterations", "0"),
    ("--iterations", "-1"),
    ("--warmup", "-1"),
    ("--registry-size", "-1"),
    ("--max-event-storm-ms", "nan"),
    ("--max-event-storm-ms", "inf"),
    ("--max-event-storm-ms", "-1"),
])
def test_v12_benchmark_rejects_invalid_options(tmp_path, option, value):
    result = _run_cli(tmp_path, option, value)

    assert result.returncode == 2, result.stderr
    assert f"error: {option} must be " in result.stderr
    assert not result.stdout
    assert list(tmp_path.iterdir()) == []
