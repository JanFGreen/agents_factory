"""Copied code (trusted check `duplicates` for repos without their own jscpd setup): no new clone of existing code.

Agents copy what they find instead of reusing it, and the next agent copies the copy. This runs the factory's pinned
jscpd (tools/jscpd, ~150 languages) over the repository and fails on every clone that touches a line the change
added, in either fragment: a pasted block, or new code that repeats an existing one, also with renamed variables.
Clones the change did not touch are legacy and never block. Tests and generated code are not measured.

Usage: duplicates.py --base <sha> --jscpd <binary> [--min-tokens 50]
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from changed import added_lines  # noqa: E402  (the sibling helper: lines a change added)

IGNORE = ["**/node_modules/**", "**/.git/**", "**/dist/**", "**/build/**", "**/target/**", "**/generated/**",
          "**/__generated__/**", "**/tests/**", "**/test/**", "**/e2e/**", "**/*.test.*", "**/*.spec.*", "**/test_*.py",
          "**/*_test.py", "**/conftest.py", "**/*Test.java", "**/*Tests.java", "**/*IT.java", "**/*.min.*", "**/*.lock",
          "**/package-lock.json", "**/openspec/**", "**/*.md", "**/*.json", "**/*.yaml", "**/*.yml", "**/*.svg",
          "**/vendor/**", "**/vendored/**", "**/third_party/**", "**/third-party/**"]  # someone else's code, copied on purpose


def changed_files(base: str) -> list[str]:
    git = lambda *a: subprocess.run(["git", *a], capture_output=True, text=True, check=True).stdout.splitlines()  # noqa: E731
    return sorted(set(git("diff", "--name-only", "--diff-filter=AMR", base) + git("ls-files", "--others", "--exclude-standard")))


def touches(fragment: dict, added: dict[str, set[int] | None]) -> bool:
    path = fragment["name"].removeprefix("./")
    if path not in added:
        return False
    lines = added[path]
    return lines is None or any(fragment["start"] <= n <= fragment["end"] for n in lines)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--base", required=True)
    p.add_argument("--jscpd", required=True)
    p.add_argument("--min-tokens", type=int, default=50)
    args = p.parse_args(argv)
    try:
        added = added_lines(args.base, changed_files(args.base))
    except subprocess.CalledProcessError as exc:
        print(f"duplicates: cannot compare with the job base {args.base}: {exc.stderr.strip()}", file=sys.stderr)
        return 2
    if not added:
        print("duplicates: no changed files")
        return 0
    with tempfile.TemporaryDirectory() as out:
        # --ignore-identifiers: a copy with renamed variables is still a copy (jscpd reports it as "renamed")
        run = subprocess.run([args.jscpd, "--min-tokens", str(args.min_tokens), "--mode", "mild", "--ignore-identifiers",
                              "--reporters", "json", "--output", out, "--ignore", ",".join(IGNORE), "."],
                             capture_output=True, text=True)
        report = Path(out) / "jscpd-report.json"
        if not report.exists():
            print(f"duplicates: jscpd wrote no report (exit {run.returncode}): {run.stderr[-1500:] or run.stdout[-1500:]}")
            return 2
        clones = json.loads(report.read_text()).get("duplicates", [])
    new = [c for c in clones if touches(c["firstFile"], added) or touches(c["secondFile"], added)]
    print(f"duplicates: {len(clones)} clones in the repository, {len(new)} touching lines this change added")
    for c in new:
        a, b = c["firstFile"], c["secondFile"]
        print(f"  {a['name']}:{a['start']}-{a['end']} repeats {b['name']}:{b['start']}-{b['end']} ({c['tokens']} tokens, {c.get('kind', 'exact')})")
    if new:
        print("\nReuse the existing code (call it, or move it into one shared function both places use) instead of"
              " repeating it. Do not reword the copy to dodge the check.")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
