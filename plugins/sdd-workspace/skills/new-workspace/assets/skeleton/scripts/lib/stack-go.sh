# Stack library: Go. Sourced by scripts/repo.sh; uses its KEY, DIR, BASE, IN and ARGS.

STACK_COMMANDS="build test vet fmt tidy"

stack_usage() {
  cat <<'EOF'
  setup                      go mod download
  build [--windows]          go build ./... as a compile check (no binary written);
                             --windows: GOOS=windows GOARCH=amd64 CGO_ENABLED=0 executables into dist/
  test [pkg-pattern...]      go test (default ./...)
  vet [pkg-pattern...]       go vet (default ./...)
  fmt [--apply] [files...]   gofmt -l on the *.go files changed vs base (or the named files);
                             --apply WRITES them (gofmt -w) and lists the ones it changed
  tidy                       go mod tidy (writes go.mod and go.sum; says when they changed)
EOF
}

stack_gates() { printf 'vet\tvet\ntest\ttest\nbuild\tbuild\n'; }

_go_ready() {
  need go "brew install go"
  [[ -f "$DIR/go.mod" ]] || { echo "[$KEY] no go.mod in $DIR yet: nothing to $cmd. Create the module first (go mod init)."; exit 2; }
}

cmd_setup() { _go_ready; step setup go mod download; }

cmd_build() {
  local win=0 log rc out a
  _go_ready
  for a in ${ARGS[@]+"${ARGS[@]}"}; do
    case $a in --windows) win=1 ;; *) usage_err "build: unknown argument '$a'" ;; esac
  done
  SECONDS=0
  if ((win)); then
    log=$(new_log "$KEY-build-windows")
    mkdir -p "$DIR/dist" || die "[$KEY] cannot create $DIR/dist"
    (cd "$DIR" && CGO_ENABLED=0 GOOS=windows GOARCH=amd64 run_logged "$log" go build -o dist/ ./...); rc=$?
    if ((rc == 0)); then
      out=$(cd "$DIR/dist" && ls -1 *.exe 2>/dev/null | while IFS= read -r f; do printf '%s (%s) ' "$f" "$(du -h "$f" | cut -f1)"; done)
      echo "build ok: windows/amd64 in ${SECONDS}s -> $DIR/dist: ${out:-no main package found}"
      git -C "$DIR" check-ignore -q dist/x 2>/dev/null \
        || echo "warn: dist/ is not in the repo's .gitignore; add it so the binaries are never committed"
    fi
  else
    log=$(new_log "$KEY-build")
    # -o /dev/null: a lone main package would otherwise drop its binary in the repo root.
    (cd "$DIR" && run_logged "$log" go build -o /dev/null ./...); rc=$?
    ((rc == 0)) && echo "build ok: ./... compiles for $(go env GOOS)/$(go env GOARCH) in ${SECONDS}s"
  fi
  if ((rc != 0)); then
    echo "build FAILED: $( ((win)) && echo windows/amd64 || echo host), exit $rc"
    { grep -E '\.go:[0-9]+' "$log" || tail -n 30 "$log"; } | excerpt 30
  fi
  echo "log: $log"
  ((rc == 0))
}

cmd_test() {
  local pats=() a log rc ok_n fail_n none_n
  _go_ready
  for a in ${ARGS[@]+"${ARGS[@]}"}; do pats+=("$a"); done
  ((${#pats[@]})) || pats=(./...)
  log=$(new_log "$KEY-test")
  SECONDS=0
  (cd "$DIR" && run_logged "$log" go test "${pats[@]}"); rc=$?
  ok_n=$(grep -cE '^ok[[:space:]]' "$log"); fail_n=$(grep -cE '^FAIL[[:space:]]' "$log"); none_n=$(grep -cE '^\?[[:space:]]' "$log")
  if ((rc == 0 && ok_n + none_n == 0)); then
    echo "test FAILED: no packages matched ${pats[*]}"
    rc=1
  elif ((rc == 0)); then
    echo "test ok: $ok_n package(s) passed, $none_n without tests (${SECONDS}s)"
  else
    echo "test FAILED: $fail_n package(s) failed, $ok_n passed (exit $rc)"
    { grep -E '^(--- FAIL|FAIL[[:space:]])|\.go:[0-9]+' "$log" || tail -n 30 "$log"; } | excerpt 40
  fi
  echo "log: $log"
  ((rc == 0))
}

cmd_vet() {
  local pats=() a log rc n
  _go_ready
  for a in ${ARGS[@]+"${ARGS[@]}"}; do pats+=("$a"); done
  ((${#pats[@]})) || pats=(./...)
  log=$(new_log "$KEY-vet")
  (cd "$DIR" && run_logged "$log" go vet "${pats[@]}"); rc=$?
  if ((rc == 0)); then
    echo "vet ok: no issues in ${pats[*]}"
  else
    n=$(grep -cE '\.go:[0-9]+' "$log")
    echo "vet FAILED: $n issue(s) (exit $rc)"
    { grep -E '^#|\.go:[0-9]+' "$log" || tail -n 30 "$log"; } | excerpt 40
  fi
  echo "log: $log"
  ((rc == 0))
}

cmd_fmt() {
  local apply=0 a f gofmt log rc files=() unformatted
  _go_ready
  for a in ${ARGS[@]+"${ARGS[@]}"}; do
    case $a in
      --apply) apply=1 ;;
      -*) usage_err "fmt: unknown option '$a'" ;;
      *) [[ "$a" == *.go ]] || usage_err "fmt: $a is not a .go file"
         if [[ -f "$DIR/$a" ]]; then files+=("$a")
         elif [[ "$a" == "$DIR"/* && -f "$a" ]]; then files+=("${a#"$DIR"/}")
         else usage_err "fmt: no such file in $DIR: $a"; fi ;;
    esac
  done
  if ((${#files[@]} == 0)); then
    git -C "$DIR" rev-parse --verify --quiet "$BASE^{commit}" >/dev/null || usage_err "unknown --base ref '$BASE'"
    while IFS= read -r f; do files+=("$f"); done < <(changed_files "$DIR" "$BASE" '\.go$' | grep -v '^vendor/')
    if ((${#files[@]} == 0)); then
      echo "fmt ok: no changed *.go files vs $BASE"
      return 0
    fi
  fi
  gofmt="$(go env GOROOT)/bin/gofmt"
  [[ -x "$gofmt" ]] || gofmt=$(command -v gofmt) || die "[$KEY] gofmt not found (brew install go)"
  log=$(new_log "$KEY-fmt")
  unformatted=$(cd "$DIR" && "$gofmt" -l "${files[@]}" 2>"$log"); rc=$?
  printf '%s\n' "$unformatted" >>"$log"
  if ((rc != 0)); then
    echo "fmt FAILED: gofmt could not parse (exit $rc)"
    excerpt 20 <"$log"
    echo "log: $log"; return 1
  fi
  if [[ -z "$unformatted" ]]; then
    echo "fmt ok: ${#files[@]} file(s) already gofmt-clean"
  elif ((apply)); then
    (cd "$DIR" && printf '%s\n' "$unformatted" | while IFS= read -r f; do "$gofmt" -w "$f"; done)
    echo "fmt ok: --apply rewrote $(printf '%s\n' "$unformatted" | grep -c .) of ${#files[@]} file(s):"
    printf '%s\n' "$unformatted" | sed 's/^/  /'
  else
    echo "fmt FAILED: $(printf '%s\n' "$unformatted" | grep -c .) of ${#files[@]} file(s) need gofmt (scripts/repo.sh $KEY fmt --apply${IN:+ --in $IN})"
    printf '%s\n' "$unformatted" | head -n 40 | sed 's/^/  /'
    echo "log: $log"; return 1
  fi
  echo "log: $log"
}

cmd_tidy() {
  local log rc before
  _go_ready
  [[ ${#ARGS[@]} -eq 0 ]] || usage_err "tidy takes no arguments"
  before=$(cd "$DIR" && cksum go.mod go.sum 2>/dev/null)
  log=$(new_log "$KEY-tidy")
  (cd "$DIR" && run_logged "$log" go mod tidy); rc=$?
  if ((rc != 0)); then
    echo "tidy FAILED: go mod tidy exit $rc"
    tail -n 30 "$log" | excerpt 30
  elif [[ "$(cd "$DIR" && cksum go.mod go.sum 2>/dev/null)" == "$before" ]]; then
    echo "tidy ok: go.mod and go.sum unchanged"
  else
    echo "tidy ok: go mod tidy changed these (commit them with your change):"
    git -C "$DIR" status --short -- go.mod go.sum | sed 's/^/  /'
  fi
  echo "log: $log"
  ((rc == 0))
}

stack_doctor() {
  local have want
  if ! has go; then bad "go not found" "brew install go"; return; fi
  have=$(go env GOVERSION 2>/dev/null | sed -E 's/^go//; s/[^0-9.].*$//')
  want=$(awk '$1 == "go" { print $2; exit }' "$DIR/go.mod" 2>/dev/null)
  if [[ ! -f "$DIR/go.mod" ]]; then warn "no go.mod in $DIR yet" "go mod init <module>"
  elif [[ -z "$want" ]] || version_ge "$have" "$want"; then ok "Go $have (go.mod needs ${want:-?})"
  else bad "Go $have is older than go.mod's $want" "brew upgrade go"; fi
}
