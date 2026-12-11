# Stack library: generic. Sourced by scripts/repo.sh; uses its KEY, DIR, BASE, IN and ARGS.
# For a repo whose stack has no library of its own. Every command runs what workspace.json says:
# repos.<key>.install, .build, .test and .lint. A field that is not set is reported and skipped.
# To give a stack real helpers, copy this file to stack-<kind>.sh and set repos.<key>.kind.

STACK_COMMANDS="build test lint"

stack_usage() {
  cat <<EOF
  setup            repos.$KEY.install  ($(repo_field "$KEY" install | grep . || echo "not set"))
  build [args]     repos.$KEY.build    ($(repo_field "$KEY" build | grep . || echo "not set"))
  test  [args]     repos.$KEY.test     ($(repo_field "$KEY" test | grep . || echo "not set"))
  lint  [args]     repos.$KEY.lint     ($(repo_field "$KEY" lint | grep . || echo "not set"))
EOF
}

# Only the commands workspace.json defines are gates.
stack_gates() {
  local f
  for f in lint test build; do
    [[ -n "$(repo_field "$KEY" "$f")" ]] && printf '%s\t%s\n' "$f" "$f"
  done
  return 0
}

_generic() {
  local field=$1 rc
  ws_command "$field" ${ARGS[@]+"${ARGS[@]}"}; rc=$?
  if ((rc == 3)); then
    echo "$field skipped: workspace.json has no repos.$KEY.$field command"
    return 0
  fi
  return "$rc"
}

cmd_setup() { ARGS=(); _generic install; }
cmd_build() { _generic build; }
cmd_test()  { _generic test; }
cmd_lint()  { _generic lint; }

stack_doctor() {
  local f c tool
  for f in install build test lint; do
    c=$(repo_field "$KEY" "$f")
    [[ -n "$c" ]] || continue
    tool=${c%% *}
    if has "$tool"; then ok "$tool found (repos.$KEY.$f: $c)"
    else bad "$tool not found (repos.$KEY.$f: $c)" "install $tool"; fi
  done
  [[ -n "$(repo_field "$KEY" build)$(repo_field "$KEY" test)" ]] \
    || warn "workspace.json has no build or test command for '$KEY'" "set repos.$KEY.build and repos.$KEY.test"
}
