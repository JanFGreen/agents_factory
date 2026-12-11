"""Run a test command that writes one JUnit XML file per test class, and merge them into the runner's report.

Usage: junit.py --out <report> --glob '<pattern>' [--glob ...] -- <command> [args...]

Maven surefire (target/surefire-reports/TEST-*.xml) and Gradle (build/test-results/test/TEST-*.xml) write a file per
class; the trusted runner reads one report. Reports left by an earlier run are deleted first, so only this run's
tests count. The exit code is the command's; no report at all leaves the runner's "report missing" verdict.
"""

from __future__ import annotations

import argparse
import glob
import os
import subprocess
import sys
import xml.etree.ElementTree as ET


def merge(paths: list[str], out: str) -> int:
    root = ET.Element("testsuites")
    for path in sorted(paths):
        try:
            tree = ET.parse(path).getroot()
        except ET.ParseError:
            continue
        root.extend([tree] if tree.tag == "testsuite" else list(tree.iter("testsuite")))
    if len(root):
        ET.ElementTree(root).write(out, encoding="utf-8", xml_declaration=True)
    return len(root)


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if "--" not in argv:
        print("usage: junit.py --out <report> --glob <pattern> -- <command> [args...]", file=sys.stderr)
        return 2
    split = argv.index("--")
    p = argparse.ArgumentParser()
    p.add_argument("--out", required=True)
    p.add_argument("--glob", action="append", required=True)
    args = p.parse_args(argv[:split])
    for pattern in args.glob:
        for stale in glob.glob(pattern, recursive=True):
            os.remove(stale)
    code = subprocess.run(argv[split + 1:]).returncode
    suites = merge([f for pattern in args.glob for f in glob.glob(pattern, recursive=True)], args.out)
    print(f"junit: merged {suites} test suites into the report")
    return code


if __name__ == "__main__":
    sys.exit(main())
