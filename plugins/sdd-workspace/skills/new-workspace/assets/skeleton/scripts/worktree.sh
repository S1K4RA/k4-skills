#!/usr/bin/env bash
# Topic worktrees across the code repos and the hub (repos: every key in workspace.json, and hub).
#   scripts/worktree.sh new  <topic> <repo...> [--base <ref>] [--branch <name>] [--no-setup]
#   scripts/worktree.sh list
#   scripts/worktree.sh rm   <topic> <repo...> [--force] [--keep-branch]
# new: <repo>/.worktrees/<topic> on a new branch feat/<topic> (or --branch) from the repo's base
#   branch (or --base), with no upstream, so a push never targets the base. An existing branch is
#   checked out as is. Adds .worktrees/ and .superpowers/ to the repo's info/exclude. Setup, unless
#   --no-setup: scripts/repo.sh <key> setup (the repo's stack decides what that does: pub get, npm ci,
#   composer install, go mod download, dotnet restore, or the repo's "install" command); a hub worktree
#   gets a copy of workspace.local.json and .claude/settings.local.json (permission rules only).
#   Secret files (config.*.json, .env*) are never copied.
#   An optional repo with no folder in workspace.local.json is skipped with a one-line note.
# list: every extra worktree per repo, with branch, uncommitted files and ahead/behind its base.
# rm: refuses a worktree with uncommitted, untracked or ignored files (ignored build output such as
#   build/, .dart_tool/, node_modules/, vendor/, bin/, obj/ excepted) unless --force (which discards them),
#   then deletes the branch with git branch -d: an unmerged branch is kept and reported.
#   --keep-branch keeps it anyway.
set -uo pipefail
. "$(dirname "$0")/lib/common.sh"

SCRIPTS="$(cd "$(dirname "$0")" && pwd)"
ALL_REPOS="$(repo_keys | paste -sd' ' -) hub"
# Every base and release branch in workspace.json: rm never deletes one of these.
PROTECTED=$(jq -r '[.repos[] | .base_branch, .release_branch] + [.hub.base_branch] | map(select(. != null)) | unique | join(" ")' "$WS")

usage() { sed -n '2,/^set /{/^set /d;s/^# \{0,1\}//;p;}' "$0"; }
usage_err() { [[ -n "${1:-}" ]] && echo "$1" >&2; sed -n '2,5s/^# \{0,1\}//p' "$0" >&2; echo "(scripts/worktree.sh --help for details)" >&2; exit 2; }

# main_dir <key>: the repo's main checkout as git spells it (symlinks resolved, no trailing slash),
# so it compares equal to the paths in `git worktree list`. For the hub: its main worktree, even
# from a hub worktree.
main_dir() {
  local p=$HUB
  [[ "$1" == hub ]] || p=$(repo_path "$1") || return 1
  git -C "$p" worktree list --porcelain 2>/dev/null | sed -n '1s/^worktree //p'
}

# wt_branch <main> <path>: the branch git records for that worktree ("" when detached), read from
# `git worktree list` so it works when the folder is gone. Fails if <path> is not a worktree.
wt_branch() {
  git -C "$1" worktree list --porcelain 2>/dev/null | W="worktree $2" awk '
    $0 == ENVIRON["W"] { f = 1; next }
    f && /^branch refs\/heads\// { sub(/^branch refs\/heads\//, ""); b = $0 }
    f && $0 == "" { exit }
    END { if (!f) exit 1; print b }'
}

# Ignored entries that a build, setup or this script recreates; rm discards them without asking.
REGEN_RE='^!! ((.*/)?(build|\.dart_tool|\.fvm|\.gradle|ephemeral|node_modules|vendor|dist|coverage|bin|obj|Logs|Pods|\.symlinks)/|(.*/)?(\.DS_Store|\.flutter-plugins|\.flutter-plugins-dependencies|Generated\.xcconfig|flutter_export_environment\.sh|GeneratedPluginRegistrant\.[a-z]+|gradlew|gradlew\.bat|gradle-wrapper\.jar|local\.properties)|\.fvmrc|android/app/src/main/java/|workspace\.local\.json|\.claude/settings\.local\.json)$'

# keep_lines <wt>: what rm would lose: uncommitted, untracked and ignored entries ("!! "), minus
# REGEN_RE. Names only.
keep_lines() {
  # matching: an ignored path is listed as its pattern matched it (sub/build/, not a folded sub/).
  git -C "$1" --no-optional-locks status --porcelain --ignored=matching 2>/dev/null | grep -Ev "$REGEN_RE"
}

# ensure_exclude <main> <pattern>: append to info/exclude unless the exact line is there.
ensure_exclude() {
  local f
  f="$(git -C "$1" rev-parse --path-format=absolute --git-common-dir)/info/exclude" || return 1
  mkdir -p "$(dirname "$f")"
  grep -qxF "$2" "$f" 2>/dev/null && return 0
  [[ -s "$f" && -n "$(tail -c1 "$f")" ]] && printf '\n' >>"$f"
  printf '%s\n' "$2" >>"$f"
  echo "  added $2 to $f"
}

dirty_lines() { git -C "$1" --no-optional-locks status --porcelain 2>/dev/null; }

# ab <dir> <left> <right>: "+A -B" (A commits only in left, B only in right).
ab() {
  local c
  c=$(git -C "$1" rev-list --left-right --count "$2...$3" 2>/dev/null) || { echo "?"; return; }
  set -- $c
  printf '+%s -%s\n' "$1" "$2"
}

parse_repos() {
  local r seen=" "
  repos=""
  for r in "$@"; do
    case " $ALL_REPOS " in *" $r "*) ;; *) usage_err "unknown repo: $r (use: $ALL_REPOS)" ;; esac
    case "$seen" in *" $r "*) continue ;; esac
    seen="$seen$r "; repos="$repos $r"
  done
  [[ -n "$repos" ]] || usage_err "name at least one repo: $ALL_REPOS"
}

check_topic() {
  [[ "$1" =~ ^[A-Za-z0-9][A-Za-z0-9._-]*$ ]] || usage_err "bad topic '$1': use letters, digits, . _ -"
}

# ---------------------------------------------------------------- new
new_one() {
  local key=$1 main wt br base err sub ex log
  repo_absent "$key" && { absent_note "$key"; return 0; }
  main=$(main_dir "$key") && [[ -n "$main" ]] || { echo "[$key] FAILED: no main checkout"; return 1; }
  wt="$main/.worktrees/$topic"
  [[ -e "$wt" ]] && { echo "[$key] FAILED: $wt already exists"; return 1; }
  ex=$(ensure_exclude "$main" ".worktrees/" && ensure_exclude "$main" ".superpowers/") \
    || { printf "%s\n" "$ex"; echo "[$key] FAILED: could not update info/exclude"; return 1; }
  git -C "$main" check-ignore -q .worktrees/x \
    || { echo "[$key] FAILED: .worktrees/ is not ignored in $main"; return 1; }

  br=${opt_branch:-feat/$topic}
  git check-ref-format --branch "$br" >/dev/null 2>&1 || { echo "[$key] FAILED: bad branch name '$br'"; return 1; }
  if git -C "$main" show-ref --verify --quiet "refs/heads/$br"; then
    [[ -n "$opt_base" ]] && echo "[$key] note: branch $br exists, --base ignored"
    err=$(git -C "$main" worktree add -q "$wt" "$br" 2>&1) \
      || { echo "[$key] FAILED: git worktree add"; printf '%s\n' "$err" | redact | sed 's/^/  /'; return 1; }
    base=""
  else
    base=${opt_base:-$(base_branch "$key")}
    git -C "$main" rev-parse -q --verify "$base^{commit}" >/dev/null \
      || { echo "[$key] FAILED: unknown base '$base'"; return 1; }
    err=$(git -C "$main" worktree add -q --no-track -b "$br" "$wt" "$base" 2>&1) \
      || { echo "[$key] FAILED: git worktree add"; printf '%s\n' "$err" | redact | sed 's/^/  /'; return 1; }
    # Belt and braces: a new topic branch must never track the base (a bare push would go there).
    git -C "$wt" rev-parse -q --verify '@{u}' >/dev/null 2>&1 && git -C "$wt" branch -q --unset-upstream
  fi
  sub=$(git -C "$wt" log -1 --format='%h %s' 2>/dev/null)
  echo "[$key] created $wt"
  if [[ -n "$base" ]]; then echo "  branch $br from $base ($sub)"; else echo "  existing branch $br ($sub)"; fi
  [[ -n "$ex" ]] && printf "%s\n" "$ex"

  local rc=0
  case "$key" in
    hub)
      cp "$LOCAL" "$wt/workspace.local.json" && echo "  copied workspace.local.json" \
        || { echo "  FAILED to copy workspace.local.json"; rc=1; }
      # Gitignored, and the only place the secret deny rules and the git push ask rule live.
      if [[ -f "$main/.claude/settings.local.json" ]]; then
        mkdir -p "$wt/.claude" && cp "$main/.claude/settings.local.json" "$wt/.claude/" \
          && echo "  copied .claude/settings.local.json (secret denies, git push asks)" \
          || { echo "  FAILED to copy .claude/settings.local.json"; rc=1; }
      else
        echo "  note: $main has no .claude/settings.local.json; run scripts/setup.sh before a Claude session here"
      fi ;;
    *)
      echo "  note: gitignored secret and local config files (.env*, config.*.json, ...) are not copied"
      run_setup "$wt" "$key" || rc=1 ;;
  esac
  return $rc
}

# run_setup <wt> <key>: the stack's setup command, run in that worktree.
run_setup() {
  local wt=$1 k=$2 rc
  [[ $no_setup == 1 ]] && { echo "  setup skipped (--no-setup); later: scripts/repo.sh $k setup --in $topic"; return 0; }
  echo "  setup: scripts/repo.sh $k setup --in $topic"
  bash "$SCRIPTS/repo.sh" "$k" setup --in "$wt" 2>&1 | sed 's/^/    /'
  rc=${PIPESTATUS[0]}
  [[ $rc == 0 ]] || echo "  setup FAILED (exit $rc); the worktree is kept"
  return "$rc"
}

cmd_new() {
  local rc=0 key
  topic=""; opt_base=""; opt_branch=""; no_setup=0
  local pos=()
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --base) [[ $# -ge 2 ]] || usage_err "--base needs a ref"; opt_base=$2; shift ;;
      --branch) [[ $# -ge 2 ]] || usage_err "--branch needs a name"; opt_branch=$2; shift ;;
      --no-setup) no_setup=1 ;;
      -h|--help) usage; exit 0 ;;
      -*) usage_err "unknown option: $1" ;;
      *) pos+=("$1") ;;
    esac
    shift
  done
  [[ ${#pos[@]} -ge 2 ]] || usage_err "new needs <topic> <repo...>"
  topic=${pos[0]}; check_topic "$topic"
  parse_repos "${pos[@]:1}"
  for key in $repos; do new_one "$key" || rc=1; done
  return $rc
}

# ---------------------------------------------------------------- list
list_one() {
  local key=$1 main base line path="" br="" flags="" n=0
  main=$(main_dir "$key" 2>/dev/null) && [[ -n "$main" ]] || return 0
  base=$(base_branch "$key")
  { git -C "$main" worktree list --porcelain 2>/dev/null; echo; } | while IFS= read -r line; do
    case "$line" in
      "worktree "*) path=${line#worktree } ;;
      "branch "*) br=${line#branch refs/heads/} ;;
      detached) br="(detached)" ;;
      bare) br="(bare)" ;;
      locked*) flags="${flags}locked," ;;
      prunable*) flags="${flags}prunable," ;;
      "")
        if [[ -n "$path" ]]; then
          n=$((n + 1))
          [[ $n -gt 1 ]] && list_row "$key" "$main" "$base" "$path" "$br" "${flags%,}"
        fi
        path=""; br=""; flags="" ;;
    esac
  done
}

list_row() {
  local key=$1 main=$2 base=$3 path=$4 br=$5 flags=$6 show dirty vs
  show=$path
  case "$path" in "$main/"*) show=${path#"$main/"} ;; esac
  if [[ -d "$path" ]]; then
    dirty=$(dirty_lines "$path" | wc -l | tr -d ' ')
    [[ "$dirty" == 0 ]] && dirty=clean || dirty="$dirty dirty"
    vs="$(ab "$path" HEAD "$base") vs $base"
  else
    dirty="missing"; vs="-"
  fi
  printf '%s\t%s\t%s\t%s\t%s\t%s\n' "$key" "$show" "$br" "$dirty" "$vs" "${flags:--}"
}

cmd_list() {
  [[ $# -eq 0 ]] || { [[ "$1" == -h || "$1" == --help ]] && { usage; exit 0; }; usage_err "list takes no arguments"; }
  local rows key keys="" absent=""
  for key in $ALL_REPOS; do
    if repo_absent "$key"; then absent="$absent$(absent_note "$key")"$'\n'; else keys="$keys $key"; fi
  done
  rows=$(for key in $keys; do list_one "$key"; done)
  if [[ -z "$rows" ]]; then echo "no extra worktrees in${keys}"
  else { printf 'repo\tworktree\tbranch\tfiles\tcommits\tflags\n'; printf '%s\n' "$rows"; } | column -t -s "$(printf '\t')"; fi
  printf '%s' "$absent"
}

# ---------------------------------------------------------------- rm
rm_one() {
  local key=$1 main wt="" c br dirty n err out base
  repo_absent "$key" && { absent_note "$key"; return 0; }
  main=$(main_dir "$key") && [[ -n "$main" ]] || { echo "[$key] FAILED: no main checkout"; return 1; }
  for c in "$main/.worktrees/$topic" "$(dirname "$main")/$(basename "$main")-$topic"; do
    if br=$(wt_branch "$main" "$c"); then wt=$c; break; fi
  done
  [[ -n "$wt" ]] || { echo "[$key] FAILED: no worktree named '$topic' (see scripts/worktree.sh list)"; return 1; }

  dirty=""
  [[ -d "$wt" ]] && dirty=$(keep_lines "$wt")
  if [[ -n "$dirty" ]]; then
    n=$(printf '%s\n' "$dirty" | wc -l | tr -d ' ')
    if [[ $opt_force != 1 ]]; then
      echo "[$key] REFUSED: $n uncommitted, untracked or ignored (!!) file(s) in $wt (commit or move them, or --force to discard)"
      printf '%s\n' "$dirty" | head -10 | sed 's/^/  /'
      [[ $n -gt 10 ]] && echo "  ... $((n - 10)) more"
      return 1
    fi
    echo "[$key] --force: discarding $n uncommitted, untracked or ignored file(s)"
  fi

  if [[ ! -d "$wt" ]]; then err=$(git -C "$main" worktree prune 2>&1)
  elif [[ $opt_force == 1 ]]; then err=$(git -C "$main" worktree remove --force "$wt" 2>&1)
  else err=$(git -C "$main" worktree remove "$wt" 2>&1); fi
  [[ $? == 0 ]] || { echo "[$key] FAILED: git worktree remove $wt"; printf '%s\n' "$err" | redact | sed 's/^/  /'; return 1; }
  git -C "$main" worktree prune >/dev/null 2>&1
  rmdir "$main/.worktrees" 2>/dev/null || true
  out="[$key] removed $wt"

  base=$(base_branch "$key")
  if [[ -z "$br" ]]; then
    echo "$out (detached, no branch to delete)"
  elif [[ $opt_keep == 1 ]]; then
    echo "$out; kept branch $br (--keep-branch)"
  elif [[ " $base $PROTECTED main master dev develop development " == *" $br "* ]]; then
    echo "$out; kept branch $br (a base branch is never deleted)"
  elif err=$(git -C "$main" branch -d "$br" 2>&1); then
    echo "$out; deleted branch $br"
  else
    echo "$out; KEPT branch $br: git branch -d refused"
    printf '%s\n' "$err" | grep -v '^hint:' | redact | head -5 | sed 's/^/  /'
    echo "  (inspect it, then delete by hand with git -C $main branch -D $br if it is really unwanted)"
  fi
  return 0
}

cmd_rm() {
  local rc=0 key
  topic=""; opt_force=0; opt_keep=0
  local pos=()
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --force) opt_force=1 ;;
      --keep-branch) opt_keep=1 ;;
      -h|--help) usage; exit 0 ;;
      -*) usage_err "unknown option: $1" ;;
      *) pos+=("$1") ;;
    esac
    shift
  done
  [[ ${#pos[@]} -ge 2 ]] || usage_err "rm needs <topic> <repo...>"
  topic=${pos[0]}; check_topic "$topic"
  parse_repos "${pos[@]:1}"
  for key in $repos; do rm_one "$key" || rc=1; done
  return $rc
}

[[ $# -gt 0 ]] || { usage; exit 0; }
cmd=$1; shift
case "$cmd" in
  new) cmd_new "$@" ;;
  list|ls) cmd_list "$@" ;;
  rm|remove) cmd_rm "$@" ;;
  help|-h|--help) usage; exit 0 ;;
  *) usage_err "unknown command: $cmd" ;;
esac
