#!/usr/bin/env bash
# Point a code repo at this hub. Run it once per repo, and again for a repo added later.
#   scripts/wire-repo.sh <key>... [--dry-run]
#   scripts/wire-repo.sh --all [--dry-run]
# For each repo it makes four changes, each only when missing:
#   1. openspec/config.yaml   the store pointer (snippets/openspec-pointer.yaml), so openspec and
#                             /opsx run inside the repo use the hub
#   2. the rules file         appends the hub section (snippets/repo-pointer.md) to the first
#                             existing file of repos.<key>.rules, else to a new CLAUDE.md
#   3. .claude/hooks/         the reminder hook (snippets/hooks/), which asks, on the first code
#                             edit of a session, whether the hub needs a matching update
#   4. .claude/settings.json  registers that hook (PostToolUse on Edit|Write|MultiEdit|NotebookEdit);
#                             other settings in the file are kept
# REFUSES a repo that has its own openspec/specs or openspec/changes: move them to the hub first
# (docs/MIGRATION.md), or it would end up with two OpenSpec roots.
# It never commits. Review the changes in each repo (git status, git diff) and commit them there.
# --dry-run prints what would change and writes nothing.
# Exit 0 ok, 1 a repo was refused or failed, 2 usage error.
set -uo pipefail

usage() { awk 'NR > 1 && /^#/ { sub(/^# ?/, ""); print; next } NR > 1 { exit }' "$0"; }
case "${1:-}" in ''|help|-h|--help) usage; exit 0 ;; esac

. "$(dirname "$0")/lib/common.sh"

DRY=0; KEYS=()
for a in "$@"; do
  case $a in
    --dry-run) DRY=1 ;;
    --all) while IFS= read -r k; do KEYS+=("$k"); done < <(repo_keys) ;;
    -*) echo "wire-repo.sh: unknown option '$a'" >&2; usage >&2; exit 2 ;;
    *) is_repo_key "$a" || { echo "wire-repo.sh: unknown repo key '$a' (workspace.json has: $(repo_keys | paste -sd' ' -))" >&2; exit 2; }
       KEYS+=("$a") ;;
  esac
done
((${#KEYS[@]})) || { echo "wire-repo.sh: name at least one repo key, or --all" >&2; exit 2; }

HOOK_NAME="$WS_NAME-workspace-reminder.sh"
HOOK_SRC="$HUB/snippets/hooks/$HOOK_NAME"
POINTER_SRC="$HUB/snippets/repo-pointer.md"
MARK="workspace-hub: $WS_NAME "
for f in "$HOOK_SRC" "$POINTER_SRC" "$HUB/snippets/openspec-pointer.yaml"; do
  [[ -f "$f" ]] || die "missing $f"
done

say() { if ((DRY)); then echo "  would: $*"; else echo "  $*"; fi; }

wire_one() {
  local key=$1 p cfg rules="" f hook settings tmp cmdline
  if repo_absent "$key"; then absent_note "$key"; return 0; fi
  p=$(repo_path "$key") || return 1
  echo "[$key] $p"

  # 1. OpenSpec pointer.
  cfg="$p/openspec/config.yaml"
  if [[ -d "$p/openspec/specs" || -d "$p/openspec/changes" ]] \
     && [[ -n "$(find "$p/openspec/specs" "$p/openspec/changes" -type f ! -name .gitkeep 2>/dev/null | head -1)" ]]; then
    echo "  REFUSED: $p/openspec holds its own specs or changes. Move them to the hub"
    echo "           (docs/MIGRATION.md), delete openspec/specs, changes and schemas there, then run this again."
    return 1
  fi
  if [[ -f "$cfg" ]] && grep -qE "^store:[[:space:]]*$WS_NAME[[:space:]]*\$" "$cfg"; then
    echo "  openspec/config.yaml already points at store '$WS_NAME'"
  else
    [[ -f "$cfg" ]] && say "replace openspec/config.yaml (it did not point at store '$WS_NAME')" \
      || say "create openspec/config.yaml -> store '$WS_NAME'"
    if ((!DRY)); then
      mkdir -p "$p/openspec" && cp "$HUB/snippets/openspec-pointer.yaml" "$cfg" || return 1
      rmdir "$p/openspec/specs" "$p/openspec/changes" 2>/dev/null || true
    fi
  fi

  # 2. Hub section in the repo's rules file.
  while IFS= read -r f; do
    [[ -n "$f" && -f "$p/$f" ]] && { rules=$f; break; }
  done < <(jq -r --arg k "$key" '.repos[$k].rules[]? // empty' "$WS")
  [[ -n "$rules" ]] || rules=CLAUDE.md
  if grep -qsF "$MARK" "$p/CLAUDE.md" "$p/AGENTS.md" "$p/AGENT.md" "$p/$rules"; then
    echo "  hub section already in the rules file"
  else
    [[ -f "$p/$rules" ]] && say "append the hub section to $rules" || say "create $rules with the hub section"
    if ((!DRY)); then
      [[ -s "$p/$rules" && -n "$(tail -c1 "$p/$rules")" ]] && printf '\n' >>"$p/$rules"
      [[ -s "$p/$rules" ]] && printf '\n' >>"$p/$rules"
      sed "s/REPO_KEY/$key/g" "$POINTER_SRC" >>"$p/$rules" || return 1
    fi
  fi

  # 3. Reminder hook.
  hook="$p/.claude/hooks/$HOOK_NAME"
  if [[ -f "$hook" ]] && cmp -s "$HOOK_SRC" "$hook"; then
    echo "  reminder hook already installed"
  else
    [[ -f "$hook" ]] && say "update .claude/hooks/$HOOK_NAME" || say "install .claude/hooks/$HOOK_NAME"
    if ((!DRY)); then
      mkdir -p "$p/.claude/hooks" && cp "$HOOK_SRC" "$hook" && chmod +x "$hook" || return 1
    fi
  fi

  # 4. Hook registration. Other keys of the settings file are kept as they are.
  settings="$p/.claude/settings.json"
  cmdline="bash \"\$CLAUDE_PROJECT_DIR/.claude/hooks/$HOOK_NAME\" $key"
  if [[ -f "$settings" ]] && grep -qF "$HOOK_NAME" "$settings"; then
    echo "  hook already registered in .claude/settings.json"
  elif [[ -f "$settings" ]] && ! jq -e . "$settings" >/dev/null 2>&1; then
    echo "  FAILED: $settings is not valid JSON; register the hook by hand (snippets/hooks/settings.example.json)"
    return 1
  else
    [[ -f "$settings" ]] && say "add the PostToolUse hook to .claude/settings.json (other settings kept)" \
      || say "create .claude/settings.json with the PostToolUse hook"
    if ((!DRY)); then
      mkdir -p "$p/.claude"
      [[ -s "$settings" ]] || echo '{}' >"$settings"
      tmp=$(mktemp)
      jq --arg c "$cmdline" '.hooks.PostToolUse = ((.hooks.PostToolUse // [])
          + [{matcher: "Edit|Write|MultiEdit|NotebookEdit", hooks: [{type: "command", command: $c}]}])' \
        "$settings" >"$tmp" && [[ -s "$tmp" ]] && mv "$tmp" "$settings" || { rm -f "$tmp"; echo "  FAILED to update $settings"; return 1; }
    fi
  fi
  ((DRY)) || echo "  review: git -C $p status --short"
}

rc=0
for k in "${KEYS[@]}"; do wire_one "$k" || rc=1; done
((DRY)) && echo "(dry run: nothing was written)"
exit $rc
