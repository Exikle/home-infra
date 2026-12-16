#!/bin/sh
set -eu

keys="$XDG_CONFIG_HOME/ai-mcp"
(
  umask 077
  mkdir -p "$keys"
  printf '%s' "$KEY_OPS" > "$keys/ops.key"
  printf '%s' "$KEY_GENERAL" > "$keys/general.key"
  printf '%s' "$KEY_PASEO" > "$keys/opencode-cli.key"
)

export PATH="$HOME/.local/bin:${MISE_DATA_DIR:-${XDG_DATA_HOME:-$HOME/.local/share}/mise}/shims:$PATH"
exec /usr/local/bin/paseo-docker-entrypoint "$@"
