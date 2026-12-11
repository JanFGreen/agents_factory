"""Complexity ratchet (trusted check `erosion`): a change may not add complex code or make complex code worse.

Unattended agents erode a codebase feature by feature: functions grow branches, arguments and length, and the next
agent copies what it finds (SlopCodeBench: structural erosion rises in most agent trajectories). Lint rules see one
file at one moment; this check compares every function of the changed source files with the same function at the
job base (lizard: Python, TypeScript/JavaScript, Java and ~20 other languages):

- a new function above a limit fails;
- an existing function above a limit fails only if the change made that metric worse (legacy code does not block,
  but it may not grow);
- tests and generated code are not measured.

It always prints the changed files' totals before and after (functions, average complexity, share above the
limit), so the evidence shows the direction of every task. Runs in the sandbox with the factory's interpreter.
"""

from __future__ import annotations

import argparse
import fnmatch
import subprocess
import sys

import lizard
from lizard_languages import get_reader_for

NOT_MEASURED = (
    "tests/*", "test/*", "*/tests/*", "*/test/*", "e2e/*", "*/e2e/*", "src/test/*", "*/src/test/*",
    "*.test.*", "*.spec.*", "*.e2e.*", "test_*.py", "*/test_*.py", "*_test.py", "conftest.py", "*/conftest.py",
    "*Test.java", "*Tests.java", "*IT.java", "*.d.ts", "*.min.js",
    "dist/*", "build/*", "target/*", "node_modules/*", "*/generated/*", "*/__generated__/*",
)
METRICS = (("ccn", "cyclomatic complexity"), ("nloc", "lines of code"), ("params", "parameters"))


def _git(*args: str) -> str:
    return subprocess.run(["git", *args], capture_output=True, text=True, check=True).stdout


def changed_files(base: str) -> list[tuple[str, str | None]]:
    """(path now, path at base or None) for source files added, modified or renamed since base."""
    out: list[tuple[str, str | None]] = []
    for line in _git("diff", "--name-status", "-M", base).splitlines():
        parts = line.split("\t")
        status = parts[0][:1]
        if status in ("A", "M"):
            out.append((parts[1], parts[1] if status == "M" else None))
        elif status == "R":
            out.append((parts[2], parts[1]))
    out += [(p, None) for p in _git("ls-files", "--others", "--exclude-standard").splitlines()]
    return [(p, old) for p, old in out if not any(fnmatch.fnmatch(p, pat) for pat in NOT_MEASURED) and get_reader_for(p)]


def functions(path: str, source: str) -> list[dict]:
    info = lizard.analyze_file.analyze_source_code(path, source)
    return [{"name": f.name, "long_name": f.long_name, "line": f.start_line, "ccn": f.cyclomatic_complexity,
             "nloc": f.nloc, "params": len(f.parameters)} for f in info.function_list]


def _base_source(base: str, path: str | None) -> str:
    if path is None:
        return ""
    try:
        return _git("show", f"{base}:{path}")
    except subprocess.CalledProcessError:
        return ""


def violations(now: list[dict], before: list[dict], limits: dict[str, int]) -> list[tuple[dict, str, int, int, str]]:
    """(function, metric, value, limit, why) for each metric above its limit that is new or got worse."""
    by_long: dict[str, list[dict]] = {}
    by_name: dict[str, list[dict]] = {}
    for f in before:
        by_long.setdefault(f["long_name"], []).append(f)
        by_name.setdefault(f["name"], []).append(f)
    found = []
    for f in now:
        # Same signature, else same name (parameters changed); several candidates (overloads, anonymous callbacks):
        # the change is measured against the most complex of them, so it never blames code it did not make worse.
        same = by_long.get(f["long_name"]) or by_name.get(f["name"]) or []
        for metric, _ in METRICS:
            limit = limits[metric]
            if f[metric] <= limit:
                continue
            if not same:
                found.append((f, metric, f[metric], limit, "new function"))
            elif f[metric] > (was := max(g[metric] for g in same)):
                found.append((f, metric, f[metric], limit, f"was {was} at the job base"))
    return found


def totals(funcs: list[dict], ccn_limit: int) -> str:
    if not funcs:
        return "0 functions"
    high = sum(1 for f in funcs if f["ccn"] > ccn_limit)
    avg = sum(f["ccn"] for f in funcs) / len(funcs)
    nloc = sum(f["nloc"] for f in funcs) / len(funcs)
    return f"{len(funcs)} functions, average complexity {avg:.1f}, {nloc:.1f} lines per function, {high} above complexity {ccn_limit}"


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--base", required=True, help="the job base commit")
    p.add_argument("--ccn", type=int, default=15, help="cyclomatic complexity limit per function")
    p.add_argument("--nloc", type=int, default=120, help="lines of code limit per function (comments and blanks not counted)")
    p.add_argument("--params", type=int, default=6, help="parameter limit per function")
    args = p.parse_args(argv)
    limits = {"ccn": args.ccn, "nloc": args.nloc, "params": args.params}
    try:
        files = changed_files(args.base)
    except subprocess.CalledProcessError as exc:
        print(f"erosion: cannot compare with the job base {args.base}: {exc.stderr.strip()}", file=sys.stderr)
        return 2
    all_now: list[dict] = []
    all_before: list[dict] = []
    problems: list[str] = []
    for path, old in files:
        try:
            with open(path, encoding="utf-8", errors="replace") as fh:
                now = functions(path, fh.read())
        except OSError:
            continue
        before = functions(old or path, _base_source(args.base, old))
        all_now += now
        all_before += before
        for f, metric, value, limit, why in violations(now, before, limits):
            label = dict(METRICS)[metric]
            problems.append(f"{path}:{f['line']}: {f['name']}: {label} {value} > {limit} ({why})")
    print(f"erosion: {len(files)} changed source files")
    print(f"  at the job base: {totals(all_before, args.ccn)}")
    print(f"  after the change: {totals(all_now, args.ccn)}")
    if problems:
        print("\nFunctions above the complexity limits that this change added or made worse:")
        print("\n".join(f"  {line}" for line in problems))
        print("\nSplit them into smaller functions with one job each, remove branches the behaviour does not need, or"
              " group related parameters into one object. Do not move the code into a test or generated path.")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
