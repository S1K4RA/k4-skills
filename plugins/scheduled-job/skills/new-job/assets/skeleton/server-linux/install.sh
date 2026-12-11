#!/usr/bin/env bash
# Installs __APP__ on this Linux server (run as root, from the folder that
# holds __APP__, __APP__.service, __APP__.timer). Safe to run again.
#
#   sudo ./install.sh                 install/update files, units, permissions
#   sudo ./install.sh --create-user   also create the system user __SVC_ACCOUNT__
#   sudo ./install.sh --enable        also turn the schedule on (start the timer)
#
# Layout: __INSTALL_DIR__ (root:__SVC_ACCOUNT__ 750), logs/ (__SVC_ACCOUNT__ 750),
# __APP__.json (root:__SVC_ACCOUNT__ 640: it may hold inline logins).
set -euo pipefail

APP=__APP__
SVC=__SVC_ACCOUNT__
DIR=__INSTALL_DIR__
SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

[[ $EUID -eq 0 ]] || { echo "run as root: sudo $0 $*" >&2; exit 1; }
create_user=false; enable=false
for a in "$@"; do
  case "$a" in
    --create-user) create_user=true ;;
    --enable) enable=true ;;
    *) sed -n '2,10p' "$0" | sed 's/^# \{0,1\}//' >&2; exit 2 ;;
  esac
done

if ! id -u "$SVC" >/dev/null 2>&1; then
  if $create_user; then
    useradd --system --no-create-home --home-dir "$DIR" --shell /usr/sbin/nologin \
      --comment "Runs $APP" "$SVC"
    echo "created system user $SVC (no login shell, no password)"
  else
    echo "user $SVC does not exist: run again with --create-user" >&2; exit 1
  fi
fi

timedatectl show -p Timezone --value 2>/dev/null | grep -qx 'Asia/Jakarta' ||
  echo "note: server timezone is not Asia/Jakarta; the timer pins Asia/Jakarta itself, log times use WIB anyway."

install -d -o root -g "$SVC" -m 750 "$DIR"
install -d -o "$SVC" -g "$SVC" -m 750 "$DIR/logs"
if [[ "$SRC" != "$DIR" ]]; then
  install -o root -g "$SVC" -m 750 "$SRC/$APP" "$DIR/$APP"
  cp -R "$SRC/tools" "$SRC/db" "$SRC/README.md" "$SRC/SETUP.txt" "$SRC/$APP.example.json" "$DIR/" 2>/dev/null || true
  chown -R root:"$SVC" "$DIR/tools" && chmod 750 "$DIR"/tools/*.sh
fi
if [[ -f "$DIR/$APP.json" ]]; then
  chown root:"$SVC" "$DIR/$APP.json" && chmod 640 "$DIR/$APP.json"
  echo "locked $DIR/$APP.json (root rw, $SVC read)"
else
  echo "note: create $DIR/$APP.json from $APP.example.json, then run this again to lock it."
fi

for u in "$APP.service" "$APP-force.service" "$APP.timer"; do
  [[ -f "$SRC/$u" ]] && install -o root -g root -m 644 "$SRC/$u" "/etc/systemd/system/$u"
done
systemctl daemon-reload
echo "installed units: $APP.service, $APP-force.service, $APP.timer"

if $enable; then
  systemctl enable --now "$APP.timer"
  systemctl list-timers "$APP.timer" --no-pager
else
  echo "schedule not turned on yet: tools/1-schedule-on.sh (after the first trial and run)"
fi
