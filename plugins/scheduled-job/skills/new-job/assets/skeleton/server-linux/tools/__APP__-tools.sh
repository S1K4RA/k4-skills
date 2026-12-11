#!/usr/bin/env bash
# Operator actions for __APP__ on Linux, started by the numbered scripts next
# to this one (same set as the Windows .bat tools). Run with sudo.
#
#   on | off | run | health | trial | check | edit
#
# Everything that touches the databases runs through systemd as
# __SVC_ACCOUNT__, with the same logins (systemd credentials) as the timer.
set -euo pipefail

APP=__APP__
JOB=__JOB_KEY__
SVC=__SVC_ACCOUNT__
DIR=__INSTALL_DIR__
UNIT=/etc/systemd/system/$APP.service
LOG="$DIR/logs/$APP-$(TZ=Asia/Jakarta date +%Y%m%d).log"
STATE="$DIR/logs/$APP-state.json"

[[ $EUID -eq 0 ]] || exec sudo "$0" "$@"
c_red=$'\e[31m'; c_green=$'\e[32m'; c_yellow=$'\e[33m'; c_cyan=$'\e[36m'; c_off=$'\e[0m'
confirm() { read -r -p "$1 (y/N) " a; [[ "${a,,}" == y ]]; }

# Runs __APP__ with arguments as the service user, with the unit's logins.
as_service() {
  local props=(-p "User=$SVC" -p "Group=$SVC" -p "WorkingDirectory=$DIR")
  if [[ -f "$UNIT" ]]; then
    while IFS= read -r l; do props+=(-p "$l"); done < <(grep -E '^LoadCredential(Encrypted)?=' "$UNIT" || true)
  fi
  systemd-run --quiet --pipe --wait --collect "${props[@]}" -- "$DIR/$APP" "$@"
}

case "${1:-}" in
  on)
    systemctl enable --now "$APP.timer"
    systemctl list-timers "$APP.timer" --no-pager ;;
  off)
    if systemctl is-active --quiet "$APP.service" "$APP-force.service"; then
      echo "${c_yellow}A run is in progress. Stopping it rolls its database changes back (one transaction).${c_off}"
      confirm "Stop the running job too?" && systemctl stop "$APP.service" "$APP-force.service"
    fi
    systemctl disable --now "$APP.timer"
    echo "${c_yellow}schedule turned off${c_off}" ;;
  run)
    echo "This runs the $JOB job NOW: it writes to the target database."
    echo 'Run "5-trial.sh" first to see exactly what will change.'
    echo 'Force runs even when the job already succeeded this period.'
    unit="$APP.service"; confirm "Force?" && unit="$APP-force.service"
    confirm "Start the job now?" || { echo "Nothing done."; exit 0; }
    seen=$( [[ -f "$LOG" ]] && wc -l <"$LOG" || echo 0 )
    systemctl start --no-block "$unit"
    echo "${c_cyan}running $unit; the log follows (Ctrl+C stops watching, not the job)${c_off}"
    # a Type=oneshot unit is "activating" for as long as the job runs
    sleep 1
    while [[ "$(systemctl show -p ActiveState --value "$unit")" =~ ^(activating|active|reloading)$ ]]; do
      sleep 2
      [[ -f "$LOG" ]] && { tail -n +"$((seen + 1))" "$LOG"; seen=$(wc -l <"$LOG"); }
    done
    [[ -f "$LOG" ]] && tail -n +"$((seen + 1))" "$LOG"
    result=$(systemctl show -p Result --value "$unit")
    if [[ "$result" == success ]]; then echo "${c_green}finished: OK (status 1, or already done this period)${c_off}"
    else echo "${c_red}finished: FAILED ($result), see the lines above${c_off}"; fi ;;
  health)
    echo "${c_cyan}=== $APP health check ===${c_off}"
    echo "Time     : $(TZ=Asia/Jakarta date '+%F %T WIB')"
    echo "Version  : $("$DIR/$APP" version)"
    echo; echo "${c_cyan}--- schedule ---${c_off}"
    systemctl list-timers "$APP.timer" --all --no-pager || true
    echo "Enabled  : $(systemctl is-enabled "$APP.timer" 2>/dev/null || echo no)"
    for u in "$APP.service" "$APP-force.service"; do
      ts=$(systemctl show -p ExecMainExitTimestamp --value "$u")
      [[ -n "$ts" ]] && echo "Last run : $u $(systemctl show -p Result --value "$u") (exit $(systemctl show -p ExecMainStatus --value "$u")), $ts"
    done
    echo; echo "${c_cyan}--- last successful run ---${c_off}"
    [[ -f "$STATE" ]] && cat "$STATE" || echo "${c_yellow}none recorded yet${c_off}"
    echo; echo "${c_cyan}--- newest log ---${c_off}"
    newest=$(ls -1t "$DIR"/logs/"$APP"-2*.log 2>/dev/null | head -n 1 || true)
    if [[ -n "$newest" ]]; then
      echo "File     : $newest ($(wc -l <"$newest") lines)"
      echo "Attempts : $(grep -c '"status":1' "$newest" || true) OK (status 1), $(grep -c '"status":0' "$newest" || true) FAILED (status 0)"
      grep -E '"level":"(WARN|ERROR)"' "$newest" | tail -n 15 || true
    else echo "no log file yet"; fi ;;
  trial)
    echo "${c_cyan}trial: reads the source and the target, shows what a run would change, saves nothing${c_off}"
    echo "Legend:  + insert   ~ update   - skip"
    out="$DIR/logs/trial-$(TZ=Asia/Jakarta date +%Y%m%d-%H%M%S).txt"
    if as_service trial --job "$JOB" --verbose | tee "$out"; then
      chown "$SVC:$SVC" "$out"; echo "${c_green}Trial OK. Report saved: $out${c_off}"
    else rm -f "$out"; echo "${c_red}Trial FAILED (see above). JOB-LOCK-001 means a run is busy.${c_off}"; exit 1; fi ;;
  check)
    as_service check --db ;;
  edit)
    cfg="$DIR/$APP.json"; [[ -f "$cfg" ]] || { echo "create $cfg from $APP.example.json first" >&2; exit 1; }
    bak="$cfg.bak-$(date +%Y%m%d-%H%M%S)"; cp -p "$cfg" "$bak"; echo "backup: $bak"
    "${EDITOR:-nano}" "$cfg"
    if "$DIR/$APP" --config "$cfg" check; then
      confirm "Settings valid. Also test the database logins now?" && as_service check --db || true
    else
      echo "${c_red}The settings are INVALID: the job will not run like this.${c_off}"
      confirm "Restore the backup?" && cp -p "$bak" "$cfg" && echo "restored"
    fi ;;
  *) sed -n '2,8p' "$0" | sed 's/^# \{0,1\}//' >&2; exit 2 ;;
esac
