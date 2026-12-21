#!/bin/sh
# Compatibility shim. Use: facelock lock
# The canonical launcher and service use the facelock prefix.
exec "$(dirname -- "$0")/bin/facelock-lock" "$@"
