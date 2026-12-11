#!/usr/bin/env python3
"""Condense probe.py results into a short Markdown summary for judging and
for the report, optionally compared with an earlier run.

  summarize.py RUN.json [RUN2.json ...] [--baseline OLD.json ...] \
               [--accept accepted.json] [--examples 2] [--fail-on-new]

What it prints:
  - run facts per file (mode, requests, cap reached, auth, seed, skipped) and
    the engine's warnings (a rejected token, a token sent over plain http)
  - what the run did not test: endpoints the probes never reached, scope
    checks that proved nothing, routes and parts that got no probes
  - flag counts, then findings grouped by endpoint × probe × flag, worst
    first, each with an example URL (and request body) to replay
  - per-endpoint status histogram, so clean coverage is visible too
  - security headers missing or weak per endpoint, and informational notes
  - accept rules that matched nothing
  - with --baseline: new, fixed and still-failing findings

A finding's identity is (method, path, probe group, flag), where the probe
group drops the concrete value ("edge:query:page=2147483648" → "edge:query:page"),
so the same defect matches across runs and seeds. --fail-on-new exits 1 when
the run has a finding the baseline did not: a regression gate.
"""
import argparse
import importlib.util
import json
import os
import sys
from collections import Counter, defaultdict

# Reuse probe.py's accept rules and flag order, loaded by path so this works
# however the script is invoked (python -I included).
_spec = importlib.util.spec_from_file_location(
    "qc_probe", os.path.join(os.path.dirname(os.path.abspath(__file__)), "probe.py"))
probe = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(probe)

SEVERITY = {name: i for i, name in enumerate(probe.FLAG_ORDER)}
SCOPE_KEYS = ("only", "seed", "authenticated", "allow_writes", "allow_deletes", "values")


def group(label):
    return label.split("=", 1)[0]


def load(paths):
    runs = []
    for p in paths:
        with open(p, encoding="utf-8") as f:
            runs.append((p, json.load(f)))
    return runs


def is_accepted(rules, r, flag, used=None):
    """True when an accept rule covers this flag on this result. `used`
    collects the indexes of the rules that matched something."""
    ep = {"method": r["method"], "path": r["path"]}
    hit = False
    for i, rule in enumerate(rules):
        if probe.accepted(rule, ep, r["probe"], flag):
            hit = True
            if used is not None:
                used.add(i)
    return hit


def findings(runs, rules, used=None):
    """{key: [result, ...]} for every live flag, after accept rules."""
    out = defaultdict(list)
    for _, run in runs:
        for r in run["results"]:
            for f in r.get("accepted_flags", []):
                is_accepted(rules, r, f, used)  # the rule did its job at probe time
            for f in r["flags"]:
                if not is_accepted(rules, r, f, used):
                    out[(r["method"], r["path"], group(r["probe"]), f)].append(r)
    return out


def header_findings(runs, rules, used):
    """({endpoint: [missing header names]}, {endpoint: [issue texts]}, and the
    endpoints whose headers were looked at)."""
    missing, issues, checked = {}, {}, set()
    for _, run in runs:
        for r in run["results"]:
            if "security_headers" not in r:
                continue
            key = (r["method"], r["path"])
            checked.add(key)
            gone = [h for h, v in r["security_headers"].items()
                    if not v and not is_accepted(rules, r, f"missing-header:{h}", used)]
            if gone:
                missing[key] = gone
            texts = [i["text"] for i in r.get("header_issues", [])
                     if not is_accepted(rules, r, f"header-issue:{i['key']}", used)]
            if texts:
                issues[key] = texts
    return missing, issues, sorted(f"`{m} {p}`" for m, p in checked)


def per_item(title, found, everyone, lines):
    """A section with one line per item: every endpoint, most of them (naming
    the exceptions), or the few it applies to."""
    if not found:
        return
    where = defaultdict(list)
    for (method, path), items in sorted(found.items(), key=lambda kv: kv[0][1]):
        for item in items:
            where[item].append(f"`{method} {path}`")
    total = len(everyone)
    lines += ["", f"## {title}", ""]
    for item, eps in sorted(where.items(), key=lambda kv: (-len(kv[1]), kv[0])):
        others = [e for e in everyone if e not in eps]
        if len(eps) == total and total > 1:
            lines.append(f"- {item}: all {total} endpoints checked")
        elif len(eps) > 4 and len(others) <= 4:
            lines.append(f"- {item}: {len(eps)} of {total} endpoints (all but {', '.join(others)})")
        elif len(eps) > 6:
            lines.append(f"- {item}: {len(eps)} of {total} endpoints, e.g. {', '.join(eps[:3])}")
        else:
            lines.append(f"- {item}: {', '.join(eps)}")


def short(text, n):
    text = (text or "").replace("\r", " ").replace("\n", " ").replace("|", "\\|")
    return text if len(text) <= n else text[:n] + "…"


def scope_differences(runs, baseline):
    """Why New / Fixed may be an artefact: the baseline covered something else."""
    before = {}
    for _, run in baseline:
        before.setdefault(run["meta"]["mode"], run["meta"])
    out = []
    for path, run in runs:
        m = run["meta"]
        old = before.get(m["mode"])
        if old is None:
            out.append(f"{os.path.basename(path)}: no baseline for mode {m['mode']}")
            continue
        diff = [f"{k} {old.get(k)!r} → {m.get(k)!r}" for k in SCOPE_KEYS
                if k in old and k in m and old[k] != m[k]]
        if diff:
            out.append(f"{os.path.basename(path)}: " + ", ".join(diff))
    return out


def main():
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("runs", nargs="+", help="probe.py JSON results")
    ap.add_argument("--baseline", nargs="+", default=[], help="earlier results to compare with")
    ap.add_argument("--accept", help="JSON file of accepted findings (probe.py format)")
    ap.add_argument("--examples", type=int, default=1, help="example results per finding")
    ap.add_argument("--fail-on-new", action="store_true",
                    help="exit 1 when there is a finding the baseline did not have")
    args = ap.parse_args()

    rules = []
    if args.accept:
        try:
            rules = probe.load_accept(args.accept)
        except ValueError as e:
            print(f"REFUSED: {e}", file=sys.stderr)
            sys.exit(2)
    runs = load(args.runs)
    used = set()
    found = findings(runs, rules, used)
    lines = ["# QC run summary", ""]

    lines += ["## Runs", "", "| file | mode | requests | endpoints | cap reached | auth | writes | deletes | seed | delay ms | flagged | accepted |",
              "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for path, run in runs:
        m = run["meta"]
        lines.append(f"| {os.path.basename(path)} | {m['mode']} | {m['requests']} | {m['endpoints']} | "
                     f"{'yes' if m.get('cap_reached') else 'no'} | {'yes' if m['authenticated'] else 'no'} | "
                     f"{'on' if m['allow_writes'] else 'off'} | {'on' if m.get('allow_deletes') else 'off'} | "
                     f"{m.get('seed')} | {m.get('delay_ms', 0)} | {m['flagged']} | {m.get('accepted', 0)} |")
    warnings = list(dict.fromkeys(w for _, run in runs for w in run["meta"].get("warnings", [])))
    lines += [""] + [f"**Warning:** {w}" for w in warnings] if warnings else []
    skipped = [s for _, run in runs for s in run["meta"].get("skipped", [])]
    if skipped:
        lines += ["", "Skipped (pass `--value` for these): " + "; ".join(
            f"`{s['method']} {s['path']}` needs {', '.join(s['needs'])}" for s in skipped)]
    if any(run["meta"].get("cap_reached") for _, run in runs):
        lines += ["", "**The request cap was reached:** endpoints after it were not probed. "
                      "Narrow with `--only` rather than raising the cap."]

    gaps = defaultdict(list)
    for _, run in runs:
        for g in run["meta"].get("not_reached", []):
            gaps[(g["method"], g["path"], g["status"], g["reason"])].append(run["meta"]["mode"])
    if gaps:
        lines += ["", "## Not reached", "",
                  "The probes on these endpoints were turned away before the handler, so their "
                  "clean results are **not coverage**:", ""]
        lines += [f"- `{m} {p}` ({', '.join(dict.fromkeys(modes))}): {s}, {reason}"
                  for (m, p, s, reason), modes in sorted(gaps.items(), key=lambda kv: kv[0][1])]
    vague = [i for _, run in runs for i in run["meta"].get("inconclusive", [])]
    if vague:
        lines += ["", "## Inconclusive scope checks", "",
                  "These proved nothing either way and must not be reported as passed:", ""]
        lines += [f"- `{i['method']} {i['path']}`: user A got {i['status_a']}; {i['reason']}"
                  for i in vague]
    unprobed = defaultdict(set)
    for _, run in runs:
        for u in run["meta"].get("unprobed", []):
            unprobed[u["reason"]].add(f"`{u['method']} {u['path']}`")
    if unprobed:
        lines += ["", "## Not probed", ""]
        lines += [f"- {reason}: {', '.join(sorted(eps))}" for reason, eps in sorted(unprobed.items())]

    counts = Counter(k[3] for k, rows in found.items() for _ in rows)
    lines += ["", "## Flags", ""]
    lines += [f"- `{f}`: {n} results" for f, n in
              sorted(counts.items(), key=lambda kv: (SEVERITY.get(kv[0], 99), kv[0]))] or ["- none"]

    lines += ["", "## Findings (one per endpoint × probe × flag, worst first)", ""]
    if not found:
        lines += ["None flagged.", ""]
    for (method, path, grp, f), rows in sorted(
            found.items(), key=lambda kv: (SEVERITY.get(kv[0][3], 99), kv[0][1], kv[0][2])):
        statuses = Counter(str(r["status"]) for r in rows)
        facts = [f"{len(rows)}×", "status " + ", ".join(f"{s}×{n}" for s, n in statuses.most_common())]
        if f == "auth-not-enforced":
            facts.append(f"spec auth: {rows[0].get('auth') or 'unknown'}")
        lines.append(f"### `{f}` — `{method} {path}` — {grp} ({'; '.join(facts)})")
        for r in rows[:args.examples]:
            lines.append(f"- replay: `{method} {short(r['url'], 300)}`")
            if r.get("request_body"):
                lines.append(f"  body: `{short(r['request_body'], 300)}`")
            if r.get("status_a") is not None:
                lines.append(f"  user A status: {r['status_a']}; same body: {r.get('same_body')}")
            if r.get("location"):
                lines.append(f"  location: `{short(r['location'], 200)}`")
            lines.append(f"  expected: {r['expected']}; got: `{short(r['body_snippet'] or r.get('error'), 200)}`")
        lines.append("")

    lines += ["## Coverage by endpoint", "", "| endpoint | requests | statuses | flags |", "|---|---|---|---|"]
    per = defaultdict(list)
    exposure = []
    for _, run in runs:
        for r in run["results"]:
            if r["probe"].startswith("exposure:"):
                exposure.append(r)
            else:
                per[(r["method"], r["path"])].append(r)
    for (method, path), rows in sorted(per.items(), key=lambda kv: kv[0][1]):
        st = Counter(str(r["status"]) for r in rows)
        fl = Counter(f for (m, p, _, f), rs in found.items() if (m, p) == (method, path) for _ in rs)
        lines.append(f"| `{method} {path}` | {len(rows)} | "
                     + ", ".join(f"{s}×{n}" for s, n in st.most_common()) + " | "
                     + (", ".join(f"{f}×{n}" for f, n in fl.most_common()) or "—") + " |")
    if exposure:
        served = sorted({r["path"] for r in exposure if "exposed-internal" in r["flags"]})
        lines += ["", f"Well-known internal paths probed: {len({r['path'] for r in exposure})}; "
                      "served: " + (", ".join(f"`{p}`" for p in served) or "none") + "."]

    missing, issues, checked = header_findings(runs, rules, used)
    per_item("Missing security headers", missing, checked, lines)
    per_item("Header issues", issues, checked, lines)

    notes = Counter((r["method"], r["path"], n) for _, run in runs for r in run["results"]
                    for n in r.get("notes", []))
    if notes:
        lines += ["", "## Notes (not findings on their own)", ""]
        lines += [f"- `{m} {p}`: {n} ({c}×)" for (m, p, n), c in notes.most_common()]

    idle = [rule for i, rule in enumerate(rules) if i not in used]
    if idle:
        lines += ["", "## Unused accept rules", "",
                  "Matched nothing in these runs: stale, or outside this run's scope.", ""]
        lines += ["- `" + rule["flag"] + "`"
                  + (f" on `{rule.get('method', '*')} {rule['path']}`" if rule.get("path") else "")
                  + (f": {rule['reason']}" if rule.get("reason") else "") for rule in idle]
    for w in probe.accept_warnings(rules):
        lines += ["", f"**Warning:** {w}"]

    new = []
    if args.baseline:
        baseline = load(args.baseline)
        before = findings(baseline, rules)
        new = sorted(set(found) - set(before))
        fixed = sorted(set(before) - set(found))
        still = sorted(set(found) & set(before))
        lines += ["", "## Compared with baseline", ""]
        differs = scope_differences(runs, baseline)
        if differs:
            lines += ["**The baseline had a different scope**, so New and Fixed below may only "
                      "reflect what each run probed: " + "; ".join(differs) + ".", ""]
        for title, keys in (("New", new), ("Fixed", fixed), ("Still failing", still)):
            lines.append(f"**{title}** ({len(keys)})")
            lines += [f"- `{f}` — `{m} {p}` — {g}" for m, p, g, f in keys] or ["- none"]
            lines.append("")
        lines.append("A key absent from both runs may simply not have been probed: "
                     "compare runs with the same mode, scope and seed.")

    print("\n".join(lines))
    sys.exit(1 if (args.fail_on_new and new) else 0)


if __name__ == "__main__":
    main()
