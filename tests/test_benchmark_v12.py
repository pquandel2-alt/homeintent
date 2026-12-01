"""Regression coverage for temporary storage used by the V12 CLI."""

import os
from pathlib import Path
import subprocess
import sys


def test_v12_benchmark_removes_storage_when_a_budget_fails(tmp_path):
    script = Path(__file__).resolve().parents[1] / "scripts" / "benchmark_v12.py"
    result = subprocess.run(
        [
            sys.executable, str(script), "--registry-size", "20",
            "--iterations", "3", "--warmup", "1", "--max-event-storm-ms", "0",
        ],
        env={**os.environ, "TMPDIR": str(tmp_path), "TMP": str(tmp_path), "TEMP": str(tmp_path)},
        capture_output=True,
        text=True,
        timeout=30,
    )

    assert result.returncode == 1, result.stderr
    assert "event_storm_1000:" in result.stdout
    assert "budget=0 ms" in result.stdout
    assert list(tmp_path.iterdir()) == []
