#!/usr/bin/env bash
# Claude Code hook for the hub: after an agent implements OpenSpec change tasks, make it run the
# post-implementation gate before it finishes. The gate's steps come from workspace.json -> gate:
#   code_review: true   the superpowers:requesting-code-review skill over the change's whole diff
#   qc: true            the qc:qc skill with the change as its scope
# With neither set, the hook does nothing.
# Registered in the hub's .claude/settings.json for PostToolUse (Edit|Write|MultiEdit|NotebookEdit,
# Bash, Skill) and Stop. One script, dispatched on hook_event_name:
#   - a tasks.md edit that checks a box, or `spec.sh tick`, arms the gate for that change
#   - an edit to a code file (not docs, specs or agent config) marks "code changed"
#   - running the gate's last skill disarms the gate
#   - Stop with the gate armed and code changed: block once and tell the agent to run the steps
# State lives per session under $TMPDIR, so the gate re-arms when more tasks are ticked.
# Needs only bash and jq.

command -v jq >/dev/null 2>&1 || exit 0

input=$(cat)
event=$(printf '%s' "$input" | jq -r '.hook_event_name // empty')
session=$(printf '%s' "$input" | jq -r '.session_id // "nosession"')

ws="${CLAUDE_PROJECT_DIR:-$(cd "$(dirname "$0")/../.." && pwd)}/workspace.json"
[[ -f "$ws" ]] || exit 0
name=$(jq -r '.name // "workspace"' "$ws")
review=$(jq -r '.gate.code_review // false' "$ws")
qc=$(jq -r '.gate.qc // false' "$ws")
[[ "$review" == true || "$qc" == true ]] || exit 0
# The skill that ends the gate: the last step.
if [[ "$qc" == true ]]; then last_skill="qc:qc"; else last_skill="superpowers:requesting-code-review"; fi

state="${TMPDIR:-/tmp}/$name-post-apply-gate/$session"
mkdir -p "$state" || exit 0

arm() { [[ -n "$1" ]] && printf '%s\n' "$1" >> "$state/pending"; }

case "$event" in
  PostToolUse)
    tool=$(printf '%s' "$input" | jq -r '.tool_name // empty')
    case "$tool" in
      Edit|Write|MultiEdit|NotebookEdit)
        file=$(printf '%s' "$input" | jq -r '.tool_input.file_path // .tool_input.notebook_path // empty')
        [[ -n "$file" ]] || exit 0
        if [[ "$file" =~ openspec/changes/([^/]+)/tasks\.md$ && "${BASH_REMATCH[1]}" != archive ]]; then
          change=${BASH_REMATCH[1]}
          # Only a tick counts: the new text checks a box.
          if printf '%s' "$input" | jq -e '[.tool_input.new_string, .tool_input.content, (.tool_input.edits // [] | .[].new_string)]
                | map(select(. != null)) | any(test("\\[[xX]\\]"))' >/dev/null; then
            arm "$change"
          fi
          exit 0
        fi
        case "$file" in
          *.md|*.txt|*/.claude/*|*/openspec/*|*/docs/*|*/Documentation/*) exit 0 ;;
        esac
        : > "$state/code"
        ;;
      Bash)
        cmd=$(printf '%s' "$input" | jq -r '.tool_input.command // empty')
        if [[ "$cmd" =~ spec\.sh[[:space:]]+tick[[:space:]]+([^[:space:]]+) && "$cmd" != *--undo* ]]; then
          arm "${BASH_REMATCH[1]}"
        fi
        ;;
      Skill)
        skill=$(printf '%s' "$input" | jq -r '.tool_input.skill // empty')
        [[ "$skill" == "$last_skill" ]] && rm -f "$state/pending"
        ;;
    esac
    ;;

  Stop)
    # Never block twice in a row: the agent already got the reminder this turn.
    [[ "$(printf '%s' "$input" | jq -r '.stop_hook_active // false')" == true ]] && exit 0
    [[ -s "$state/pending" && -e "$state/code" ]] || exit 0
    changes=$(sort -u "$state/pending" | paste -sd ',' - | sed 's/,/, /g')
    rm -f "$state/pending"

    steps=""; n=0; label=""
    if [[ "$review" == true ]]; then
      n=$((n + 1)); label="code review"
      steps="$steps
$n. Invoke the Skill superpowers:requesting-code-review over the change's whole diff in every repo it touched (base branch..HEAD plus uncommitted work, per the base branches in workspace.json). Fix every Critical and Important finding, and re-run the repo's tests through scripts/repo.sh <key> test."
    fi
    if [[ "$qc" == true ]]; then
      n=$((n + 1)); label="${label:+$label, then }QC"
      steps="$steps
$n. Invoke the Skill qc:qc with the change as its scope (\"QC change <name>\"). Report its findings; fix only what the user agrees to."
    fi

    reason="OpenSpec post-apply gate: this session implemented tasks of change ${changes} and changed code.
If implementation of this session's tasks is finished (you did not stop to ask the user something and are not blocked), do this before you end the turn:${steps}
Record the result in the change's verify.md when it exists.
If you stopped mid-apply to ask a question or wait for the user, just end the turn: the gate re-arms on the next task tick."

    jq -n --arg reason "$reason" --arg msg "OpenSpec post-apply gate: running $label for $changes" '{
      decision: "block",
      reason: $reason,
      systemMessage: $msg
    }'
    ;;
esac
exit 0
