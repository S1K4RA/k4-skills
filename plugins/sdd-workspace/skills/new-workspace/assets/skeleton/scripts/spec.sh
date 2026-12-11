#!/usr/bin/env bash
# OpenSpec helpers for the hub's changes (openspec/changes/).
#   scripts/spec.sh validate [<change>|--all]     openspec validate; no arg = --all (changes + specs)
#   scripts/spec.sh progress [<change>]           tasks done/total per change and per repo tag
#   scripts/spec.sh tick <change> <task-id> [--note <text>] [--undo]
#                                                 check (or uncheck) one task in tasks.md (writes a tracked file)
#   scripts/spec.sh open <change> [<repo-key>|hub]
#                                                 list unchecked tasks, optionally one repo tag
# <change> is the folder name, or any unique part of it (e.g. qc-t01). progress and open
# also read archived changes. Task lines look like `- [ ] 2.6 [<repo-key>] text`; tick matches
# `- [ ] <id> ` at the start of a line and needs exactly one match. --note appends
# ` <text>` to the line; with --undo it strips that same text again.
# Options: --in <worktree-name|path> works on a hub worktree; -v|--verbose streams openspec output.
# Exit: 0 ok, 1 failure (invalid change, task not found, ...), 2 usage error.
set -uo pipefail

. "$(dirname "$0")/lib/common.sh"

usage() { sed -n '2,/^[^#]/{/^#/s/^# \{0,1\}//p;}' "$0"; }
usage_err() { printf 'spec.sh: %s\n\n' "$1" >&2; usage >&2; exit 2; }

ROOT=$HUB
# Tags a task line may carry, in display order: every repo key, then hub.
TAG_ORDER="$(repo_keys | paste -sd' ' -) hub"

# hub_dir <in>: the hub, or a hub worktree (a path, <hub>/.worktrees/<n> or ../<hub-folder>-<n>).
hub_dir() {
  local in=$1
  if [[ -d "$in" ]]; then (cd "$in" && pwd); return; fi
  if [[ -d "$HUB/.worktrees/$in" ]]; then printf '%s\n' "$HUB/.worktrees/$in"; return; fi
  if [[ -d "$(dirname "$HUB")/$(basename "$HUB")-$in" ]]; then
    printf '%s\n' "$(dirname "$HUB")/$(basename "$HUB")-$in"; return
  fi
  die "no folder or hub worktree named '$in' (looked in $HUB/.worktrees/ and next to $HUB)"
}

active_changes() {
  local d
  for d in "$ROOT"/openspec/changes/*/; do
    d=${d%/}; [[ "$(basename "$d")" == archive || ! -d "$d" ]] || basename "$d"
  done
}

# find_change <name> <allow-archive 0|1>: prints the change folder. Exact name first,
# then a unique substring among active (and, if allowed, archived) changes.
find_change() {
  local name=$1 arch=$2 base="$ROOT/openspec/changes" hits pre n
  [[ -n "$name" && "$name" != */* ]] || die "bad change name '$name'"
  if [[ "$name" != archive && -d "$base/$name" ]]; then printf '%s\n' "$base/$name"; return; fi
  if [[ "$arch" == 1 && -d "$base/archive/$name" ]]; then printf '%s\n' "$base/archive/$name"; return; fi
  # hits holds bare folder names; the path is prefixed in bash so '&', '|' or spaces in it are safe.
  hits=$(active_changes | grep -F -- "$name"); pre=$base
  if [[ -z "$hits" && "$arch" == 1 && -d "$base/archive" ]]; then
    hits=$(ls "$base/archive" | grep -F -- "$name"); pre=$base/archive
  fi
  n=$(printf '%s' "$hits" | grep -c .)
  if [[ "$n" == 1 ]]; then printf '%s/%s\n' "$pre" "$hits"; return; fi
  if [[ "$n" -gt 1 ]]; then
    die "'$name' matches $n changes: $(printf '%s\n' "$hits" | paste -sd' ' -)"
  fi
  die "no change '$name' in $base (active: $(active_changes | paste -sd' ' -))"
}

# parse_tasks <tasks.md>: one TSV row per checkbox line:
# lineno, done (0|1), id, tag (or "untagged"), section heading, the line itself.
parse_tasks() {
  awk '
    /^#+ / { sec = $0; sub(/^#+ +/, "", sec); next }
    /^[ \t]*- \[[ xX]\] / {
      line = $0; rest = $0; sub(/^[ \t]*- \[[ xX]\] /, "", rest)
      done = ($0 ~ /^[ \t]*- \[[xX]\]/) ? 1 : 0
      n = split(rest, w, " "); id = ""; tag = "untagged"
      if (n >= 1 && w[1] ~ /^[0-9][0-9.]*[0-9]$|^[0-9]$/) { id = w[1]; if (n >= 2 && w[2] ~ /^\[[a-z][a-z0-9]*\]$/) tag = substr(w[2], 2, length(w[2]) - 2) }
      else if (n >= 1 && w[1] ~ /^\[[a-z][a-z0-9]*\]$/) tag = substr(w[1], 2, length(w[1]) - 2)
      printf "%d\t%d\t%s\t%s\t%s\t%s\n", NR, done, id, tag, sec, line
    }' "$1"
}

# tally: reads parse_tasks rows, prints "<tag> <done> <total> <open ids>" per tag
# (the repo keys in workspace.json order, then hub; other tags; untagged last), then "ALL <done> <total>".
tally() {
  awk -F'\t' -v keys="$TAG_ORDER" '
    { t = $4; if (!(t in tot)) { order[++k] = t }; tot[t]++; all++
      if ($2 == 1) { dn[t]++; alld++ } else open[t] = open[t] " " ($3 == "" ? "L" $1 : $3) }
    END {
      np = split(keys, pref, " ")
      for (i = 1; i <= np; i++) { known[pref[i]] = 1; if (pref[i] in tot) emit(pref[i]) }
      for (i = 1; i <= k; i++) { t = order[i]; if (!(t in known) && t != "untagged") emit(t) }
      if ("untagged" in tot) emit("untagged")
      printf "ALL %d %d\n", alld, all
    }
    function emit(t) { printf "%s %d %d%s\n", t, dn[t], tot[t], open[t] }'
}

tasks_file() {
  local f="$1/tasks.md"
  [[ -f "$f" ]] || die "$(basename "$1") has no tasks.md"
  printf '%s\n' "$f"
}

cmd_validate() {
  local target=${1:-} args log rc dir errs
  has openspec || die "openspec is required (see README step 1)"
  if [[ -z "$target" || "$target" == --all ]]; then
    args=(--all)
  elif [[ -d "$ROOT/openspec/specs/$target" ]]; then
    args=("$target" --type spec)
  else
    dir=$(find_change "$target" 0) || exit 1
    args=("$(basename "$dir")" --type change)
  fi
  log=$(new_log spec-validate)
  (cd "$ROOT" && run_logged "$log" openspec validate "${args[@]}" --json --no-interactive)
  rc=$?
  if ! jq -e '.items' "$log" >/dev/null 2>&1; then
    printf 'validate FAILED (openspec exit %d)\n' "$rc"
    jq -r '.status[]?.message' "$log" 2>/dev/null | head -20 | redact
    jq -e . "$log" >/dev/null 2>&1 || tail -20 "$log" | strip_ansi | redact
    printf 'log: %s\n' "$log"; exit 1
  fi
  jq -r '"validate: \(.summary.totals.passed) passed, \(.summary.totals.failed) failed (\(.summary.totals.items) items)"' "$log"
  jq -r '.items[] |
    "  \(if .valid then "ok  " else "FAIL" end)  \(.type)/\(.id)" +
    ([.issues[] | select(.level == "WARNING")] | length | if . > 0 then "  (\(.) warning(s))" else "" end)' "$log"
  errs=$(jq -r '.items[] | .id as $id | .issues[] | select(.level != "WARNING")
    | "    \(.level) \($id): \(.path // "-"): \(.message)"' "$log" | head -40 | redact)
  [[ -n "$errs" ]] && printf '%s\n' "$errs"
  printf 'log: %s\n' "$log"
  [[ "$rc" == 0 ]] && jq -e '.summary.totals.failed == 0' "$log" >/dev/null
}

# progress_line <change-dir> <width>: "name  done/total  <key> d/t  <key> d/t ..."
progress_line() {
  local dir=$1 w=$2 name f t
  name=$(basename "$dir")
  if [[ ! -f "$dir/tasks.md" ]]; then printf '%-*s  no tasks.md\n' "$w" "$name"; return; fi
  t=$(parse_tasks "$dir/tasks.md" | tally)
  printf '%s\n' "$t" | awk -v name="$name" -v w="$w" '
    $1 == "ALL" { all = sprintf("%d/%d", $2, $3); full = ($2 == $3 && $3 > 0); next }
    { tags = tags sprintf("  %s %d/%d", $1, $2, $3) }
    END { printf "%-*s  %7s%s%s\n", w, name, all, (full ? "  done" : "     "), tags }'
}

cmd_progress() {
  local target=${1:-} dir f w=0 c t
  if [[ -n "$target" ]]; then
    dir=$(find_change "$target" 1) || exit 1
    f=$(tasks_file "$dir") || exit 1
    t=$(parse_tasks "$f" | tally)
    printf '%s\n' "$t" | awk -v name="$(basename "$dir")" '
      $1 == "ALL" { printf "%s: %d/%d done\n", name, $2, $3; next }
      { line = sprintf("  %-9s %3d/%-3d", $1, $2, $3)
        if (NF > 3) { line = line "  open:"; for (i = 4; i <= NF; i++) line = line " " $i }
        sub(/ +$/, "", line); rows[++n] = line }
      END { for (i = 1; i <= n; i++) print rows[i] }'
    return
  fi
  c=$(active_changes)
  [[ -n "$c" ]] || { echo "no active changes in $ROOT/openspec/changes"; return; }
  while IFS= read -r t; do [[ ${#t} -gt $w ]] && w=${#t}; done <<<"$c"
  while IFS= read -r t; do progress_line "$ROOT/openspec/changes/$t" "$w"; done <<<"$c"
}

cmd_open() {
  local target=$1 tag=${2:-} dir f rows
  dir=$(find_change "$target" 1) || exit 1
  f=$(tasks_file "$dir") || exit 1
  rows=$(parse_tasks "$f")
  printf '%s\n' "$rows" | awk -F'\t' -v tag="$tag" -v name="$(basename "$dir")" '
    $0 == "" { next }
    tag != "" && $4 != tag { next }
    { total++ }
    $2 == 1 { next }
    { if ($5 != sec) { sec = $5; printf "## %s\n", sec }
      line = $6; sub(/^[ \t]*- \[ \] /, "", line); printf "  %s\n", line; open++ }
    END { printf "%d open of %d in %s%s\n", open, total, name, (tag == "" ? "" : " tagged [" tag "]") }'
}

cmd_tick() {
  local target=$1 id=$2 note=$3 undo=$4 dir f from to n ln other
  dir=$(find_change "$target" 1) || exit 1
  [[ "$dir" != */changes/archive/* ]] || die "$(basename "$dir") is archived; tick only edits active changes"
  f=$(tasks_file "$dir") || exit 1
  if [[ "$undo" == 1 ]]; then from='x'; to=' '; else from=' '; to='x'; fi
  # Literal prefix match (no regex), so ids like 2.6 need no escaping.
  ln=$(awk -v id="$id" -v undo="$undo" '
    { p = substr($0, 1, length(id) + 7)
      if (undo == 1 ? (p == "- [x] " id " " || p == "- [X] " id " ") : p == "- [ ] " id " ") print NR }' "$f")
  n=$(printf '%s' "$ln" | grep -c .)
  if [[ "$n" == 0 ]]; then
    other=$(awk -v id="$id" -v undo="$undo" '
      { p = substr($0, 1, length(id) + 7)
        if (undo == 1 ? p == "- [ ] " id " " : (p == "- [x] " id " " || p == "- [X] " id " ")) { print NR ": " $0; exit } }' "$f")
    if [[ -n "$other" ]]; then
      if [[ "$undo" == 1 ]]; then die "task $id is not checked (nothing to undo): tasks.md:$other"
      else die "task $id is already checked: tasks.md:$other"; fi
    fi
    die "no task '$id' in $f (lines must start with '- [ ] $id ')"
  fi
  [[ "$n" == 1 ]] || die "task '$id' matches $n lines in $f (lines $(printf '%s' "$ln" | paste -sd, -)); fix tasks.md first"
  # perl -i keeps every other byte (and the final newline) as it was. It rewrites line $ln
  # only if that line still holds "- [<from>] <id> " (another session may have edited the
  # file since awk ran): exit 3 = line changed, 4 = unchecked but --note text not at its end.
  [[ "$undo" == 1 ]] && from='[xX]'
  LN=$ln FROM=$from TO=$to ID=$id NOTE=$note UNDO=$undo perl -i -pe '
    if ($. == $ENV{LN}) {
      $hit = s/^- \[$ENV{FROM}\] (\Q$ENV{ID}\E )/- [$ENV{TO}] $1/;
      if ($hit && $ENV{NOTE} ne "") {
        if ($ENV{UNDO}) { $gone = s/ \Q$ENV{NOTE}\E(\r?\n?)$/$1/ } else { s/(\r?\n?)$/ $ENV{NOTE}$1/ }
      }
    }
    END { $? = !$hit ? 3 : ($ENV{UNDO} && $ENV{NOTE} ne "" && !$gone) ? 4 : $? }' "$f"
  case $? in
    0) ;;
    4) info "note not found at the end of line $ln; unchecking only" ;;
    3) die "tasks.md:$ln no longer holds task $id (file changed while ticking?); nothing written, run again" ;;
    *) die "could not rewrite $f" ;;
  esac
  printf 'tasks.md:%s: %s\n' "$ln" "$(sed -n "${ln}p" "$f")"
  printf 'file: %s\n' "$f"
  progress_line "$dir" "${#target}" | awk '{ $1 = "progress:"; print }'
}

# --- argument parsing ---
# Options may come before the command: the first word that is neither an option nor an
# option's value is the command; everything else goes to the option loop below.
cmd=''; rest=()
while [[ $# -gt 0 ]]; do
  if [[ -n "$cmd" ]]; then rest+=("$1")
  else
    case "$1" in
      --in|--note) rest+=("$1"); [[ $# -ge 2 ]] && { rest+=("$2"); shift; } ;;
      -*) rest+=("$1") ;;
      *) cmd=$1 ;;
    esac
  fi
  shift
done
set -- ${rest[@]+"${rest[@]}"}
case "$cmd" in
  help) usage; exit 0 ;;
  '') for a in "$@"; do [[ "$a" == -h || "$a" == --help ]] && { usage; exit 0; }; done
      [[ $# -eq 0 ]] || usage_err "missing command"
      usage; exit 0 ;;
  validate|progress|tick|open) ;;
  *) usage_err "unknown command '$cmd'" ;;
esac

pos=(); note=''; undo=0; all=0; has_note=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    -h|--help) usage; exit 0 ;;
    -v|--verbose) export WS_VERBOSE=1 ;;
    --in) [[ $# -ge 2 ]] || usage_err "--in needs a value"; ROOT=$(hub_dir "$2") || exit 1; shift ;;
    --note) [[ $# -ge 2 && -n "$2" ]] || usage_err "--note needs a value"; note=$2; has_note=1; shift ;;
    --undo) undo=1 ;;
    --all) all=1 ;;
    --) shift; while [[ $# -gt 0 ]]; do pos+=("$1"); shift; done; break ;;
    -*) usage_err "unknown option '$1'" ;;
    *) pos+=("$1") ;;
  esac
  shift
done
[[ -d "$ROOT/openspec/changes" ]] || die "$ROOT has no openspec/changes"
npos=${#pos[@]}
[[ "$cmd" == tick ]] || [[ "$has_note" == 0 && "$undo" == 0 ]] || usage_err "--note and --undo only go with tick"
[[ "$cmd" == validate ]] || [[ "$all" == 0 ]] || usage_err "--all only goes with validate"

case "$cmd" in
  validate)
    [[ "$all" == 1 && "$npos" -gt 0 ]] && usage_err "validate takes a change or --all, not both"
    [[ "$npos" -le 1 ]] || usage_err "validate takes at most one change"
    cmd_validate ${pos[@]+"${pos[@]}"} ;;
  progress)
    [[ "$npos" -le 1 ]] || usage_err "progress takes at most one change"
    cmd_progress ${pos[@]+"${pos[@]}"} ;;
  tick)
    [[ "$npos" == 2 ]] || usage_err "tick needs <change> <task-id>"
    [[ "${pos[1]}" =~ ^[0-9]+(\.[0-9]+)*$ ]] || usage_err "task id '${pos[1]}' should look like 2.6"
    cmd_tick "${pos[0]}" "${pos[1]}" "$note" "$undo" ;;
  open)
    [[ "$npos" -ge 1 && "$npos" -le 2 ]] || usage_err "open needs <change> [<repo-key>|hub]"
    if [[ "$npos" == 2 ]]; then
      case " $TAG_ORDER untagged " in *" ${pos[1]} "*) ;; *) usage_err "unknown repo tag '${pos[1]}' ($TAG_ORDER untagged)" ;; esac
    fi
    cmd_open "${pos[@]}" ;;
esac
