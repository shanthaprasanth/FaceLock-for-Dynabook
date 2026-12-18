#!/bin/sh
# Compatibility shim. Use: ~/.local/share/facelock/bin/facelock lock
# (project path is not renamed yet; see DEV_PLAN.md).
exec "$(dirname -- "$0")/bin/facelock-lock" "$@"
