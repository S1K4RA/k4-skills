#!/usr/bin/env bash
# One-time (and re-runnable) setup of this workspace hub on this machine.
#  1. Checks the workspace.local.json paths (a repo marked optional in workspace.json may be left
#     out: it is skipped with a note)
#  2. Writes .claude/settings.local.json so a hub session can read and edit the hub and the code
#     repos, with secret files denied and git push set to ask
#  3. Registers this hub as the OpenSpec store named in workspace.json -> name
#  4. Installs the /opsx commands and skills for Claude Code (hub + repos) where missing
#  5. Reports which code repos already point their openspec/ at the hub and carry the pointer
#     and the reminder hook (scripts/wire-repo.sh adds what is missing)
set -euo pipefail

HUB="$(cd "$(dirname "$0")/.." && pwd)"
WS="$HUB/workspace.json"
LOCAL="$HUB/workspace.local.json"
command -v jq >/dev/null || { echo "jq is required (brew install jq)" >&2; exit 1; }
NAME=$(jq -r '.name // empty' "$WS")
[[ "$NAME" =~ ^[a-z][a-z0-9-]*$ ]] || { echo "workspace.json: name must be lowercase letters, digits and hyphens" >&2; exit 1; }

if [[ ! -f "$LOCAL" ]]; then
  cp "$HUB/workspace.local.example.json" "$LOCAL"
  echo "Created $LOCAL from the example. Set the paths for this machine, then run this script again." >&2
  exit 1
fi

all_keys=$(jq -r '.repos | keys_unsorted[]' "$WS")
keys=""
dirs=()
for k in $all_keys; do
  p=$(jq -r --arg k "$k" '.paths[$k] // empty' "$LOCAL")
  if [[ -z "$p" || ! -d "$p" ]]; then
    if jq -e --arg k "$k" '.repos[$k].optional == true' "$WS" >/dev/null; then
      echo "[$k] not configured on this machine (no folder at paths.$k in $LOCAL); skipped"
      continue
    fi
    echo "[$k] path missing or not a directory: '${p}' (edit $LOCAL)" >&2
    exit 1
  fi
  keys="$keys $k"
  dirs+=("$p")
  echo "[$k] $p"
done

# 2. Claude Code: let a hub session read and edit the hub and the code repos without prompts,
#    but never touch config or secrets (local, gitignored file). Existing rules are kept;
#    re-running only adds what is missing. The secret patterns and the allowed commands are the
#    built-in lists below plus workspace.json -> permissions.secret_globs / permissions.commands.
mkdir -p "$HUB/.claude"
SETTINGS="$HUB/.claude/settings.local.json"
[[ -s "$SETTINGS" ]] || echo '{}' > "$SETTINGS"
tmp=$(mktemp)
# --args makes every later argument a value, so the settings file comes in on stdin.
# $ARGS.positional[0] is the hub, the rest are the code repos.
jq --slurpfile ws "$WS" '
  ($ARGS.positional) as $all
  | ($ARGS.positional[1:]) as $repos
  | (["**/.env", "**/.env.*", "**/*.env.*", "**/config.local.*", "**/secrets.*",
      "**/appsettings*.json", "**/firebase-service-account*.json", "**/firebase-adminsdk*.json",
      "**/serviceAccountKey*.json", "**/service-account*.json",
      "**/google-services.json", "**/GoogleService-Info.plist", "**/key.properties", "**/local.properties",
      "**/*.jks", "**/*.keystore", "**/*.p12", "**/*.pfx", "**/*.pem", "**/*.key"]
     + ($ws[0].permissions.secret_globs // []) | unique) as $secrets
  | (["git", "openspec", "jq", "graphify",
      "grep", "rg", "find", "ls", "cat", "head", "tail", "sed", "awk", "wc", "diff", "sort", "uniq",
      "tar", "mkdir", "cp", "mv", "touch"]
     + ($ws[0].permissions.commands // []) | unique) as $cmds
  | .permissions.additionalDirectories = $repos
  | .permissions.allow = (((.permissions.allow // [])
      + [$all[] | "Read(/\(.)/**)", "Edit(/\(.)/**)"]
      + [$cmds[] | "Bash(\(.) *)"]
      + ["Bash(scripts/*)", "Bash(./scripts/*)"]) | unique)
  | .permissions.ask = (((.permissions.ask // []) + ["Bash(git push*)"]) | unique)
  | .permissions.deny = (((.permissions.deny // [])
      + [$all[] as $d | $secrets[] | "Edit(/\($d)/\(.))", "Read(/\($d)/\(.))"]) | unique)
' --args "$HUB" ${dirs[@]+"${dirs[@]}"} < "$SETTINGS" > "$tmp"
[[ -s "$tmp" ]] || { echo "failed to update $SETTINGS" >&2; rm -f "$tmp"; exit 1; }
mv "$tmp" "$SETTINGS"
echo "Wrote $SETTINGS"

# 3. OpenSpec store registration (so `openspec ... --store <name>` and repo pointers resolve here).
if command -v openspec >/dev/null; then
  if openspec store list --json 2>/dev/null | jq -e --arg id "$NAME" '.. | objects | select(.id? == $id)' >/dev/null 2>&1; then
    echo "OpenSpec store '$NAME' already registered"
  else
    openspec store register "$HUB" --id "$NAME" --yes
  fi
else
  echo "openspec CLI not found; install it (npm i -g @fission-ai/openspec), then run: openspec store register $HUB --id $NAME --yes" >&2
fi

# 4. /opsx commands + skills. `openspec init` keeps an existing config.yaml (and its store pointer).
if command -v openspec >/dev/null; then
  for d in "$HUB" ${dirs[@]+"${dirs[@]}"}; do
    if [[ -d "$d/.claude/commands/opsx" ]]; then
      echo "/opsx already installed: $d"
    elif [[ -f "$d/openspec/config.yaml" ]]; then
      (cd "$d" && openspec init --tools claude --no-animation >/dev/null) && echo "/opsx installed: $d"
    else
      echo "/opsx skipped (no openspec/config.yaml yet; run scripts/wire-repo.sh first): $d"
    fi
  done
fi

# 5. Code repo pointers.
echo
echo "Code repo status:"
for k in $keys; do
  p=$(jq -r --arg k "$k" '.paths[$k]' "$LOCAL")
  cfg="$p/openspec/config.yaml"
  if [[ -f "$cfg" ]] && grep -qE "^store:[[:space:]]*$NAME[[:space:]]*\$" "$cfg"; then
    os="openspec -> hub"
  elif [[ -d "$p/openspec" ]]; then
    os="has its OWN openspec/ (move its specs and changes to the hub, then scripts/wire-repo.sh $k)"
  else
    os="no openspec/ (scripts/wire-repo.sh $k)"
  fi
  if grep -qs "workspace-hub: $NAME " "$p/CLAUDE.md" "$p/AGENTS.md" "$p/AGENT.md"; then
    ptr="pointer present"
  else
    ptr="pointer missing (scripts/wire-repo.sh $k)"
  fi
  if [[ -f "$p/.claude/hooks/$NAME-workspace-reminder.sh" ]]; then
    hook="hook present"
  else
    hook="hook missing (scripts/wire-repo.sh $k)"
  fi
  echo "  [$k] $os; $ptr; $hook"
done
