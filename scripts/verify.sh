#!/usr/bin/env bash
set -e

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$DIR"

CI_MATRIX=false
if [[ "${1:-}" == "--ci" ]]; then
  CI_MATRIX=true
fi

# Resolve python environment: local .venv, ~/.venvs/adb_mdns, or system
if [ -f "$DIR/.venv/bin/python" ]; then
  VENV_BIN="$DIR/.venv/bin"
elif [ -f "/home/steven/.venvs/adb_mdns/bin/python" ]; then
  VENV_BIN="/home/steven/.venvs/adb_mdns/bin"
elif [ -f "/home/steven/.venvs/androidtv_adb/bin/python" ]; then
  VENV_BIN="/home/steven/.venvs/androidtv_adb/bin"
else
  VENV_BIN=""
fi

echo "==> 🔤 Running Codespell spellchecker..."
if [ -n "$VENV_BIN" ] && [ -f "$VENV_BIN/codespell" ]; then
  "$VENV_BIN/codespell"
elif command -v codespell &> /dev/null; then
  codespell
fi

echo "==> 🔍 Running Ruff linter and format check..."
if [ -n "$VENV_BIN" ] && [ -f "$VENV_BIN/ruff" ]; then
  "$VENV_BIN/ruff" format --check custom_components/ tests/
  "$VENV_BIN/ruff" check .
elif command -v ruff &> /dev/null; then
  ruff format --check custom_components/ tests/
  ruff check .
fi

echo "==> 📐 Running Mypy static type checker..."
if [ -n "$VENV_BIN" ] && [ -f "$VENV_BIN/mypy" ]; then
  "$VENV_BIN/mypy" custom_components/adb_mdns
elif command -v mypy &> /dev/null; then
  mypy custom_components/adb_mdns
fi

echo "==> 🧪 Running Pytest suite with coverage..."
if [ -n "$VENV_BIN" ] && [ -f "$VENV_BIN/pytest" ]; then
  PYTHONPATH="/home/steven/projects/homelab/homeassistant:$DIR" "$VENV_BIN/pytest" -v --cov=custom_components/adb_mdns --cov-report=term-missing
elif command -v uv &> /dev/null; then
  PYTHONPATH="/home/steven/projects/homelab/homeassistant:$DIR" uv run pytest -v --cov=custom_components/adb_mdns --cov-report=term-missing
else
  PYTHONPATH="/home/steven/projects/homelab/homeassistant:$DIR" pytest -v --cov=custom_components/adb_mdns --cov-report=term-missing
fi

if [[ "$CI_MATRIX" == true ]] && command -v uv &> /dev/null; then
  echo "==> 🌐 Running CI matrix checks (Python 3.13 mypy + Python 3.12 pytest)..."
  uv run --isolated --python 3.13 mypy custom_components/adb_mdns
  uv run --isolated --python 3.12 pytest -v
fi

if command -v docker &> /dev/null; then
  echo "==> 🏛️ Running official Home Assistant Hassfest validator..."
  docker run --rm -v "$DIR"://github/workspace ghcr.io/home-assistant/hassfest
  echo "==> ✅ All local verification, coverage, and Hassfest checks passed!"
else
  echo "==> ⚠️  Hassfest checks skipped (docker not found)"
  echo "==> ✅ Local verification passed (Hassfest checks skipped)"
fi
