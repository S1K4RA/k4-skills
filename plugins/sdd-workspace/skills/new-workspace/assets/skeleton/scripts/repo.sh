#!/usr/bin/env bash
# Build, test, lint and set up one code repo, by its key in workspace.json.
#   scripts/repo.sh <key> <command> [args...] [--in <worktree|path>] [-v|--verbose] [--base <ref>]
#   scripts/repo.sh <key> help        the commands this repo's stack offers
#   scripts/repo.sh <key> setup       fetch dependencies (run once per worktree)
#   scripts/repo.sh <key> gates       the checks scripts/verify.sh runs for this repo, one per line
#   scripts/repo.sh <key> doctor      check this machine's toolchain for the repo (reports only)
# scripts/<key>.sh is a shortcut for scripts/repo.sh <key>.
# The commands come from the stack library scripts/lib/stack-<kind>.sh, picked by repos.<key>.kind
# (dotnet, flutter, node, laravel, go; anything else is generic, which runs the build, test, lint and
# install commands written in workspace.json).
# --in     run in a worktree (a name under <repo>/.worktrees/, or a path) instead of the main checkout
# --base   the ref "changed files" are compared with (default: repos.<key>.base_branch)
# Arguments after -- go to the underlying tool unchanged.
# Prints a one-line summary ("<command> ok: ..." or "<command> FAILED: ...") and "log: <path>";
# the full output is in the log. Exit 0 pass, 1 fail, 2 usage error or repo not configured.
set -uo pipefail

usage() { awk 'NR > 1 && /^#/ { sub(/^# ?/, ""); print; next } NR > 1 { exit }' "$0"; }
usage_err() { [[ -n "${1:-}" ]] && printf 'repo.sh: %s\n\n' "$1" >&2; usage >&2; exit 2; }

case "${1:-}" in ''|help|-h|--help) usage; exit 0 ;; esac

. "$(dirname "$0")/lib/common.sh"

KEY=$1; shift
is_repo_key "$KEY" || usage_err "unknown repo key '$KEY' (workspace.json has: $(repo_keys | paste -sd' ' -))"
KIND=$(repo_kind "$KEY")

# step <name> <cmd...>: run in $DIR with the output in a log; print one summary line, an excerpt
# on failure, and the log path. Returns the command's exit code.
step() {
  local name=$1 log rc; shift
  log=$(new_log "$KEY-$name")
  SECONDS=0
  (cd "$DIR" && run_logged "$log" "$@"); rc=$?
  if ((rc == 0)); then echo "$name ok: ${SECONDS}s"
  else
    echo "$name FAILED: exit $rc after ${SECONDS}s"
    tail -n 30 "$log" | excerpt 30
  fi
  echo "log: $log"
  return "$rc"
}

# ws_command <field> [args...]: run the command written in workspace.json (repos.<key>.<field>)
# through bash, with any extra arguments appended. Returns 3 when the field is not set.
ws_command() {
  local field=$1 c; shift
  c=$(repo_field "$KEY" "$field")
  [[ -n "$c" ]] || return 3
  step "$field" bash -c "$c \"\$@\"" _ ${@+"$@"}
}

# need <tool> <install hint>
need() { has "$1" || die "[$KEY] $1 not found ($2)"; }

# Doctor output: ok / warn / FAIL lines, with a "fix:" hint on warn and FAIL.
fails=0
ok()   { printf '  ok    %s\n' "$1"; }
warn() { printf '  warn  %s\n' "$1"; [[ -n "${2:-}" ]] && printf '        fix: %s\n' "$2"; return 0; }
bad()  { printf '  FAIL  %s\n' "$1"; [[ -n "${2:-}" ]] && printf '        fix: %s\n' "$2"; fails=$((fails + 1)); }

. "$HUB/scripts/lib/stack-$KIND.sh"

cmd=""; IN=""; BASE=""; ARGS=()
while [[ $# -gt 0 ]]; do
  case $1 in
    --in) [[ -n "${2:-}" ]] || usage_err "--in needs a worktree name or path"; IN=$2; shift 2 ;;
    --in=*) IN=${1#*=}; [[ -n "$IN" ]] || usage_err "--in needs a worktree name or path"; shift ;;
    --base) [[ -n "${2:-}" ]] || usage_err "--base needs a ref"; BASE=$2; shift 2 ;;
    --base=*) BASE=${1#*=}; [[ -n "$BASE" ]] || usage_err "--base needs a ref"; shift ;;
    -v|--verbose) export WS_VERBOSE=1; shift ;;
    --) shift; while [[ $# -gt 0 ]]; do ARGS+=("$1"); shift; done ;;
    *) if [[ -z "$cmd" ]]; then cmd=$1; else ARGS+=("$1"); fi; shift ;;
  esac
done

case "$cmd" in
  "") usage_err "no command given (scripts/repo.sh $KEY help)" ;;
  help|-h|--help)
    usage
    printf '\n[%s] stack: %s. Commands:\n' "$KEY" "$KIND"
    stack_usage
    exit 0 ;;
  gates) stack_gates; exit 0 ;;
esac

if repo_absent "$KEY"; then
  echo "$(absent_note "$KEY" | sed 's/; skipped$//'): nothing to $cmd"
  exit 2
fi
DIR=$(resolve_dir "$KEY" "$IN") || exit 1
BASE=${BASE:-$(base_branch "$KEY")}

case "$cmd" in
  doctor)
    stack_doctor
    ((fails == 0)); exit $? ;;
esac

fn="cmd_$(printf '%s' "$cmd" | tr '-' '_')"
case " setup $STACK_COMMANDS " in
  *" $cmd "*) ;;
  *) usage_err "[$KEY] unknown command '$cmd' for a $KIND repo (commands: setup $STACK_COMMANDS gates doctor)" ;;
esac
"$fn"
