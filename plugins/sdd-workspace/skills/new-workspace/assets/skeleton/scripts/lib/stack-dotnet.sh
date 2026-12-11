# Stack library: .NET. Sourced by scripts/repo.sh; uses its KEY, DIR, BASE, IN and ARGS.
# The solution is repos.<key>.solution in workspace.json, else the only *.sln / *.slnx in the repo
# root, else whatever `dotnet` finds there. Tests run on repos.<key>.test_project when it is set.

STACK_COMMANDS="build test format"

stack_usage() {
  cat <<'EOF'
  setup                          dotnet restore
  build [--release] [project]    dotnet build of the solution (or one project path)
  test [<substring>] [--no-build] [-- <dotnet test args>]
                                 dotnet test; a word becomes --filter FullyQualifiedName~<substring>
  format [--apply] [files...]    dotnet format on the *.cs files changed vs base (or the named files):
                                 check only (--verify-no-changes); --apply WRITES them
EOF
}

stack_gates() { printf 'build\tbuild\ntest\ttest --no-build\n'; }

_dotnet_ready() { need dotnet "install the .NET SDK: https://dotnet.microsoft.com/download"; }

# _sln: the solution to build ("" lets dotnet pick).
_sln() {
  local s n
  s=$(repo_field "$KEY" solution)
  if [[ -n "$s" ]]; then printf '%s\n' "$s"; return; fi
  n=$(cd "$DIR" && ls -1 *.sln *.slnx 2>/dev/null | grep -c .)
  [[ "$n" == 1 ]] && (cd "$DIR" && ls -1 *.sln *.slnx 2>/dev/null)
  return 0
}

cmd_setup() {
  local sln
  _dotnet_ready; sln=$(_sln)
  step setup dotnet restore ${sln:+"$sln"}
}

cmd_build() {
  local a conf=Debug target="" log rc errs warns
  _dotnet_ready
  for a in ${ARGS[@]+"${ARGS[@]}"}; do
    case $a in --release) conf=Release ;; -*) usage_err "build: unknown option '$a'" ;; *) target=$a ;; esac
  done
  [[ -n "$target" ]] || target=$(_sln)
  log=$(new_log "$KEY-build")
  SECONDS=0
  (cd "$DIR" && run_logged "$log" dotnet build ${target:+"$target"} -c "$conf" --nologo -v minimal); rc=$?
  errs=$(grep -E ': error ' "$log" | sort -u | grep -c .)
  warns=$(grep -E ': warning ' "$log" | sort -u | grep -c .)
  if ((rc == 0)); then
    echo "build ok: ${target:-.} ($conf), $warns warning(s) in ${SECONDS}s"
  else
    echo "build FAILED: $errs error(s), $warns warning(s) (exit $rc)"
    { grep -E ': error ' "$log" | sort -u || tail -n 30 "$log"; } | excerpt 30
  fi
  echo "log: $log"
  ((rc == 0))
}

cmd_test() {
  local args=() target log rc summary
  _dotnet_ready
  set -- ${ARGS[@]+"${ARGS[@]}"}
  while (($#)); do
    case $1 in
      -*) args+=("$1") ;;
      *) args+=(--filter "FullyQualifiedName~$1") ;;
    esac
    shift
  done
  target=$(repo_field "$KEY" test_project)
  [[ -n "$target" ]] || target=$(_sln)
  log=$(new_log "$KEY-test")
  SECONDS=0
  (cd "$DIR" && run_logged "$log" dotnet test ${target:+"$target"} --nologo ${args[@]+"${args[@]}"}); rc=$?
  summary=$(grep -E '^(Passed!|Failed!)|Total tests:|^Test summary:' "$log" | tail -3 | tr -s ' ' | paste -sd';' -)
  if ((rc == 0)) && grep -qiE 'No test matches|No test is available' "$log"; then
    echo "test FAILED: no test matched ${args[*]+${args[*]}} (dotnet test exits 0 for that)"
    rc=1
  elif ((rc == 0)); then
    echo "test ok: ${summary:-passed} (${SECONDS}s)"
  else
    echo "test FAILED: ${summary:-exit $rc}"
    { grep -E '^ +Failed |\[FAIL\]|: error ' "$log" || tail -n 30 "$log"; } | excerpt 40
  fi
  echo "log: $log"
  ((rc == 0))
}

cmd_format() {
  local apply=0 a f files=() sln log rc mode=(--verify-no-changes)
  _dotnet_ready
  for a in ${ARGS[@]+"${ARGS[@]}"}; do
    case $a in --apply) apply=1 ;; -*) usage_err "format: unknown option '$a'" ;; *) files+=("$a") ;; esac
  done
  if ((${#files[@]} == 0)); then
    git -C "$DIR" rev-parse --verify --quiet "$BASE^{commit}" >/dev/null || usage_err "unknown --base ref '$BASE'"
    while IFS= read -r f; do files+=("$f"); done \
      < <(changed_files "$DIR" "$BASE" '\.cs$' | grep -vE '(^|/)(bin|obj|Migrations)/')
    if ((${#files[@]} == 0)); then
      echo "format ok: no changed *.cs files vs $BASE"
      return 0
    fi
  fi
  ((apply)) && mode=()
  sln=$(_sln)
  log=$(new_log "$KEY-format")
  (cd "$DIR" && run_logged "$log" dotnet format ${sln:+"$sln"} --include "${files[@]}" ${mode[@]+"${mode[@]}"}); rc=$?
  if ((rc == 0)); then
    echo "format ok: ${#files[@]} changed file(s)$( ((apply)) && echo ' formatted (--apply)' || echo ' already formatted')"
  else
    echo "format FAILED: dotnet format exit $rc on ${#files[@]} changed file(s) (scripts/repo.sh $KEY format --apply${IN:+ --in $IN} writes the fixes)"
    { grep -E '\.cs\([0-9]+' "$log" || tail -n 30 "$log"; } | excerpt 30
  fi
  echo "log: $log"
  ((rc == 0))
}

stack_doctor() {
  local have want sln
  if ! has dotnet; then bad "dotnet not found" "install the .NET SDK: https://dotnet.microsoft.com/download"; return; fi
  have=$(dotnet --version 2>/dev/null)
  want=$(jq -r '.sdk.version // empty' "$DIR/global.json" 2>/dev/null)
  if [[ -z "$have" ]]; then bad "dotnet is installed but no SDK answers in $DIR (global.json wants ${want:-?})" "install .NET SDK ${want:-}"
  elif [[ -z "$want" ]]; then ok ".NET SDK $have (no global.json pin)"
  elif [[ "${have%%.*}" == "${want%%.*}" ]]; then ok ".NET SDK $have (global.json: $want)"
  else warn ".NET SDK $have, but global.json pins $want" "install .NET SDK ${want%%.*}"; fi
  sln=$(_sln)
  [[ -n "$sln" ]] && ok "solution: $sln" \
    || warn "no single solution file in the repo root" "set repos.$KEY.solution in workspace.json"
}
