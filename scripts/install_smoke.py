"""Build the package, install it in a clean environment and run it from an empty folder."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tests.sample_service import SAMPLE_LIMITS_MD, SAMPLE_OPENAPI, SampleService  # noqa: E402


def main() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        venv, run_dir = work / "venv", work / "empty"
        run_dir.mkdir()
        subprocess.run(["uv", "build", "-q", "--wheel", "-o", str(work / "dist"), str(ROOT)], check=True)
        subprocess.run(["uv", "venv", "-q", str(venv)], check=True)
        wheel = next((work / "dist").glob("*.whl"))
        subprocess.run(["uv", "pip", "install", "-q", "--python", str(venv / "bin" / "python"), str(wheel)], check=True)
        (run_dir / "openapi.json").write_text(json.dumps(SAMPLE_OPENAPI), encoding="utf-8")
        (run_dir / "LIMITS.md").write_text(SAMPLE_LIMITS_MD, encoding="utf-8")
        with SampleService() as service:
            subprocess.run(
                [str(venv / "bin" / "percuss"), "run", "--schema", "openapi.json", "--limits", "LIMITS.md",
                 "--url", service.base_url, "--reset", service.reset_cmd, "--planner", "rules",
                 "--max-seconds", "10", "--out", "out"],
                cwd=run_dir, check=True, capture_output=True, text=True, timeout=120,
            )
        assert (run_dir / "out" / "report.md").is_file(), "installed run wrote no report"
    print("OK: installed package runs from an empty folder.")


if __name__ == "__main__":
    main()
