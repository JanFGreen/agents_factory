"""Run a linter on the files a change added or modified (trusted-check helper).

Usage: changed.py --base <sha> --ext .py [--ext .pyi] -- <command> [args...]

The command gets the changed files with those extensions appended (added, modified, renamed and untracked; deleted
files never), so a repository's legacy code does not block a task, while every file the task touches meets the rules.
No such file: nothing to lint, exit 0.
"""

from __future__ import annotations

import argparse
import subprocess
import sys


def changed(base: str, exts: tuple[str, ...]) -> list[str]:
    git = lambda *a: subprocess.run(["git", *a], capture_output=True, text=True, check=True).stdout.splitlines()  # noqa: E731
    files = git("diff", "--name-only", "--diff-filter=AMR", base) + git("ls-files", "--others", "--exclude-standard")
    return sorted({f for f in files if f.endswith(exts)})


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if "--" not in argv:
        print("usage: changed.py --base <sha> --ext .py -- <command> [args...]", file=sys.stderr)
        return 2
    split = argv.index("--")
    p = argparse.ArgumentParser()
    p.add_argument("--base", required=True)
    p.add_argument("--ext", action="append", required=True)
    args = p.parse_args(argv[:split])
    command = argv[split + 1:]
    try:
        files = changed(args.base, tuple(args.ext))
    except subprocess.CalledProcessError as exc:
        print(f"cannot compare with the job base {args.base}: {exc.stderr.strip()}", file=sys.stderr)
        return 2
    if not files:
        print(f"no changed {'/'.join(args.ext)} files")
        return 0
    return subprocess.run([*command, *files]).returncode


if __name__ == "__main__":
    sys.exit(main())
