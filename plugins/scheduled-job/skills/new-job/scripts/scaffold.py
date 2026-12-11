#!/usr/bin/env python3
"""Scaffold a new scheduled job project from the skeleton (seinjob/orgjob design).

Example:
  python3 scaffold.py --target ~/MPM_DEV_2026/hrsync --app hrsync --job employee-sync \
      --description "Copies Orange employees into HRGA" --os windows \
      --schedule "daily 02:00" --secrets inline \
      --source-host 10.10.108.37 --source-db ORANGE_PROD \
      --target-host 10.10.108.49 --target-db MPMHRGA --git

Schedules (times are WIB):
  "daily HH:MM"
  "weekly Mon,Thu HH:MM"
  "monthly 25,26,27 HH:MM"
  "hourly N HH:MM"           every N hours (1-23) starting at HH:MM

Schedule vs period. The schedule is when the OS fires the job; the period is
"one success per ...": a fire in a period that already succeeded is skipped.
--period sets it; the default follows the schedule:
  daily -> daily, hourly -> hourly, weekly with ONE day -> weekly,
  weekly with several days -> daily (each listed day syncs),
  monthly -> monthly from the first day listed (later days are CATCH-UP days:
  they only run when the first day failed or was missed, like seinjob's 1,2,3).
Pass --period daily for monthly days that must each sync, or --period monthly
for weekly days that are only catch-up days.

Secrets:  inline (login inside each DSN, like the deployed report-sein-ahm)
          encrypted (Windows: DPAPI secrets.dat; Linux: systemd encrypted credentials)
          config (plain "credentials" block in the config file)

The script never asks for or writes a real password: the example config holds
placeholders only. Prints the next steps and the TODO(job) markers to fill in.
"""
import argparse
import json
import os
import re
import shutil
import stat
import subprocess
import sys
from pathlib import Path

SKELETON = Path(__file__).resolve().parent.parent / "assets" / "skeleton"
GO_KEYWORDS = {"break", "case", "chan", "const", "continue", "default", "defer", "else", "fallthrough", "for",
               "func", "go", "goto", "if", "import", "interface", "map", "package", "range", "return", "select",
               "struct", "switch", "type", "var"}
DAYS = {"mon": "Monday", "tue": "Tuesday", "wed": "Wednesday", "thu": "Thursday", "fri": "Friday",
        "sat": "Saturday", "sun": "Sunday"}


def fail(msg):
    print(f"scaffold: {msg}", file=sys.stderr)
    sys.exit(2)


def parse_schedule(spec, app_upper, job, limit_hours):
    """Returns (period_kind, month_day, windows_task_entry, oncalendar, text, period_text)."""
    parts = spec.split()
    if not parts:
        fail("empty --schedule")
    kind = parts[0].lower()

    def hhmm(s):
        if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", s):
            fail(f"time must be HH:MM (24h), got {s!r}")
        return s

    base = f"Name='{app_upper} {job}'; Args='run --job {job}'"
    tz = " Asia/Jakarta"
    if kind == "daily" and len(parts) == 2:
        t = hhmm(parts[1])
        return ("Daily", 1, f"@{{{base}; Schedule='Daily'; Time='{t}'; LimitHours={limit_hours}}}",
                f"*-*-* {t}:00{tz}", f"every day at {t}", "one per day")
    if kind == "weekly" and len(parts) == 3:
        days = []
        for d in parts[1].split(","):
            key = d.strip().lower()[:3]
            if key not in DAYS:
                fail(f"unknown weekday {d!r} (Mon,Tue,Wed,Thu,Fri,Sat,Sun)")
            days.append(key)
        t = hhmm(parts[2])
        ps = ",".join(f"'{DAYS[d]}'" for d in days)
        cal = ",".join(d.capitalize() for d in days)
        # Several days a week usually means "sync on each of them": one
        # success per day. One day a week: one success per week.
        period = ("Weekly", "one per week (Monday-Sunday)") if len(days) == 1 else ("Daily", "one per day (each listed day syncs)")
        return (period[0], 1, f"@{{{base}; Schedule='Weekly'; Days=@({ps}); Time='{t}'; LimitHours={limit_hours}}}",
                f"{cal} *-*-* {t}:00{tz}", f"every {', '.join(DAYS[d] for d in days)} at {t}", period[1])
    if kind == "monthly" and len(parts) == 3:
        try:
            mdays = [int(x) for x in parts[1].split(",")]
        except ValueError:
            fail(f"monthly days must be numbers, got {parts[1]!r}")
        if any(d < 1 or d > 28 for d in mdays):
            fail("monthly days must be 1-28 (29-31 don't exist every month)")
        t = hhmm(parts[2])
        first = mdays[0]
        return ("Monthly", first,
                f"@{{{base}; Schedule='MonthlyDays'; DaysOfMonth=@({','.join(map(str, mdays))}); Time='{t}'; LimitHours={limit_hours}}}",
                f"*-*-{','.join(f'{d:02d}' for d in mdays)} {t}:00{tz}",
                f"monthly on day(s) {', '.join(map(str, mdays))} at {t}",
                f"one per month, from day {first} to the day before it next month" + (
                    f" (days {', '.join(map(str, mdays[1:]))} are catch-up days)" if len(mdays) > 1 else ""))
    if kind == "hourly" and len(parts) == 3:
        n = int(parts[1])
        if n < 1 or n > 23:
            fail("hourly N must be 1-23")
        t = hhmm(parts[2])
        lh = min(limit_hours, max(1, n - 1)) if n > 1 else 1
        h, m = t.split(":")
        return ("Hourly", 1,
                f"@{{{base}; Schedule='Hourly'; EveryHours={n}; Time='{t}'; LimitHours={lh}}}",
                f"*-*-* {int(h):02d}/{n}:{m}:00{tz}", f"every {n} hour(s) from {t}", "one per clock hour")
    fail(f"--schedule {spec!r} not understood; see --help")


def example_config(a, app_upper):
    def dsn(side, host, db, inline):
        if inline:
            return (f"server={host};port=1433;user id=<{side} login>;password=<{side} password>;"
                    f"database={db};encrypt=true;TrustServerCertificate=true;app name={a.app}")
        return f"sqlserver://{host}:1433?database={db}&encrypt=true&TrustServerCertificate=true&app+name={a.app}"

    inline = a.secrets == "inline"
    cfg = {
        "source": {"dsn": dsn("source", a.source_host, a.source_db, inline)},
        "target": {"dsn": dsn("target", a.target_host, a.target_db, inline)},
    }
    if not inline:
        cfg["source"]["secretKey"] = "source"
        cfg["target"]["secretKey"] = "target"
    if a.secrets == "config":
        cfg["credentials"] = {
            "source": {"username": "<source login>", "password": "<source password>"},
            "target": {"username": "<target login>", "password": "<target password>"},
        }
    cfg.update({
        "lockDatabase": a.target_db,
        "logTableEnabled": False,
        "logTable": f"{a.target_db}.dbo.{app_upper}_JOBLOG",
        "job": {
            "sourceTable": f"{a.source_db}.dbo.SOURCE_TABLE", "sourceKey": "id", "sourceName": "name",
            "targetTable": f"{a.target_db}.dbo.TARGET_TABLE", "targetKey": "ID", "targetName": "NAME",
        },
        "retry": {"maxAttempts": 3, "backoffMinutes": [5, 15]},
        "lockWaitMinutes": 30,
        "staleRunningHours": 6,
        "logRetentionDays": 90,
        "logLevel": "info",
        "smtp": None,
    })
    return json.dumps(cfg, indent=2) + "\n"


def strip_blocks(text, keep_os, keep_secrets):
    for os_name in ("WINDOWS", "LINUX"):
        # A block with its markers on their own lines; the line break after the
        # closing marker goes too, so no blank line is left behind.
        pat = re.compile(rf"<!-- {os_name} -->\n?(.*?)<!-- /{os_name} -->\n?", re.S)
        text = pat.sub((lambda m: m.group(1)) if os_name == keep_os else "", text)
    for mode in ("inline", "encrypted", "config"):
        pat = re.compile(rf"<!-- SECRETS:{mode} -->\n?(.*?)<!-- /SECRETS:{mode} -->\n?", re.S)
        text = pat.sub((lambda m: m.group(1)) if mode == keep_secrets else "", text)
    return re.sub(r"\n{3,}", "\n\n", text)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--target", required=True, help="new project folder (must not exist or be empty)")
    ap.add_argument("--app", required=True, help="binary/module name, e.g. hrsync")
    ap.add_argument("--job", required=True, help="job key, e.g. employee-sync")
    ap.add_argument("--description", required=True, help="one line: what the job does")
    ap.add_argument("--os", required=True, choices=["windows", "linux"])
    ap.add_argument("--schedule", required=True, help='e.g. "daily 02:00" (see top of file)')
    ap.add_argument("--secrets", required=True, choices=["inline", "encrypted", "config"])
    ap.add_argument("--period", choices=["hourly", "daily", "weekly", "monthly"],
                    help="one success per ...; default follows the schedule (see top of file)")
    ap.add_argument("--install-dir", help=r"default C:\<app> (windows) or /opt/<app> (linux)")
    ap.add_argument("--svc", help="run-as account, default svc-<app>")
    ap.add_argument("--limit-hours", type=int, default=3)
    ap.add_argument("--source-host", default="SOURCE_HOST")
    ap.add_argument("--source-db", default="SOURCE_DB")
    ap.add_argument("--target-host", default="TARGET_HOST")
    ap.add_argument("--target-db", default="TARGET_DB")
    ap.add_argument("--git", action="store_true", help="git init -b main (no commit)")
    a = ap.parse_args()

    if not re.fullmatch(r"[a-z][a-z0-9-]{1,30}", a.app):
        fail("--app: lowercase letters, digits and '-', 2-31 characters, starting with a letter")
    if not re.fullmatch(r"[a-z][a-z0-9-]{1,40}", a.job):
        fail("--job: lowercase kebab-case, e.g. employee-sync")
    for v, n in ((a.source_db, "--source-db"), (a.target_db, "--target-db")):
        if not re.fullmatch(r"[A-Za-z0-9_]+", v):
            fail(f"{n}: a plain database name")
    pkg = re.sub(r"[^a-z0-9]", "", a.job)
    if pkg in GO_KEYWORDS or not pkg or pkg[0].isdigit():
        fail(f"--job {a.job!r} gives the Go package name {pkg!r}, which is not allowed")
    app_upper = re.sub(r"[^A-Z0-9]", "", a.app.upper())
    install = a.install_dir or (f"C:\\{a.app}" if a.os == "windows" else f"/opt/{a.app}")
    svc = a.svc or f"svc-{a.app}"
    desc = a.description.strip().rstrip(".")
    account_desc = f"Runs {a.app} ({desc})"
    if len(account_desc) > 48:
        account_desc = f"Runs {a.app} scheduled job"[:48]

    kind, mday, task_entry, oncal, sched_text, period_text = parse_schedule(a.schedule, app_upper, a.job, a.limit_hours)
    if a.period:
        kind = a.period.capitalize()
        period_text = {
            "Hourly": "one per clock hour", "Daily": "one per day (every fire on a new day syncs)",
            "Weekly": "one per week (Monday-Sunday); later fires in the week are catch-up only",
            "Monthly": f"one per month from day {mday}; later fires in the month are catch-up only",
        }[kind]

    target = Path(a.target).expanduser().resolve()
    if target.exists() and any(target.iterdir()):
        fail(f"{target} exists and is not empty")
    target.mkdir(parents=True, exist_ok=True)

    tokens = {
        "__APPUPPER__": app_upper, "__APP__": a.app, "__JOB_KEY__": a.job, "__JOB_PKG__": pkg,
        "__DESCRIPTION__": desc, "__SVC_ACCOUNT__": svc, "__INSTALL_DIR__": install,
        "__ACCOUNT_DESC__": account_desc.replace("'", "''"), "__TASK_ENTRY__": task_entry,
        "__ONCALENDAR__": oncal, "__SCHEDULE_TEXT__": sched_text, "__PERIOD_TEXT__": period_text,
        "__PERIOD_KIND__": kind, "__MONTH_DAY__": str(mday), "__LIMIT_HOURS__": str(a.limit_hours),
        "__LOG_TABLE__": f"{a.target_db}.dbo.{app_upper}_JOBLOG", "__LOCK_DB__": a.target_db,
        "__GOOS__": a.os, "__EXE__": ".exe" if a.os == "windows" else "",
        "__OS_NAME__": "Windows Server (Task Scheduler)" if a.os == "windows" else "Linux (systemd timer)",
    }
    if a.secrets == "encrypted" and a.os == "linux":
        load = "\n".join(f"LoadCredentialEncrypted={k}:/etc/credstore.encrypted/{a.app}-{k}.cred" for k in ("source", "target"))
    else:
        load = f"# (logins are in {a.app}.json: {'inline in the DSNs' if a.secrets == 'inline' else 'credentials block' if a.secrets == 'config' else 'see README'})"
    tokens["__LOAD_CREDENTIALS__"] = load

    def subst(s):
        for k in sorted(tokens, key=len, reverse=True):  # longest first: __APPUPPER__ before __APP__
            s = s.replace(k, tokens[k])
        return s

    keep = "server-windows" if a.os == "windows" else "server-linux"
    for src in sorted(SKELETON.rglob("*")):
        rel = src.relative_to(SKELETON)
        top = rel.parts[0]
        if top in ("server-windows", "server-linux"):
            if top != keep:
                continue
            rel = Path("server", *rel.parts[1:])
        if rel.name == "gitignore.txt":
            rel = rel.with_name(".gitignore")
        dst = target / subst(str(rel))
        if src.is_dir():
            dst.mkdir(parents=True, exist_ok=True)
            continue
        dst.parent.mkdir(parents=True, exist_ok=True)
        data = src.read_bytes()
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            dst.write_bytes(data)
            continue
        if rel.name == "README.md" and rel.parent == Path("."):
            text = strip_blocks(text, a.os.upper(), a.secrets)
        if rel.name.endswith(".service"):
            text = text.replace("__EXTRA_ARGS__", "")
        text = subst(text)
        crlf = a.os == "windows" and dst.suffix.lower() in (".bat", ".ps1", ".txt") and "server" in rel.parts
        dst.write_bytes(text.replace("\r\n", "\n").replace("\n", "\r\n" if crlf else "\n").encode("utf-8"))

    # Linux: the same service with --force, for the "run now" tool.
    if a.os == "linux":
        svc_file = target / "server" / f"{a.app}.service"
        base = (SKELETON / "server-linux" / "__APP__.service").read_text()
        (target / "server" / f"{a.app}-force.service").write_text(
            subst(base.replace("__EXTRA_ARGS__", " --force").replace("Description=__APP__ (__JOB_KEY__)", "Description=__APP__ (__JOB_KEY__, forced)")))
        for p in list((target / "server").rglob("*.sh")) + [target / "build.sh"]:
            p.chmod(p.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        assert svc_file.exists()
    else:
        (target / "build.sh").chmod(0o755)

    (target / f"{a.app}.example.json").write_text(example_config(a, app_upper))

    left = subprocess.run(["grep", "-rn", "__[A-Z_]*__", str(target)], capture_output=True, text=True).stdout
    left = [l for l in left.splitlines() if "/.git/" not in l]
    if left:
        print("WARNING: unreplaced placeholders:\n  " + "\n  ".join(left[:20]), file=sys.stderr)

    if a.git:
        subprocess.run(["git", "init", "-q", "-b", "main"], cwd=target, check=True)

    todos = subprocess.run(["grep", "-rn", "TODO(job)", str(target)], capture_output=True, text=True).stdout.strip()
    print(f"scaffolded {target}")
    print(f"  app {a.app}, job {a.job} (package {pkg}), {a.os}, {sched_text} WIB, period: {period_text}")
    print(f"  logins: {a.secrets}, run-as {svc}, install {install}")
    print("\nTODO(job) markers to fill in:")
    print("  " + "\n  ".join(todos.splitlines()) if todos else "  none")
    print("\nnext: cd into it, go mod tidy && go test ./... ; implement the rules; ./build.sh 1.0.0")


if __name__ == "__main__":
    main()
