#!/usr/bin/env bash
# One line per code repo in workspace.json, and the hub: branch, uncommitted files, ahead/behind its upstream,
# local base branch vs origin/<base>, extra worktrees, and any merge/rebase in progress.
#   scripts/status.sh              # read-only; ahead/behind is as of the last fetch
#   scripts/status.sh --unpushed   # also list unpushed commits (@{u}..HEAD, or origin/<base>..HEAD)
#   scripts/status.sh --fetch      # git fetch each repo first (with_timeout, failures are not fatal)
# Columns: upstream "+A -B" = A commits ahead, B behind; base "<base> +A -B" = local <base> vs origin/<base>.
# An optional repo with no folder in workspace.local.json is left out with a one-line note.
set -uo pipefail
. "$(dirname "$0")/lib/common.sh"

FETCH_TIMEOUT="${WS_FETCH_TIMEOUT:-30}"
REPOS="$(repo_keys | paste -sd' ' -) hub"

usage() { sed -n '2,/^set /{/^set /d;s/^# \{0,1\}//;p;}' "$0"; }

fetch=0; unpushed=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --fetch) fetch=1 ;;
    --unpushed) unpushed=1 ;;
    -h|--help|help) usage; exit 0 ;;
    *) echo "unknown option: $1" >&2; usage >&2; exit 2 ;;
  esac
  shift
done

# repo_dir <key>: main checkout (the hub's main worktree for "hub", even when run from a hub worktree).
repo_dir() {
  if [[ "$1" == hub ]]; then
    git -C "$HUB" worktree list --porcelain 2>/dev/null | sed -n '1s/^worktree //p'
  else
    repo_path "$1" 2>/dev/null
  fi
}

g() { git -C "$dir" --no-optional-locks "$@"; }

# counts <left>...<right> as "+A -B" (A only in left, B only in right)
counts() {
  local c
  c=$(g rev-list --left-right --count "$1...$2" 2>/dev/null) || { echo "?"; return; }
  set -- $c
  printf '+%s -%s\n' "$1" "$2"
}

upstream_of() { g rev-parse --abbrev-ref --symbolic-full-name '@{u}' 2>/dev/null; }

# gone_upstream <branch>: "<remote>/<branch>" when an upstream is configured but does not resolve
# (deleted on the remote, then pruned). Call only after upstream_of failed.
gone_upstream() {
  local m r
  [[ -n "$1" && "$1" != "("* ]] || return 1
  m=$(g config "branch.$1.merge") || return 1
  r=$(g config "branch.$1.remote") || r=origin
  printf '%s/%s\n' "$r" "${m#refs/heads/}"
}


state_of() {
  local gd s=""
  gd=$(g rev-parse --absolute-git-dir 2>/dev/null) || { echo "?"; return; }
  [[ -f "$gd/MERGE_HEAD" ]] && s="${s}MERGING,"
  [[ -d "$gd/rebase-merge" || -d "$gd/rebase-apply" ]] && s="${s}REBASING,"
  [[ -f "$gd/CHERRY_PICK_HEAD" ]] && s="${s}CHERRY-PICKING,"
  [[ -f "$gd/REVERT_HEAD" ]] && s="${s}REVERTING,"
  [[ -f "$gd/BISECT_LOG" ]] && s="${s}BISECTING,"
  s=${s%,}
  echo "${s:--}"
}

do_fetch() {
  local key dir log pids="" p rc
  log=$(new_log status-fetch)
  for key in $REPOS; do
    dir=$(repo_dir "$key") || continue
    [[ -n "$dir" ]] || continue
    (
      printf '== %s %s\n' "$key" "$dir"
      GIT_TERMINAL_PROMPT=0 GIT_SSH_COMMAND="${GIT_SSH_COMMAND:-ssh -o ConnectTimeout=10 -o BatchMode=yes}" \
        with_timeout "$FETCH_TIMEOUT" git -C "$dir" -c http.lowSpeedLimit=1000 -c http.lowSpeedTime=10 \
        fetch --quiet origin
      rc=$?
      printf '== %s exit %s\n' "$key" "$rc"
      exit "$rc"
    ) >"$log.$key" 2>&1 &
    pids="$pids $key:$!"
  done
  local summary=""
  for p in $pids; do
    key=${p%%:*}
    wait "${p#*:}"; rc=$?
    case $rc in
      0) summary="$summary $key ok," ;;
      142) summary="$summary $key timed out after ${FETCH_TIMEOUT}s," ;;
      *) summary="$summary $key failed (exit $rc)," ;;
    esac
    cat "$log.$key" >>"$log"; rm -f "$log.$key"
  done
  printf 'fetch:%s\n' "${summary%,}"
  case "$summary" in *failed*|*timed*) grep -v -e '^== ' -e 'Alarm clock' "$log" | strip_ansi | redact | head -10 | sed 's/^/  /' ;; esac
  printf 'log: %s\n\n' "$log"
}

[[ $fetch == 1 ]] && do_fetch

lines="repo	folder	branch	dirty	upstream	base	worktrees	state"
absent=""
for key in $REPOS; do
  if repo_absent "$key"; then absent="$absent$(absent_note "$key")"$'\n'; continue; fi
  dir=$(repo_dir "$key")
  if [[ -z "$dir" || ! -d "$dir" ]]; then
    lines="$lines
$key	(missing)	-	-	-	-	-	-"
    continue
  fi
  branch=$(g symbolic-ref --short -q HEAD) || branch="(detached $(g rev-parse --short HEAD 2>/dev/null))"
  dirty=$(g status --porcelain 2>/dev/null | wc -l | tr -d ' ')
  if up=$(upstream_of); then upc="$(counts HEAD "$up") $up"
  elif gone=$(gone_upstream "$branch"); then upc="gone ($gone)"
  elif [[ "$branch" != "("* ]] && g rev-parse -q --verify "refs/remotes/origin/$branch" >/dev/null; then
    upc="$(counts HEAD "origin/$branch") origin/$branch"
  else upc="no-upstream"; fi
  base=$(base_branch "$key")
  if ! g rev-parse -q --verify "refs/heads/$base" >/dev/null; then basec="$base:no-local"
  elif ! g rev-parse -q --verify "refs/remotes/origin/$base" >/dev/null; then basec="$base:no-origin"
  else basec="$base $(counts "refs/heads/$base" "refs/remotes/origin/$base")"; fi
  wts=$(g worktree list --porcelain 2>/dev/null | grep -c '^worktree ')
  lines="$lines
$key	$(basename "$dir")	$branch	$dirty	$upc	$basec	$((wts - 1))	$(state_of)"
done
printf '%s\n' "$lines" | column -t -s "$(printf '\t')"
printf '%s' "$absent"
[[ $fetch == 1 ]] || echo "(ahead/behind as of the last fetch; --fetch to refresh)"

[[ $unpushed == 1 ]] || exit 0
echo
for key in $REPOS; do
  dir=$(repo_dir "$key")
  [[ -n "$dir" && -d "$dir" ]] || continue
  if up=$(upstream_of); then range="$up..HEAD"; label="vs $up"
  else
    base=$(base_branch "$key")
    note="no upstream"
    gone=$(gone_upstream "$(g symbolic-ref --short -q HEAD)") && note="upstream $gone is gone"
    if g rev-parse -q --verify "refs/remotes/origin/$base" >/dev/null; then
      range="origin/$base..HEAD"; label="vs origin/$base ($note)"
    else echo "$key: $note and no origin/$base"; continue; fi
  fi
  n=$(g rev-list --count "$range" 2>/dev/null || echo 0)
  if [[ "$n" == 0 ]]; then echo "$key: nothing unpushed $label"; continue; fi
  echo "$key: $n unpushed $label"
  g log --oneline --no-decorate -n 20 "$range" | sed 's/^/  /'
  [[ "$n" -gt 20 ]] && echo "  ... $((n - 20)) more"
done
exit 0
