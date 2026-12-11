#!/usr/bin/env bash
# __APP__: run (keep next to __APP__-tools.sh)
exec "$(dirname "$0")/__APP__-tools.sh" run "$@"
