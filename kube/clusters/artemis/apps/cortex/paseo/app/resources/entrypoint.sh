#!/bin/sh
set -eu

export PATH="${MISE_DATA_DIR:-${XDG_DATA_HOME:-$HOME/.local/share}/mise}/shims:$PATH"
exec /usr/local/bin/paseo-docker-entrypoint "$@"
