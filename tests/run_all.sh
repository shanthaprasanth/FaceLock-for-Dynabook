#!/bin/sh
# Run all FaceLock checks.
set -eu
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
PY="${FACELOCK_PYTHON:-}"
if [ -z "$PY" ]; then
    if [ -x "$HOME/.local/share/facelock/venv/bin/python" ]; then
        PY="$HOME/.local/share/facelock/venv/bin/python"
    elif [ -x "$HOME/aegis-face-env/bin/python" ]; then
        PY="$HOME/aegis-face-env/bin/python"
    else
        PY=python3
    fi
fi

cd "$ROOT"
echo "== Python compilation =="
"$PY" -m py_compile facelock/*.py aegis_ir_engine.py test_aegis_ir_engine.py

echo "== Legacy engine tests =="
"$PY" -m unittest -q test_aegis_ir_engine

echo "== FaceLock test suite =="
"$PY" -m unittest discover -s tests -v

echo "== C auth build & protocol tests =="
if command -v make >/dev/null 2>&1 && command -v gcc >/dev/null 2>&1; then
    make -C auth all test
fi

echo "== Shell syntax =="
for script in bin/facelock bin/facelock-lock install.sh uninstall.sh update.sh; do
    [ -f "$script" ] || continue
    sh -n "$script"
    echo "  ok: $script"
done

echo "ALL CHECKS PASSED"
