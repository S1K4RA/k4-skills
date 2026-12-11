#!/usr/bin/env bash
# __APP__: trial (keep next to __APP__-tools.sh)
exec "$(dirname "$0")/__APP__-tools.sh" trial "$@"
