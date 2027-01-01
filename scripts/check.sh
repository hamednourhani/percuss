#!/usr/bin/env bash
set -euo pipefail

make check-docs
uv run pytest -q
