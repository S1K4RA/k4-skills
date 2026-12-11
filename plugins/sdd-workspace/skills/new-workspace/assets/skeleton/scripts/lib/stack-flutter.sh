# Stack library: Flutter (an app or a package). Sourced by scripts/repo.sh; uses its KEY, DIR, BASE,
# IN and ARGS. Flutter runs through fvm when fvm is installed, else through plain `flutter`.
# repos.<key>.mobile == false marks a package: doctor then skips the Xcode and Android checks.

STACK_COMMANDS="pub-get analyze format test build codegen clean"

stack_usage() {
  cat <<'EOF'
  setup                         worktree bootstrap: copy .fvmrc from the main checkout when it is
                                missing here, then pub get
  pub-get                       flutter pub get
  analyze [--changed] [paths]   flutter analyze; --changed: only the *.dart files changed vs base,
                                and exit 1 only on errors (warnings and infos are counted, not fatal)
  format [--apply] [files...]   dart format on the *.dart files changed vs base (generated *.g.dart and
                                *.freezed.dart excluded); check only, --apply WRITES the files
  test [paths...]               flutter test
  build <target> [-- args]      flutter build <apk|appbundle|ios|ipa|web|...>, with the arguments in
                                repos.<key>.build_args from workspace.json, then yours
  codegen                       dart run build_runner build --delete-conflicting-outputs (WRITES files)
  clean                         flutter clean, then pub get
EOF
}

stack_gates() { printf 'format\tformat\nanalyze\tanalyze --changed\ntest\ttest\n'; }

_fl()   { if has fvm; then fvm flutter "$@"; else flutter "$@"; fi; }
_dart() { if has fvm; then fvm dart "$@"; else dart "$@"; fi; }

_flutter_ready() {
  has fvm || has flutter || die "[$KEY] neither fvm nor flutter found (brew install fvm)"
  [[ -f "$DIR/pubspec.yaml" ]] || { echo "[$KEY] no pubspec.yaml in $DIR: nothing to $cmd"; exit 2; }
}

_changed_dart() {
  git -C "$DIR" rev-parse --verify --quiet "$BASE^{commit}" >/dev/null || usage_err "unknown --base ref '$BASE'"
  changed_files "$DIR" "$BASE" '\.dart$' | grep -vE '\.(g|freezed|gr|config|mocks)\.dart$|(^|/)(build|\.dart_tool)/'
}

cmd_pub_get() { _flutter_ready; step pub-get _fl pub get; }

cmd_setup() {
  local main
  _flutter_ready
  main=$(repo_path "$KEY")
  # .fvmrc only names the Flutter version. Some repos gitignore it, so a new worktree has none.
  if [[ ! -f "$DIR/.fvmrc" && -f "$main/.fvmrc" && "$DIR" != "$main" ]]; then
    cp "$main/.fvmrc" "$DIR/.fvmrc" && echo "copied .fvmrc from the main checkout"
  fi
  step setup _fl pub get
}

cmd_analyze() {
  local changed=0 a f paths=() log rc errs warns infos
  _flutter_ready
  for a in ${ARGS[@]+"${ARGS[@]}"}; do
    case $a in --changed) changed=1 ;; -*) usage_err "analyze: unknown option '$a'" ;; *) paths+=("$a") ;; esac
  done
  if ((changed)) && ((${#paths[@]} == 0)); then
    while IFS= read -r f; do paths+=("$f"); done < <(_changed_dart)
    if ((${#paths[@]} == 0)); then
      echo "analyze ok: no changed *.dart files vs $BASE"
      return 0
    fi
  fi
  log=$(new_log "$KEY-analyze")
  SECONDS=0
  (cd "$DIR" && run_logged "$log" _fl analyze --no-pub ${paths[@]+"${paths[@]}"}); rc=$?
  errs=$(grep -cE '^ *error •' "$log"); warns=$(grep -cE '^ *warning •' "$log"); infos=$(grep -cE '^ *info •' "$log")
  # A crash (no issue lines at all, non-zero exit) is a failure in every mode.
  if ((rc != 0 && errs + warns + infos == 0)); then
    echo "analyze FAILED: flutter analyze exit $rc"
    tail -n 30 "$log" | excerpt 30
    echo "log: $log"; return 1
  fi
  if ((errs == 0)) && { ((changed)) || ((rc == 0)); }; then
    echo "analyze ok: 0 errors, $warns warning(s), $infos info(s)$( ((changed)) && echo " in ${#paths[@]} changed file(s)") (${SECONDS}s)"
    echo "log: $log"; return 0
  fi
  echo "analyze FAILED: $errs error(s), $warns warning(s), $infos info(s)"
  { grep -E '^ *error •' "$log" || grep -E '^ *warning •' "$log"; } | excerpt 30
  echo "log: $log"
  return 1
}

cmd_format() {
  local apply=0 a f files=() log rc n
  _flutter_ready
  for a in ${ARGS[@]+"${ARGS[@]}"}; do
    case $a in --apply) apply=1 ;; -*) usage_err "format: unknown option '$a'" ;; *) files+=("$a") ;; esac
  done
  if ((${#files[@]} == 0)); then
    while IFS= read -r f; do files+=("$f"); done < <(_changed_dart)
    if ((${#files[@]} == 0)); then
      echo "format ok: no changed *.dart files vs $BASE"
      return 0
    fi
  fi
  log=$(new_log "$KEY-format")
  if ((apply)); then
    (cd "$DIR" && run_logged "$log" _dart format "${files[@]}"); rc=$?
    ((rc == 0)) && echo "format ok: --apply ran on ${#files[@]} file(s): $(grep -E '^Formatted [0-9]+ file' "$log" | tail -1)"
  else
    (cd "$DIR" && run_logged "$log" _dart format --output=none --set-exit-if-changed "${files[@]}"); rc=$?
    ((rc == 0)) && echo "format ok: ${#files[@]} changed file(s) already formatted"
  fi
  if ((rc != 0)); then
    n=$(grep -cE '^Changed ' "$log")
    echo "format FAILED: $n of ${#files[@]} changed file(s) need dart format (scripts/repo.sh $KEY format --apply${IN:+ --in $IN})"
    { grep -E '^Changed ' "$log" || tail -n 20 "$log"; } | excerpt 40
  fi
  echo "log: $log"
  ((rc == 0))
}

cmd_test() {
  local log rc summary
  _flutter_ready
  if [[ ! -d "$DIR/test" && ${#ARGS[@]} -eq 0 ]]; then
    echo "test ok: no test/ folder in $DIR, nothing to run"
    return 0
  fi
  log=$(new_log "$KEY-test")
  SECONDS=0
  (cd "$DIR" && run_logged "$log" _fl test --no-pub ${ARGS[@]+"${ARGS[@]}"}); rc=$?
  summary=$(strip_ansi <"$log" | tr '\r' '\n' | grep -E 'All tests passed|Some tests failed|[0-9]+ tests? (passed|failed)' | tail -1 | sed -E 's/^[0-9:]+ +//; s/^[+~ 0-9-]+: //; s/[[:space:]]+$//')
  if ((rc == 0)); then
    echo "test ok: ${summary:-passed} (${SECONDS}s)"
  else
    echo "test FAILED: ${summary:-exit $rc}"
    { strip_ansi <"$log" | tr '\r' '\n' | grep -E '\[E\]|^ +Expected:|^ +Actual:|Error:|Exception' || tail -n 30 "$log"; } | excerpt 40
  fi
  echo "log: $log"
  ((rc == 0))
}

cmd_build() {
  local target extra=()
  _flutter_ready
  [[ ${#ARGS[@]} -ge 1 ]] || usage_err "build: which target? (apk, appbundle, ios, ipa, web, ...)"
  target=${ARGS[0]}
  # build_args is split on spaces: flags such as --flavor dev --dart-define-from-file=config.dev.json.
  read -r -a extra <<<"$(repo_field "$KEY" build_args)"
  step build _fl build "$target" ${extra[@]+"${extra[@]}"} "${ARGS[@]:1}"
}

cmd_codegen() { _flutter_ready; step codegen _dart run build_runner build --delete-conflicting-outputs; }

cmd_clean() { _flutter_ready; step clean _fl clean && step pub-get _fl pub get; }

stack_doctor() {
  local fvmv floor pin out dart_path sdk
  if has fvm; then
    fvmv=$(fvm --version 2>/dev/null | grep -E '^[0-9]' | tail -1)
    if version_ge "$fvmv" "3.0.0"; then ok "fvm $fvmv"
    else bad "fvm $fvmv is too old to read .fvmrc" "brew upgrade fvm"; return; fi
    floor=$(awk '/^sdks:/ {s=1} s && $1 == "flutter:" {gsub(/[^0-9.]/, "", $2); print $2}' "$DIR/pubspec.lock" 2>/dev/null)
    pin=$(jq -r '.flutter // empty' "$DIR/.fvmrc" 2>/dev/null)
    if [[ -z "$pin" ]]; then
      bad "no Flutter version pinned for this repo (no .fvmrc)" "cd $DIR && fvm use <version${floor:+ >= $floor}>"
    elif [[ -n "$floor" ]] && ! version_ge "$pin" "$floor"; then
      bad "pinned Flutter $pin is below the pubspec.lock floor $floor" "cd $DIR && fvm use <version >= $floor>"
    elif out=$(cd "$DIR" && fvm flutter --version 2>&1) && grep -q "^Flutter $pin" <<<"$out"; then
      ok "Flutter $pin via fvm${floor:+ (pubspec.lock needs >= $floor)}"
    else
      bad "fvm flutter does not run in $DIR" "cd $DIR && fvm install $pin"
    fi
  elif has flutter; then
    ok "$(flutter --version 2>/dev/null | head -1) (no fvm: every repo shares this one version)"
  else
    bad "neither fvm nor flutter found" "brew install fvm"; return
  fi

  dart_path=$(type -P dart || true)
  if [[ -n "$dart_path" && "$(cd "$(dirname "$dart_path")" && pwd -P)" != */fvm/* && "$dart_path" != */flutter/* ]]; then
    warn "dart on PATH is $dart_path, outside Flutter; it shadows the SDK's Dart" "remove it, or always run fvm dart"
  fi
  [[ -d "$DIR/.dart_tool" ]] || warn "dependencies not fetched" "scripts/repo.sh $KEY setup"

  [[ "$(repo_field "$KEY" mobile)" == false ]] && return 0
  if [[ "$(uname)" == Darwin ]]; then
    has xcodebuild && ok "$(xcodebuild -version 2>/dev/null | head -1)" || warn "Xcode not found (needed for iOS builds)" "install Xcode from the App Store, then: sudo xcodebuild -runFirstLaunch"
    has pod && ok "CocoaPods $(pod --version 2>/dev/null)" || warn "CocoaPods not found (needed for iOS builds)" "brew install cocoapods"
    sdk="${ANDROID_HOME:-${ANDROID_SDK_ROOT:-$HOME/Library/Android/sdk}}"
  else
    sdk="${ANDROID_HOME:-${ANDROID_SDK_ROOT:-$HOME/Android/Sdk}}"
  fi
  if [[ ! -d "$sdk" ]]; then
    warn "Android SDK not found at $sdk (needed for Android builds)" "install Android Studio and run its SDK setup"
  else
    ok "Android SDK $sdk"
    [[ -f "$sdk/licenses/android-sdk-license" ]] && ok "Android SDK licenses accepted" \
      || warn "Android SDK licenses not accepted" "cd $DIR && fvm flutter doctor --android-licenses"
  fi
}
