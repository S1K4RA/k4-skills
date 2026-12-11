# Stack library: Laravel / PHP. Sourced by scripts/repo.sh; uses its KEY, DIR, BASE, IN and ARGS.
# The repo's .env is never read or printed here; doctor only checks that the file exists.

STACK_COMMANDS="install lint test clean"

stack_usage() {
  cat <<'EOF'
  setup | install [--force]   composer install --no-interaction --no-scripts; skipped while vendor/
                              is newer than composer.lock, unless --force
  lint [--fix] [paths...]     php -l, then pint --test (when vendor/bin/pint exists) on the *.php files
                              changed vs base, never the whole repo; --fix WRITES them with pint
  test [<filter>] [--suite <name>] [-- <artisan args>]
                              php artisan test; a word is passed as --filter
  clean                       php artisan optimize:clear
The verify gate runs "test --suite Unit" only: Feature tests usually write to the database the
repo's .env names, which may be a shared one. Run them on purpose: scripts/repo.sh <key> test --suite Feature
EOF
}

stack_gates() { printf 'lint\tlint\ntest\ttest --suite Unit\n'; }

_php_ready() {
  need php "brew install php"
  [[ -f "$DIR/artisan" || -f "$DIR/composer.json" ]] || { echo "[$KEY] no artisan or composer.json in $DIR: nothing to $cmd"; exit 2; }
}

_vendor_ready() {
  [[ -f "$DIR/vendor/autoload.php" ]] && return 0
  echo "$cmd FAILED: vendor/ is missing; run scripts/repo.sh $KEY setup${IN:+ --in $IN}"
  return 1
}

cmd_install() {
  local force=0 a
  _php_ready
  need composer "brew install composer"
  for a in ${ARGS[@]+"${ARGS[@]}"}; do
    case $a in --force) force=1 ;; *) usage_err "install: unknown argument '$a'" ;; esac
  done
  if ((!force)) && [[ -f "$DIR/vendor/autoload.php" && -f "$DIR/composer.lock" && ! "$DIR/composer.lock" -nt "$DIR/vendor/autoload.php" ]]; then
    echo "install ok: vendor/ is up to date with composer.lock (--force to reinstall)"
    return 0
  fi
  step install composer install --no-interaction --no-scripts
}
cmd_setup() { cmd_install; }

cmd_lint() {
  local fix=0 a f files=() log rc=0 syn=0 style=""
  _php_ready
  for a in ${ARGS[@]+"${ARGS[@]}"}; do
    case $a in --fix) fix=1 ;; -*) usage_err "lint: unknown option '$a'" ;; *) files+=("$a") ;; esac
  done
  if ((${#files[@]} == 0)); then
    git -C "$DIR" rev-parse --verify --quiet "$BASE^{commit}" >/dev/null || usage_err "unknown --base ref '$BASE'"
    while IFS= read -r f; do files+=("$f"); done \
      < <(changed_files "$DIR" "$BASE" '\.php$' | grep -vE '^(vendor|storage|bootstrap/cache)/|\.blade\.php$')
    if ((${#files[@]} == 0)); then
      echo "lint ok: no changed *.php files vs $BASE"
      return 0
    fi
  fi
  log=$(new_log "$KEY-lint")
  for f in "${files[@]}"; do
    (cd "$DIR" && php -l "$f") >>"$log" 2>&1 || syn=$((syn + 1))
  done
  if [[ -x "$DIR/vendor/bin/pint" ]]; then
    if ((fix)); then (cd "$DIR" && vendor/bin/pint "${files[@]}") >>"$log" 2>&1 || rc=1
    else (cd "$DIR" && vendor/bin/pint --test "${files[@]}") >>"$log" 2>&1 || style=" and pint style issues"; fi
  else
    echo "note: vendor/bin/pint not found, style not checked (syntax only)"
  fi
  if ((syn == 0 && rc == 0)) && [[ -z "$style" ]]; then
    echo "lint ok: ${#files[@]} changed file(s) clean$( ((fix)) && echo ' (--fix applied)')"
  else
    echo "lint FAILED: $syn syntax error(s)$style in ${#files[@]} changed file(s)$( [[ -n "$style" ]] && echo " (scripts/repo.sh $KEY lint --fix${IN:+ --in $IN} writes the style fixes)")"
    { grep -E 'Parse error|Fatal error|^ +⨯|FAIL' "$log" || tail -n 30 "$log"; } | excerpt 40
    rc=1
  fi
  echo "log: $log"
  ((rc == 0))
}

cmd_test() {
  local a args=() log rc summary
  _php_ready; _vendor_ready || return 1
  set -- ${ARGS[@]+"${ARGS[@]}"}
  while (($#)); do
    case $1 in
      --suite) [[ -n "${2:-}" ]] || usage_err "--suite needs a name"; args+=(--testsuite "$2"); shift ;;
      --suite=*) args+=(--testsuite "${1#*=}") ;;
      -*) args+=("$1") ;;
      *) if [[ -e "$DIR/$1" ]]; then args+=("$1"); else args+=(--filter "$1"); fi ;;
    esac
    shift
  done
  log=$(new_log "$KEY-test")
  SECONDS=0
  (cd "$DIR" && run_logged "$log" php artisan test ${args[@]+"${args[@]}"}); rc=$?
  summary=$(strip_ansi <"$log" | grep -E '^ *Tests: ' | tail -1 | sed -E 's/^ *Tests: +//')
  if ((rc == 0)); then
    echo "test ok: ${summary:-passed} (${SECONDS}s)"
  else
    echo "test FAILED: ${summary:-exit $rc}"
    { strip_ansi <"$log" | grep -E '^ +(FAILED|⨯)|Error|Exception' || tail -n 30 "$log"; } | excerpt 40
  fi
  echo "log: $log"
  ((rc == 0))
}

cmd_clean() { _php_ready; _vendor_ready || return 1; step clean php artisan optimize:clear; }

stack_doctor() {
  local have want
  if ! has php; then bad "php not found" "brew install php"; return; fi
  have=$(php -r 'echo PHP_MAJOR_VERSION.".".PHP_MINOR_VERSION;')
  want=$(jq -r '.require.php // empty' "$DIR/composer.json" 2>/dev/null | grep -oE '[0-9]+\.[0-9]+' | head -1)
  if [[ -z "$want" ]] || version_ge "$have" "$want"; then ok "PHP $have (composer.json needs ${want:-?}+)"
  else bad "PHP $have is older than composer.json's $want" "brew install php"; fi
  has composer && ok "$(composer --version 2>/dev/null | head -1 | cut -d' ' -f1-3)" || bad "composer not found" "brew install composer"
  [[ -f "$DIR/vendor/autoload.php" ]] && ok "vendor/ installed" || warn "vendor/ not installed" "scripts/repo.sh $KEY setup"
  # Existence only: the file holds secrets and is never opened here.
  [[ -f "$DIR/.env" ]] && ok ".env present" \
    || bad ".env missing (Laravel reads its database and key settings from it)" "copy .env.example to .env and get the values from a teammate; it holds secrets and is gitignored"
}
