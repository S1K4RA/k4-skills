#!/usr/bin/env bash
# Check that this machine can plan in the hub and build, test and run each code repo.
# Reports only; installs nothing.
#   scripts/doctor.sh              # the hub tools, then every repo in workspace.json
#   scripts/doctor.sh <key>...     # the hub tools, then only these repos
# Each line is ok / warn / FAIL; warn and FAIL lines carry a "fix:" hint.
# The checks per repo come from its stack library (scripts/repo.sh <key> doctor).
# Exits 1 if any check FAILs, 0 otherwise (warnings allowed).
set -uo pipefail

case "${1:-}" in help|-h|--help) sed -n '2,/^set /{/^set /d;s/^# \{0,1\}//;p;}' "$0"; exit 0 ;; esac

. "$(dirname "$0")/lib/common.sh"

fails=0
ok()   { printf '  ok    %s\n' "$1"; }
warn() { printf '  warn  %s\n' "$1"; [[ -n "${2:-}" ]] && printf '        fix: %s\n' "$2"; return 0; }
bad()  { printf '  FAIL  %s\n' "$1"; [[ -n "${2:-}" ]] && printf '        fix: %s\n' "$2"; fails=$((fails + 1)); }

echo "[hub] $HUB"
ok "jq $(jq --version 2>/dev/null | sed 's/^jq-//')"
has git && ok "$(git --version)" || bad "git not found" "install git"
if has openspec; then
  v=$(openspec --version 2>/dev/null | grep -oE '[0-9]+\.[0-9]+\.[0-9]+' | head -1)
  if version_ge "${v:-0}" "1.14.0"; then ok "OpenSpec CLI $v"
  else bad "OpenSpec CLI ${v:-?} is older than 1.14 (stores need 1.14)" "npm i -g @fission-ai/openspec"; fi
  if openspec store list --json 2>/dev/null | jq -e --arg id "$WS_NAME" '.. | objects | select(.id? == $id)' >/dev/null 2>&1; then
    ok "OpenSpec store '$WS_NAME' registered"
  else
    bad "OpenSpec store '$WS_NAME' is not registered on this machine" "scripts/setup.sh"
  fi
else
  bad "openspec CLI not found" "npm i -g @fission-ai/openspec"
fi
[[ -f "$HUB/openspec/schemas/superpowers-bridge/schema.yaml" ]] && ok "superpowers-bridge schema present" \
  || bad "openspec/schemas/superpowers-bridge is missing" "restore it from git"
[[ -f "$HUB/.claude/settings.local.json" ]] && ok "hub session permissions written" \
  || warn "no local Claude permissions for the hub yet" "scripts/setup.sh"

if [[ $# -gt 0 ]]; then keys="$*"; else keys=$(repo_keys); fi
for k in $keys; do
  is_repo_key "$k" || { echo "[$k]"; bad "not a repo key in workspace.json" "use one of: $(repo_keys | paste -sd' ' -)"; continue; }
  if repo_absent "$k"; then absent_note "$k"; continue; fi
  p=$(jq -r --arg k "$k" '.paths[$k] // empty' "$LOCAL")
  echo "[$k] ${p:-?} ($(repo_kind "$k"))"
  if [[ -z "$p" || ! -d "$p" ]]; then bad "path missing or not a directory" "edit $LOCAL"; continue; fi
  bash "$HUB/scripts/repo.sh" "$k" doctor || fails=$((fails + 1))
done

echo
if ((fails > 0)); then echo "Some checks failed (see the FAIL lines above)."; exit 1; fi
echo "All required checks passed."
