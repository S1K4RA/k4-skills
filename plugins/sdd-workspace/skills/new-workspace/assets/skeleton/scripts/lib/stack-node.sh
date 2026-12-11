# Stack library: Node (Vue, React, Vite, plain Node). Sourced by scripts/repo.sh; uses its KEY, DIR,
# BASE, IN and ARGS. The package manager follows the lockfile: pnpm-lock.yaml, yarn.lock, else npm.

STACK_COMMANDS="install build test lint clean"

stack_usage() {
  cat <<'EOF'
  setup | install [--force]   install from the lockfile (npm ci / pnpm install --frozen-lockfile /
                              yarn install --frozen-lockfile); skipped while node_modules is newer
                              than the lockfile, unless --force
  build [script]              repos.<key>.build from workspace.json, or "<pm> run <script>" (default build)
  test [args...]              repos.<key>.test from workspace.json, or "<pm> test"; CI=1 so a watcher exits
  lint [--fix] [paths...]     eslint on the *.js|*.mjs|*.cjs|*.jsx|*.ts|*.tsx|*.vue files changed vs base
                              (never the whole repo); --fix WRITES those files
  clean [--all]               remove dist/, coverage/ and node_modules/.vite (--all: node_modules/ too)
EOF
}

stack_gates() { printf 'lint\tlint\ntest\ttest\n'; }

_pm() {
  if [[ -f "$DIR/pnpm-lock.yaml" ]]; then echo pnpm
  elif [[ -f "$DIR/yarn.lock" ]]; then echo yarn
  else echo npm; fi
}

_lockfile() {
  local f
  for f in pnpm-lock.yaml yarn.lock package-lock.json; do [[ -f "$DIR/$f" ]] && { echo "$f"; return; }; done
}

_node_ready() {
  need node "install Node with nvm: nvm install"
  [[ -f "$DIR/package.json" ]] || { echo "[$KEY] no package.json in $DIR: nothing to $cmd"; exit 2; }
  PM=$(_pm)
  need "$PM" "npm i -g $PM"
}

_deps_ready() {
  [[ -d "$DIR/node_modules" ]] && return 0
  # A package with no dependencies has nothing to install.
  jq -e '((.dependencies // {}) + (.devDependencies // {})) | length == 0' "$DIR/package.json" >/dev/null 2>&1 && return 0
  echo "$cmd FAILED: node_modules is missing; run scripts/repo.sh $KEY setup${IN:+ --in $IN}"
  return 1
}

cmd_install() {
  local force=0 a lock
  _node_ready
  for a in ${ARGS[@]+"${ARGS[@]}"}; do
    case $a in --force) force=1 ;; *) usage_err "install: unknown argument '$a'" ;; esac
  done
  lock=$(_lockfile)
  if ((!force)) && [[ -n "$lock" && -d "$DIR/node_modules" && ! "$DIR/$lock" -nt "$DIR/node_modules" ]]; then
    echo "install ok: node_modules is up to date with $lock (--force to reinstall)"
    return 0
  fi
  case "$PM:${lock:+lock}" in
    npm:lock) step install npm ci ;;
    npm:) step install npm install ;;
    pnpm:*) step install pnpm install --frozen-lockfile ;;
    yarn:*) step install yarn install --frozen-lockfile ;;
  esac
}
cmd_setup() { cmd_install; }

cmd_build() {
  local rc
  _node_ready; _deps_ready || return 1
  if [[ ${#ARGS[@]} -eq 0 ]]; then
    ws_command build; rc=$?
    ((rc == 3)) || return "$rc"
    step build "$PM" run build
  else
    step build "$PM" run "${ARGS[@]}"
  fi
}

cmd_test() {
  local rc
  _node_ready; _deps_ready || return 1
  export CI=1
  ws_command test ${ARGS[@]+"${ARGS[@]}"}; rc=$?
  ((rc == 3)) || return "$rc"
  step test "$PM" test ${ARGS[@]+"${ARGS[@]}"}
}

cmd_lint() {
  local fix=0 a f files=() log rc
  _node_ready
  for a in ${ARGS[@]+"${ARGS[@]}"}; do
    case $a in --fix) fix=1 ;; -*) usage_err "lint: unknown option '$a'" ;; *) files+=("$a") ;; esac
  done
  if [[ ! -x "$DIR/node_modules/.bin/eslint" ]]; then
    echo "lint skipped: eslint is not installed in $DIR (no node_modules/.bin/eslint)"
    return 0
  fi
  if ((${#files[@]} == 0)); then
    git -C "$DIR" rev-parse --verify --quiet "$BASE^{commit}" >/dev/null || usage_err "unknown --base ref '$BASE'"
    while IFS= read -r f; do files+=("$f"); done \
      < <(changed_files "$DIR" "$BASE" '\.(js|mjs|cjs|jsx|ts|tsx|vue)$' | grep -vE '(^|/)(node_modules|dist|coverage)/|\.d\.ts$')
    if ((${#files[@]} == 0)); then
      echo "lint ok: no changed script files vs $BASE"
      return 0
    fi
  fi
  log=$(new_log "$KEY-lint")
  if ((fix)); then
    (cd "$DIR" && run_logged "$log" node_modules/.bin/eslint --fix "${files[@]}"); rc=$?
  else
    (cd "$DIR" && run_logged "$log" node_modules/.bin/eslint "${files[@]}"); rc=$?
  fi
  if ((rc == 0)); then
    echo "lint ok: ${#files[@]} changed file(s) clean$( ((fix)) && echo ' (--fix applied)')"
  else
    echo "lint FAILED: eslint exit $rc on ${#files[@]} changed file(s)"
    { grep -E '✖|[0-9]+:[0-9]+ +(error|warning)|^/' "$log" || tail -n 30 "$log"; } | excerpt 40
  fi
  echo "log: $log"
  ((rc == 0))
}

cmd_clean() {
  local all=0 a d removed=""
  for a in ${ARGS[@]+"${ARGS[@]}"}; do
    case $a in --all) all=1 ;; *) usage_err "clean: unknown argument '$a'" ;; esac
  done
  for d in dist coverage node_modules/.vite; do
    [[ -e "$DIR/$d" ]] && rm -rf "${DIR:?}/$d" && removed="$removed $d"
  done
  if ((all)) && [[ -d "$DIR/node_modules" ]]; then rm -rf "${DIR:?}/node_modules" && removed="$removed node_modules"; fi
  echo "clean ok: removed${removed:- nothing} in $DIR"
}

stack_doctor() {
  local have want pm lock
  if ! has node; then bad "node not found" "install nvm, then: nvm install"; return; fi
  have=$(node --version | sed 's/^v//')
  want=""
  [[ -f "$DIR/.nvmrc" ]] && want=$(tr -d 'v[:space:]' <"$DIR/.nvmrc")
  if [[ -z "$want" || ! "$want" =~ ^[0-9] ]]; then ok "Node $have (no numeric .nvmrc to compare with)"
  elif [[ "$have" == "$want"* || "${have%%.*}" == "${want%%.*}" ]]; then ok "Node $have (.nvmrc: $want)"
  else warn "Node $have does not match .nvmrc ($want)" "cd $DIR && nvm install && nvm use"; fi
  pm=$(_pm)
  has "$pm" && ok "$pm $($pm --version 2>/dev/null | head -1)" || bad "$pm not found (the repo's lockfile is for $pm)" "npm i -g $pm"
  lock=$(_lockfile)
  [[ -n "$lock" ]] || warn "no lockfile in $DIR: installs are not reproducible" "run $pm install once and commit the lockfile it writes"
  if [[ -d "$DIR/node_modules" ]]; then ok "node_modules installed"
  elif _deps_ready >/dev/null 2>&1; then ok "no dependencies to install"
  else warn "node_modules not installed" "scripts/repo.sh $KEY setup"; fi
}
