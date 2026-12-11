#!/usr/bin/env bash
# __APP__: health (keep next to __APP__-tools.sh)
exec "$(dirname "$0")/__APP__-tools.sh" health "$@"
