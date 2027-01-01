#!/usr/bin/env bash
set -euo pipefail

make check-docs
uv run pytest -q
uv run python scripts/install_smoke.py
