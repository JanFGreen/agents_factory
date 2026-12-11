"""Change size and balance (trusted check `change-size`): what a task added and removed, and a limit a reviewer can read.

Slop is asymmetric: a thousand-line change costs an agent almost nothing and costs its reader as much as ever, and
agents are biased towards adding, never towards subtracting. This check prints, for every task, the lines added and
deleted in source, tests and docs (lockfiles and generated files not counted) and the new files, so the evidence shows
whether a task grew the code or simplified it. It fails when the source lines changed exceed the limit: a task that
size cannot be reviewed, and usually carries code the task does not need.
"""

from __future__ import annotations

import argparse
import fnmatch
import subprocess
import sys

TESTS = ("tests/*", "test/*", "*/tests/*", "*/test/*", "e2e/*", "*/e2e/*", "src/test/*", "*/src/test/*", "*.test.*",
         "*.spec.*", "*.e2e.*", "test_*.py", "*/test_*.py", "*_test.py", "conftest.py", "*/conftest.py", "*Test.java",
         "*Tests.java", "*IT.java", "__snapshots__/*", "*/__snapshots__/*", "*.snap")
DOCS = ("*.md", "*.mdx", "*.rst", "*.txt", "docs/*", "*/docs/*", "openspec/*")  # openspec: the job's spec artifacts
# Code a reviewer reads line by line; data and configuration (JSON, YAML, CSV, ...) are reported as "other", unlimited.
CODE = (".py", ".pyi", ".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts", ".vue", ".svelte", ".java", ".kt",
        ".kts", ".scala", ".go", ".rs", ".rb", ".php", ".cs", ".swift", ".c", ".h", ".cc", ".cpp", ".hpp", ".m", ".dart",
        ".lua", ".sh", ".sql", ".css", ".scss", ".less", ".html")
NOT_COUNTED = ("package-lock.json", "*/package-lock.json", "yarn.lock", "pnpm-lock.yaml", "uv.lock", "poetry.lock",
               "Pipfile.lock", "Cargo.lock", "gradle.lockfile", "*.min.js", "*.min.css", "*.svg", "*.map",
               "dist/*", "build/*", "target/*", "*/generated/*", "*/__generated__/*", ".jscpd-baseline.json")


def _git(*args: str) -> str:
    return subprocess.run(["git", *args], capture_output=True, text=True, check=True).stdout


def kind(path: str) -> str | None:
    match = lambda pats: any(fnmatch.fnmatch(path, p) for p in pats)  # noqa: E731
    if match(NOT_COUNTED):
        return None
    if match(TESTS):
        return "tests"
    if match(DOCS):
        return "docs"
    return "source" if path.endswith(CODE) else "other"


def changes(base: str) -> tuple[dict[str, list[int]], list[str]]:
    """{kind: [added, deleted]} and the new files, working tree against base (untracked files included)."""
    sums = {"source": [0, 0], "tests": [0, 0], "docs": [0, 0], "other": [0, 0]}
    new = [line.split("\t")[1] for line in _git("diff", "--name-status", base).splitlines() if line.startswith("A")]
    for line in _git("diff", "--numstat", "-M", base).splitlines():
        added, deleted, path = line.split("\t", 2)
        if " => " in path:  # rename: count it under its new name
            path = path.split(" => ")[-1].replace("}", "").replace("{", "")
        if added == "-" or (k := kind(path)) is None:  # binary or not counted
            continue
        sums[k][0] += int(added)
        sums[k][1] += int(deleted)
    for path in _git("ls-files", "--others", "--exclude-standard").splitlines():
        if (k := kind(path)) is None:
            continue
        new.append(path)
        try:
            with open(path, encoding="utf-8", errors="strict") as fh:
                sums[k][0] += sum(1 for _ in fh)
        except (OSError, UnicodeDecodeError):
            continue
    return sums, sorted(set(new))


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--base", required=True, help="the job base commit")
    p.add_argument("--max-source-lines", type=int, default=1000, help="limit on source lines added + deleted")
    args = p.parse_args(argv)
    try:
        sums, new = changes(args.base)
    except subprocess.CalledProcessError as exc:
        print(f"change-size: cannot compare with the job base {args.base}: {exc.stderr.strip()}", file=sys.stderr)
        return 2
    print("change-size (lines added / deleted; lockfiles and generated files not counted):")
    for k, (added, deleted) in sums.items():
        print(f"  {k}: +{added} / -{deleted} (net {added - deleted:+d})")
    print(f"  new files: {len(new)}" + (f" ({', '.join(new[:10])}{', ...' if len(new) > 10 else ''})" if new else ""))
    changed = sum(sums["source"])
    if changed > args.max_source_lines:
        print(f"\nThis change touches {changed} source lines (limit {args.max_source_lines}): more than a reviewer can"
              " read with care. Remove what the task does not need (speculative options, unused helpers, duplicated"
              " logic, defensive code for cases that cannot happen) and prefer changing existing code to adding new"
              " layers. If the task really needs this much, report that the plan should split it.")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
