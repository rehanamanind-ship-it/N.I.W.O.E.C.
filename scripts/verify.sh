#!/usr/bin/env bash
set -euo pipefail

python -m pip install -e '.[dev,treesitter]'
python -m ruff check src tests
python -m ruff format --check src tests
python -m mypy --strict src
python -m pytest --cov=niwoec --cov-fail-under=85
python -m build
python -m venv /tmp/niwoec-verify
/tmp/niwoec-verify/bin/pip install --force-reinstall \
    dist/niwoec-3.1.0-py3-none-any.whl
test "$(/tmp/niwoec-verify/bin/niwoec --version)" = "3.1.0"
/tmp/niwoec-verify/bin/python -c 'import niwoec.ai'
/tmp/niwoec-verify/bin/niwoec help >/dev/null
echo "OK: all checks passed and wheel built"
