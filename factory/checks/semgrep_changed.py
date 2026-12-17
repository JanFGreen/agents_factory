"""Run semgrep on the files a change added or modified and count findings on the lines it added (trusted-check helper).

Usage: semgrep_changed.py --base <sha> --semgrep <bin> --config <rules.yml> [--config ...]

Replaces semgrep's own `--baseline-commit`: on a finding semgrep checks the base out with `git worktree add`, which
writes into the repository's shared `.git`; the sandbox (rightly) refuses that in a job's linked worktree, so semgrep
failed with exit 2 and no output exactly when it had found something (LearnEnglish replay, 2026-12). Here a finding
counts when any line of its match was added by the change (a new `catch {}` under an existing `try` is caught), and
files new since the base count whole. Exit 0 clean, 1 findings, 3 semgrep itself failed (the manifest maps 3 to an
environment error, never to the builder).
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from changed import added_lines, changed  # noqa: E402

TOOL_FAILED = 3


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--base", required=True)
    p.add_argument("--semgrep", required=True)
    p.add_argument("--config", action="append", required=True)
    args = p.parse_args(argv)
    try:
        files = changed(args.base, ("",))
        added = added_lines(args.base, files)
    except subprocess.CalledProcessError as exc:
        print(f"cannot compare with the job base {args.base}: {exc.stderr.strip()}", file=sys.stderr)
        return TOOL_FAILED
    files = [f for f in files if Path(f).is_file()]
    if not files:
        print("no changed files")
        return 0
    configs = [a for c in args.config for a in ("--config", c)]
    run = subprocess.run([args.semgrep, "scan", *configs, "--json", "--metrics=off", "--disable-version-check", "--quiet",
                          "--", *files], capture_output=True, text=True)
    try:
        report = json.loads(run.stdout)
    except json.JSONDecodeError:
        report = None
    errors = [e for e in (report or {}).get("errors", []) if e.get("level", "error") == "error"]
    if report is None or run.returncode not in (0, 1) or errors:
        print(f"semgrep failed (exit {run.returncode})", file=sys.stderr)
        for e in errors[:5]:
            print(f"  {e.get('type')}: {e.get('message', '')[:300]}", file=sys.stderr)
        sys.stderr.write(run.stderr[-2000:])
        return TOOL_FAILED
    kept, dropped = [], 0
    for r in report.get("results", []):
        path = r["path"].removeprefix("./")
        start, end = r["start"]["line"], r["end"]["line"]
        lines = added.get(path, set())
        if lines is None or any(n in lines for n in range(start, end + 1)):
            rule = r["check_id"].rsplit(".", 1)[-1]
            message = " ".join(r["extra"].get("message", "").split())
            kept.append(f"{path}:{start}:{r['start']['col']}: {rule}: {message}")
        else:
            dropped += 1
    print("\n".join(kept))
    print(f"{len(kept)} findings on added lines" + (f" ({dropped} on unchanged lines not counted)" if dropped else ""))
    return 1 if kept else 0


if __name__ == "__main__":
    sys.exit(main())
