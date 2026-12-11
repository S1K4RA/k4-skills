#!/usr/bin/env bash
# Run the gates of the code repos in parallel through scripts/repo.sh; print one table.
#   scripts/verify.sh [<key>...] [--in <worktree|path>] [--change <name>] [--md]
# Repos: the ones named; else the [<key>] tags in openspec/changes/<name>/tasks.md (archive/ too)
# when --change is given; else every repo in workspace.json.
# Gates: whatever each repo's stack lists (scripts/repo.sh <key> gates), for example
#   go       vet, test, build            dotnet   build, test
#   flutter  format, analyze, test       node     lint, test
#   laravel  lint, test (Unit suite)     generic  the lint, test and build commands in workspace.json
# --in     run every repo in that worktree (see scripts/worktree.sh) instead of the main checkout
# --md     print the table as markdown for the change's verify.md; everything else goes to stderr
# Prints repo | branch@sha | gate | result | detail, then the output of each failed gate and
# "log: <folder>" (one .out per gate, each naming its full log). Progress goes to stderr.
# Exit 0 iff every gate passes, 1 if any fails, 2 usage error, 130 interrupted.
set -uo pipefail

usage() { awk 'NR > 1 && /^#/ { sub(/^# ?/, ""); print; next } NR > 1 { exit }' "$0"; }
usage_err() { [[ -n "${1:-}" ]] && printf 'verify.sh: %s\n\n' "$1" >&2; usage >&2; exit 2; }

case "${1:-}" in help|-h|--help) usage; exit 0 ;; esac

. "$(dirname "$0")/lib/common.sh"
# Read-only git calls must not take index.lock in checkouts other sessions share (jobs inherit it).
export GIT_OPTIONAL_LOCKS=0

SCRIPTS="$HUB/scripts"
SELF="$SCRIPTS/$(basename "$0")"
KEYS=$(repo_keys | paste -sd' ' -)

# ---- one repo's gates (runs in its own process group: verify.sh __job <repo> <run-dir> <in> <parent>)

# detail_of <out>: the gate's summary line ("<command> ok: ..." or "<command> FAILED: ...") without
# its prefix, else the first plain line, trimmed.
detail_of() {
  local out=$1 line
  line=$(grep -E '^[a-z][a-z-]* (ok|FAILED|skipped)' "$out" 2>/dev/null | head -2)
  [[ -n "$line" ]] || line=$(grep -vE '^(log:|warn:|note:|[[:space:]]|$)' "$out" 2>/dev/null | head -1)
  [[ -n "$line" ]] || line="(no output)"
  printf '%s\n' "$line" | sed -E 's/^[a-z][a-z-]* (ok|FAILED|skipped):? ?//' | tr '\t' ' ' | tr -s ' ' \
    | awk 'NR > 1 { printf "; " } { printf "%s", $0 } END { print "" }' | cut -c1-160
}

# gate <name> <repo.sh args...>: run one command of the repo's stack, record a row.
gate() {
  local name=$1 out rc res; shift
  out="$RUN/$REPO-$name.out"
  bash "$SCRIPTS/repo.sh" "$REPO" "$@" ${IN:+--in "$IN"} >"$out" 2>&1; rc=$?
  if ((rc == 0)); then
    if grep -qE "^[a-z][a-z-]* skipped" "$out"; then res=skip; else res=pass; fi
  else res=FAIL; fi
  printf '%s\t%s\t%s\t%s\t%s\n' "$REPO" "$name" "$res" "$rc" "$(detail_of "$out")" >>"$ROWS"
  return "$rc"
}

if [[ "${1:-}" == __job ]]; then
  REPO=$2 RUN=$3 IN=${4:-} PARENT=${5:-}
  ROWS="$RUN/$REPO.rows" WATCH=''
  # If verify.sh dies without stopping us (SIGKILL, lost terminal), stop this whole job group.
  if [[ -n "$PARENT" ]]; then
    ( while kill -0 "$PARENT" 2>/dev/null; do sleep 2; done; kill -TERM -- "-$$" 2>/dev/null ) </dev/null >/dev/null 2>&1 &
    WATCH=$!
  fi
  trap '[[ -n "$WATCH" ]] && kill "$WATCH" 2>/dev/null' EXIT
  trap 'exit 143' TERM
  : >"$ROWS"
  SECONDS=0
  n=0
  while IFS=$'\t' read -r gname gargs; do
    [[ -n "$gname" ]] || continue
    n=$((n + 1))
    # The gate's arguments are plain words from the stack library (no quoting needed).
    # shellcheck disable=SC2086
    gate "$gname" $gargs </dev/null
  done < <(bash "$SCRIPTS/repo.sh" "$REPO" gates)
  ((n > 0)) || printf '%s\t-\tskip\t-\t%s\n' "$REPO" "no gates: set build/test/lint commands for this repo in workspace.json" >>"$ROWS"
  printf '%s\n' "$SECONDS" >"$RUN/$REPO.done"
  exit 0
fi

# ---- main ------------------------------------------------------------------

IN='' CHANGE='' MD=0 REPOS=()
ARGV_TEXT="$*"
while (($#)); do
  case $1 in
    --in) [[ $# -ge 2 && -n "$2" ]] || usage_err "--in needs a worktree name or path"; IN=$2; shift 2 ;;
    --in=*) IN=${1#*=}; shift ;;
    --change) [[ $# -ge 2 && -n "$2" ]] || usage_err "--change needs a change name"; CHANGE=$2; shift 2 ;;
    --change=*) CHANGE=${1#*=}; shift ;;
    --md) MD=1; shift ;;
    -*) usage_err "unknown option '$1'" ;;
    *) is_repo_key "$1" || usage_err "unknown repo key '$1' (workspace.json has: $KEYS)"
       case " ${REPOS[*]+${REPOS[*]}} " in *" $1 "*) ;; *) REPOS+=("$1") ;; esac; shift ;;
  esac
done

# change_tasks <name>: tasks.md of an open or archived change.
change_tasks() {
  local f
  for f in "$HUB/openspec/changes/$1/tasks.md" "$HUB/openspec/changes/archive/$1/tasks.md"; do
    [[ -f "$f" ]] && { printf '%s\n' "$f"; return 0; }
  done
  return 1
}

if [[ -n "$CHANGE" ]]; then
  CHANGE=${CHANGE%/}; CHANGE=${CHANGE##*/}
  TASKS=$(change_tasks "$CHANGE") || usage_err "no openspec/changes/$CHANGE/tasks.md (or under archive/)"
  if ((${#REPOS[@]} == 0)); then
    # The first [<key>] tag of each task line, e.g. "- [ ] 2.6 [api] text".
    tags=$(sed -nE 's/^[[:space:]]*- \[[ xX]\][^[]*\[([a-z][a-z0-9]*)\].*/\1/p' "$TASKS" | sort -u)
    for k in $KEYS; do grep -qx "$k" <<<"$tags" && REPOS+=("$k"); done
    ((${#REPOS[@]})) || info "verify.sh: no repo tags in $TASKS; verifying every repo"
  fi
fi
# shellcheck disable=SC2206
((${#REPOS[@]})) || REPOS=($KEYS)

# An optional repo this machine has not set up is skipped, never failed.
kept=()
for r in "${REPOS[@]}"; do
  if repo_absent "$r"; then info "verify.sh: $(absent_note "$r")"; else kept+=("$r"); fi
done
((${#kept[@]})) || usage_err "nothing to verify: no named repo is configured on this machine"
REPOS=("${kept[@]}")

# Resolve every folder first, so a missing or wrong worktree is a clear usage error, not a red row.
DIRS=() REFS=() missing='' foreign=''
for r in "${REPOS[@]}"; do
  d=$( (resolve_dir "$r" "$IN") 2>/dev/null ) || { missing="$missing $r"; DIRS+=(''); REFS+=(''); continue; }
  if [[ -n "$IN" ]]; then
    c=$(git_common "$d")
    [[ -n "$c" && "$c" == "$(git_common "$(repo_path "$r")")" ]] \
      || { foreign="$foreign"$'\n'"  [$r] $d is not a checkout of $r"; DIRS+=(''); REFS+=(''); continue; }
  fi
  b=$(git -C "$d" branch --show-current 2>/dev/null); [[ -n "$b" ]] || b=detached
  s=$(git -C "$d" rev-parse --short HEAD 2>/dev/null) || s='?'
  # Uncommitted changes (untracked files too) are part of what gets verified; say so.
  [[ -n "$(git -C "$d" status --porcelain 2>/dev/null | head -1)" ]] && s="$s+dirty"
  DIRS+=("$d"); REFS+=("$b@$s")
done
if [[ -n "$missing" ]]; then
  printf "verify.sh: no folder for%s with --in '%s' (create it with scripts/worktree.sh new, or name the repos to verify)\n" "$missing" "$IN" >&2
fi
if [[ -n "$foreign" ]]; then
  printf "verify.sh: --in '%s' is not the right repo for:%s\n(name only the repos that folder belongs to, or use a worktree name)\n" "$IN" "$foreign" >&2
fi
[[ -z "$missing$foreign" ]] || exit 2

RUN="$LOG_DIR/verify-$(date +%Y%m%d-%H%M%S)-$$"
mkdir -p "$RUN" 2>/dev/null && [[ -w "$RUN" ]] || die "verify.sh: cannot create the log folder $RUN (check WS_LOG_DIR/TMPDIR)"
OUT=1; ((MD)) && OUT=2   # where excerpts and the log line go
PIDS=() DONE=()

# stop_jobs: TERM the group of every job not yet reaped (a finished job's group or pid may
# belong to someone else by now), then wait for them.
stop_jobs() {
  local i
  for i in ${PIDS[@]+"${!PIDS[@]}"}; do
    ((${DONE[i]:-0})) && continue
    kill -TERM -- "-${PIDS[$i]}" 2>/dev/null || kill -TERM "${PIDS[$i]}" 2>/dev/null
  done
  for i in ${PIDS[@]+"${!PIDS[@]}"}; do ((${DONE[i]:-0})) || wait "${PIDS[$i]}" 2>/dev/null; done
}
trap 'info "verify.sh: interrupted; stopping the repo jobs"; stop_jobs; info "log: $RUN"; exit 130' INT TERM HUP QUIT

T0=$SECONDS
for i in "${!REPOS[@]}"; do
  r=${REPOS[$i]}
  # Own process group per repo job, so an interrupt can stop the build and test children too.
  perl -e 'setpgrp(0, 0); exec @ARGV or die "exec: $!\n"' /bin/bash "$SELF" __job "$r" "$RUN" "$IN" "$$" \
    </dev/null >"$RUN/$r.job" 2>&1 &
  PIDS+=($!)
  info "[$r] ${REFS[$i]} in ${DIRS[$i]}: $(bash "$SCRIPTS/repo.sh" "$r" gates | cut -f2 | paste -sd',' - | sed 's/,/, /g')"
done

# Report each repo as it finishes (bash 3.2 has no wait -n).
left=${#REPOS[@]}
for i in "${!REPOS[@]}"; do DONE+=(0); done
while ((left > 0)); do
  for i in "${!REPOS[@]}"; do
    ((DONE[i])) && continue
    r=${REPOS[$i]}
    if [[ -f "$RUN/$r.done" ]] || ! kill -0 "${PIDS[$i]}" 2>/dev/null; then
      wait "${PIDS[$i]}" 2>/dev/null
      DONE[i]=1; left=$((left - 1))
      if [[ -f "$RUN/$r.done" ]]; then
        info "[$r] done in $(cat "$RUN/$r.done")s: $(awk -F'\t' '{ n[$3]++ } END { printf "%d pass, %d FAIL, %d skip", n["pass"], n["FAIL"], n["skip"] }' "$RUN/$r.rows")"
      else
        info "[$r] job ended without finishing (see $RUN/$r.job)"
      fi
    fi
  done
  ((left > 0)) && sleep 1
done
trap - INT TERM HUP QUIT

# ---- table -------------------------------------------------------------------

TABLE="$RUN/table.tsv"
: >"$TABLE" || die "verify.sh: cannot write $TABLE"
for i in "${!REPOS[@]}"; do
  r=${REPOS[$i]}
  if [[ -f "$RUN/$r.done" && -s "$RUN/$r.rows" ]]; then
    awk -F'\t' -v OFS='\t' -v ref="${REFS[$i]}" '{ print $1, ref, $2, $3, $5 }' "$RUN/$r.rows" >>"$TABLE"
  else
    printf '%s\t%s\t%s\t%s\t%s\n' "$r" "${REFS[$i]}" "-" FAIL "job did not finish: see $RUN/$r.job" >>"$TABLE"
  fi
done

if ((MD)); then
  printf 'Verified with `scripts/verify.sh%s` on %s (%ss).\n\n' "${ARGV_TEXT:+ $ARGV_TEXT}" "$(date '+%Y-%m-%d %H:%M')" $((SECONDS - T0))
  printf '| repo | branch@sha | gate | result | detail |\n|---|---|---|---|---|\n'
  awk -F'\t' '{ for (i = 1; i <= NF; i++) gsub(/\|/, "\\|", $i)
    printf "| %s | `%s` | %s | %s | %s |\n", $1, $2, $3, ($4 == "FAIL" ? "**FAIL**" : $4), $5 }' "$TABLE"
else
  awk -F'\t' '
    { for (i = 1; i <= NF; i++) { c[NR, i] = $i; if (length($i) > w[i]) w[i] = length($i) } n = NR }
    END {
      h[1] = "repo"; h[2] = "branch@sha"; h[3] = "gate"; h[4] = "result"; h[5] = "detail"
      for (i = 1; i <= 4; i++) if (length(h[i]) > w[i]) w[i] = length(h[i])
      fmt = "%-" w[1] "s | %-" w[2] "s | %-" w[3] "s | %-" w[4] "s | %s\n"
      printf fmt, h[1], h[2], h[3], h[4], h[5]
      for (r = 1; r <= n; r++) printf fmt, c[r, 1], c[r, 2], c[r, 3], c[r, 4], c[r, 5]
    }' "$TABLE"
fi

{
  # Output of every failed gate (the repo commands already keep it short and redacted).
  awk -F'\t' '$4 == "FAIL" && $3 != "-" { print $1 "\t" $3 }' "$TABLE" | while IFS=$'\t' read -r r g; do
    printf '\n--- %s %s\n' "$r" "$g"
    grep -vE '^[[:space:]]*$|^(note|warn):' "$RUN/$r-$g.out" | head -n 40 | redact
  done
  # Notes worth seeing even on a pass, with the indented lines that follow a note.
  for r in "${REPOS[@]}"; do
    for f in "$RUN/$r"-*.out; do
      [[ -f "$f" ]] || continue
      awk -v r="$r" '/^(note|warn):/ { p = 1 } p && /^(note|warn):|^  / { print "[" r "] " $0; next } { p = 0 }' "$f"
    done
  done | awk '!seen[$0]++ { if (++n == 1) print ""; print }'
  echo "log: $RUN"
} >&"$OUT"

# A missing or unreadable table (grep exit 2) is a failure, never a pass.
grep -q $'\tFAIL\t' "$TABLE"
case $? in 1) exit 0 ;; *) exit 1 ;; esac
