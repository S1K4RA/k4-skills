# Shared helpers for the hub scripts. Source it; don't run it.
#   . "$(dirname "$0")/lib/common.sh"
# Targets macOS /bin/bash 3.2: no associative arrays, no mapfile, no ${x,,}, and
# an empty array under `set -u` must be expanded as ${a[@]+"${a[@]}"}.
# Nothing here names a product or a repo: the repo keys, base branches and stack kinds
# all come from workspace.json, so the same scripts serve every workspace.

HUB="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
WS="$HUB/workspace.json"
LOCAL="$HUB/workspace.local.json"
TMP_ROOT="${TMPDIR:-/tmp}"; TMP_ROOT="${TMP_ROOT%/}"

die()  { printf '%s\n' "$*" >&2; exit 1; }
info() { printf '%s\n' "$*" >&2; }
has()  { command -v "$1" >/dev/null 2>&1; }

has jq || die "jq is required (brew install jq)"
[[ -f "$WS" ]] || die "$WS is missing: this is not a workspace hub"
[[ -f "$LOCAL" ]] || die "$LOCAL is missing: run onboarding (scripts/setup.sh) first"

# The workspace name (workspace.json -> name) is also the OpenSpec store id.
WS_NAME=$(jq -r '.name // empty' "$WS")
[[ "$WS_NAME" =~ ^[a-z][a-z0-9-]*$ ]] \
  || die "workspace.json: name must be lowercase letters, digits and hyphens (got '$WS_NAME')"

# Full command output goes here; scripts print only a summary plus the log path.
LOG_DIR="${WS_LOG_DIR:-$TMP_ROOT/$WS_NAME-logs}"
LOG_DIR="${LOG_DIR%/}"

# repo_keys: the code repo keys, in the order workspace.json lists them.
repo_keys() { jq -r '.repos | keys_unsorted[]' "$WS"; }

# is_repo_key <key>
is_repo_key() { jq -e --arg k "$1" '.repos | has($k)' "$WS" >/dev/null 2>&1; }

# repo_field <key> <field>: a string field of repos.<key> ("" when unset).
# A boolean comes back as "true" or "false".
repo_field() { jq -r --arg k "$1" --arg f "$2" '.repos[$k][$f] | if . == null then empty else tostring end' "$WS"; }

# repo_kind <key>: the stack library that serves the repo (repos.<key>.kind): dotnet, flutter,
# node, laravel, go or generic. A missing or unknown kind is generic.
repo_kind() {
  local k
  k=$(repo_field "$1" kind)
  [[ -n "$k" && -f "$HUB/scripts/lib/stack-$k.sh" ]] || k=generic
  printf '%s\n' "$k"
}

# repo_path <key>: main checkout of a code repo, from workspace.local.json.
repo_path() {
  local p
  p=$(jq -r --arg k "$1" '.paths[$k] // empty' "$LOCAL")
  [[ -n "$p" && -d "$p" ]] || die "[$1] path missing or not a directory: '$p' (edit $LOCAL)"
  printf '%s\n' "$p"
}

# repo_absent <key>: true for a repo marked optional in workspace.json (not every machine has it
# yet) whose paths.<key> in workspace.local.json is unset or not a folder. Scripts skip
# such a repo with absent_note instead of failing.
repo_absent() {
  local p
  jq -e --arg k "$1" '.repos[$k].optional == true' "$WS" >/dev/null 2>&1 || return 1
  p=$(jq -r --arg k "$1" '.paths[$k] // empty' "$LOCAL")
  [[ -z "$p" || ! -d "$p" ]]
}
absent_note() { printf '[%s] not configured on this machine (no folder at paths.%s in workspace.local.json); skipped\n' "$1" "$1"; }

# base_branch <key>: integration branch (repos.<key>.base_branch, or hub.base_branch for "hub").
base_branch() {
  if [[ "$1" == hub ]]; then jq -r '.hub.base_branch // "main"' "$WS"
  else jq -r --arg k "$1" '.repos[$k].base_branch // "main"' "$WS"; fi
}

# resolve_dir <key> <in>: the folder to work in. <in> is empty (main checkout), a
# path, or a worktree name under <repo>/.worktrees/ or ../<repo>-<name>.
resolve_dir() {
  local key=$1 in=${2:-} main
  main=$(repo_path "$key")
  if [[ -z "$in" ]]; then printf '%s\n' "$main"; return; fi
  if [[ -d "$in" ]]; then (cd "$in" && pwd); return; fi
  if [[ -d "$main/.worktrees/$in" ]]; then printf '%s\n' "$main/.worktrees/$in"; return; fi
  if [[ -d "$(dirname "$main")/$(basename "$main")-$in" ]]; then
    printf '%s\n' "$(dirname "$main")/$(basename "$main")-$in"; return
  fi
  die "[$key] no folder or worktree named '$in' (looked in $main/.worktrees/ and next to $main)"
}

# new_log <name>: path of a fresh, unique log file under $LOG_DIR.
new_log() {
  local f
  mkdir -p "$LOG_DIR"
  f=$(mktemp "$LOG_DIR/$1-$(date +%Y%m%d-%H%M%S)-XXXXXX") || die "cannot create a log in $LOG_DIR"
  mv "$f" "$f.log" && printf '%s.log\n' "$f"
}

# git_common <dir>: absolute path of the repo's common .git dir (the same for every worktree).
git_common() { (cd "$1" && cd "$(git rev-parse --git-common-dir 2>/dev/null)" 2>/dev/null && pwd -P); }

# with_timeout <seconds> <cmd...>: macOS has no `timeout`. The command runs in its own process
# group, stopped with TERM (KILL after 3s), so git removes its .lock files and children such as
# flutter_tester or node workers go too. Exit 142 means it hit the limit.
with_timeout() {
  perl -e '
    use POSIX ":sys_wait_h";
    my $t = shift;
    my $pid = fork;
    defined $pid or die "fork failed: $!\n";
    if (!$pid) { setpgrp(0, 0); exec @ARGV or die "exec failed: $!\n" }
    setpgrp($pid, $pid);
    sub stop {
      kill TERM => -$pid;
      for (1 .. 30) { last if waitpid($pid, WNOHANG) > 0; select undef, undef, undef, 0.1 }
      kill KILL => -$pid;
      waitpid $pid, 0;
    }
    $SIG{$_} = sub { stop(); exit 130 } for qw(INT TERM HUP);
    $SIG{ALRM} = sub { stop(); exit 142 };
    alarm $t;
    waitpid $pid, 0;
    exit($? & 127 ? 128 + ($? & 127) : $? >> 8);
  ' "$@"
}

# run_logged <log> <cmd...>: run with all output to <log> (and to the terminal too when
# WS_VERBOSE=1). Returns the command's exit code.
run_logged() {
  local log=$1; shift
  if [[ "${WS_VERBOSE:-0}" == 1 ]]; then
    "$@" 2>&1 | tee "$log"; return "${PIPESTATUS[0]}"
  fi
  "$@" >"$log" 2>&1
}

# strip_ansi: remove colour codes from stdin.
strip_ansi() { sed $'s/\x1b\\[[0-9;?]*[A-Za-z]//g'; }

# redact: mask values that look like secrets before a log excerpt is printed: key=value and
# key: value (also JSON-quoted keys and values), Bearer/Basic values, JWTs and URL userinfo.
# Line-buffered, so it can sit on a live stream.
redact() {
  sed -l -E \
    -e 's/(Bearer|Basic)[[:space:]]+[^]},;"[:space:]]+/\1 ***/Ig' \
    -e 's/eyJ[A-Za-z0-9._-]{10,}/***/g' \
    -e 's#(://[^:/@[:space:]]*:)[^@[:space:]]+@#\1***@#g' \
    -e 's/(("?)(Password|Passwd|Pwd|User ID|Uid|Secret|Token|ApiKey|Api-Key|Api_Key|Dsn|Key|Otp|Pin|Authorization|Cookie|Session)[A-Za-z_-]*"?[[:space:]]*[=:][[:space:]]*)"[^"]*"/\1"***"/Ig' \
    -e 's/(("?)(Password|Passwd|Pwd|User ID|Uid|Secret|Token|ApiKey|Api-Key|Api_Key|Dsn|Key|Otp|Pin|Authorization|Cookie|Session)[A-Za-z_-]*"?[[:space:]]*[=:][[:space:]]*)[^]};,"[:space:]]+/\1***/Ig'
}

# excerpt [n]: the first n lines (default 40) of stdin, colour stripped and redacted.
excerpt() { head -n "${1:-40}" | strip_ansi | redact; }

# changed_files <dir> <base> <ext-regex>: files changed on this branch since <base>
# (committed, staged, unstaged and untracked), existing, relative to <dir>.
# Example: changed_files "$dir" main '\.dart$'
changed_files() {
  local dir=$1 base=$2 re=$3 mb
  git -C "$dir" rev-parse --verify --quiet "$base^{commit}" >/dev/null \
    || { info "unknown base ref '$base' in $dir"; return 1; }
  mb=$(git -C "$dir" merge-base "$base" HEAD 2>/dev/null) || mb=$base
  {
    git -C "$dir" diff --name-only --diff-filter=ACMR "$mb" -- 2>/dev/null
    git -C "$dir" ls-files --others --exclude-standard 2>/dev/null
  } | grep -E "$re" | sort -u | while IFS= read -r f; do
    [[ -f "$dir/$f" ]] && printf '%s\n' "$f"
  done
}

# version_ge A B: true when dotted version A >= B.
version_ge() { [[ "$(printf '%s\n%s\n' "$1" "$2" | sort -t. -k1,1n -k2,2n -k3,3n | head -1)" == "$2" ]]; }

# base_tree <key> <dir> <ref>: a detached, throwaway worktree of <ref> for baseline
# comparisons, outside the shared checkout. Prints its path; remove with drop_base_tree.
base_tree() {
  local key=$1 dir=$2 ref=$3 sha wt
  sha=$(git -C "$dir" rev-parse --verify --quiet "$ref^{commit}") || die "[$key] unknown ref '$ref'"
  wt="$TMP_ROOT/$WS_NAME-base/$key-${sha:0:10}"
  if [[ ! -d "$wt" ]]; then
    mkdir -p "$(dirname "$wt")"
    git -C "$dir" worktree add -q --detach "$wt" "$sha" >&2 || die "[$key] could not create base worktree at $wt"
  fi
  printf '%s\n' "$wt"
}

drop_base_tree() {
  local dir=$1 wt=$2
  git -C "$dir" worktree remove --force "$wt" >/dev/null 2>&1 || rm -rf "$wt"
  git -C "$dir" worktree prune >/dev/null 2>&1 || true
}
