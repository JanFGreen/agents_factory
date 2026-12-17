"""Run a linter on the files a change added or modified (trusted-check helper).

Usage: changed.py --base <sha> --ext .py [--ext .pyi] [--exclude GLOB ...] [--added-lines] -- <command> [args...]

The command gets the changed files with those extensions appended (added, modified, renamed and untracked; deleted
files never), so a repository's legacy code does not block a task. With --added-lines the command's findings
(`path:line:col: ...` lines) count only on lines the change added: a task that touches a legacy file answers for
its own lines, not for the whole file. No such file: nothing to lint, exit 0.
"""

from __future__ import annotations

import argparse
import fnmatch
import re
import subprocess
import sys

FINDING = re.compile(r"^(?P<path>[^\s:][^:]*):(?P<line>\d+):(?:\d+:)?")
HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(?P<start>\d+)(?:,(?P<count>\d+))? @@")


def _git(*args: str) -> list[str]:
    return subprocess.run(["git", *args], capture_output=True, text=True, check=True).stdout.splitlines()


def changed(base: str, exts: tuple[str, ...], exclude: tuple[str, ...] = ()) -> list[str]:
    files = _git("diff", "--name-only", "--diff-filter=AMR", base) + _git("ls-files", "--others", "--exclude-standard")
    return sorted({f for f in files if f.endswith(exts) and not any(fnmatch.fnmatch(f, g) for g in exclude)})


def added_lines(base: str, files: list[str]) -> dict[str, set[int] | None]:
    """Lines each file added since base; None = every line (a file new or untracked since base)."""
    untracked = set(_git("ls-files", "--others", "--exclude-standard"))
    new = set(_git("diff", "--name-only", "--diff-filter=A", base))
    out: dict[str, set[int] | None] = {}
    for path in files:
        if path in untracked or path in new:
            out[path] = None
            continue
        lines: set[int] = set()
        for row in _git("diff", "-U0", base, "--", path):
            if m := HUNK.match(row):
                start, count = int(m["start"]), int(m["count"] if m["count"] is not None else 1)
                lines.update(range(start, start + count))
        out[path] = lines
    return out


def keep_added(output: str, added: dict[str, set[int] | None]) -> tuple[list[str], int]:
    """The finding lines on added code (with the lines that follow each, e.g. a fix hint), and how many were dropped."""
    kept: list[str] = []
    dropped, keeping = 0, True
    for row in output.splitlines():
        m = FINDING.match(row)
        if m is None:
            if keeping and kept:
                kept.append(row)
            continue
        path = m["path"].removeprefix("./")
        lines = added.get(path, set())
        keeping = lines is None or int(m["line"]) in lines
        if keeping:
            kept.append(row)
        else:
            dropped += 1
    return kept, dropped


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if "--" not in argv:
        print("usage: changed.py --base <sha> --ext .py [--added-lines] -- <command> [args...]", file=sys.stderr)
        return 2
    split = argv.index("--")
    p = argparse.ArgumentParser()
    p.add_argument("--base", required=True)
    p.add_argument("--ext", action="append", required=True)
    p.add_argument("--exclude", action="append", default=[], help="glob of changed files not to lint (e.g. tests)")
    p.add_argument("--added-lines", action="store_true")
    args = p.parse_args(argv[:split])
    command = argv[split + 1:]
    try:
        files = changed(args.base, tuple(args.ext), tuple(args.exclude))
        added = added_lines(args.base, files) if args.added_lines else {}
    except subprocess.CalledProcessError as exc:
        print(f"cannot compare with the job base {args.base}: {exc.stderr.strip()}", file=sys.stderr)
        return 2
    if not files:
        print(f"no changed {'/'.join(args.ext)} files")
        return 0
    if not args.added_lines:
        return subprocess.run([*command, *files]).returncode
    run = subprocess.run([*command, *files], capture_output=True, text=True)
    kept, dropped = keep_added(run.stdout, added)
    findings = [row for row in kept if FINDING.match(row)]
    if run.returncode != 0 and not findings and not dropped:  # the tool itself failed: never a pass
        sys.stdout.write(run.stdout)
        sys.stderr.write(run.stderr)
        return run.returncode
    print("\n".join(kept))
    print(f"{len(findings)} findings on added lines" + (f" ({dropped} on unchanged lines not counted)" if dropped else ""))
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
