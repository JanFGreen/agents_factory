"""Codebase erosion over time, and a refactoring request when it crosses a line.

The `erosion` check stops a task from adding complex code, but it never removes any: agents add, they do not
subtract, and nobody steps back to centralise a bad abstraction. `factory erosion` measures the whole repository at
its base branch with the check's own rules (factory/checks/erosion.py), keeps a dated snapshot, shows the trend
since the previous one, and, when the share of complex functions is above the limit or grew, writes a feature request
that refactors the worst functions without changing behaviour (submitted by the operator, like `factory lessons`).
"""

from __future__ import annotations

import fnmatch
import importlib.util
import json
import subprocess
from datetime import date
from pathlib import Path
from types import ModuleType


def measure_module(factory_dir: Path) -> ModuleType:
    """The trusted check's code, so the report and the gate measure the same way."""
    spec = importlib.util.spec_from_file_location("factory_erosion_check", factory_dir / "checks" / "erosion.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def snapshot(repo: Path, ref: str, measure: ModuleType, ccn_limit: int) -> dict:
    """Metrics of every measured source file at ``ref`` (read from git, not the working tree)."""
    from lizard_languages import get_reader_for

    def git(*args: str) -> str:
        return subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, check=True).stdout

    head = git("rev-parse", ref).strip()
    funcs: list[dict] = []
    for path in git("ls-tree", "-r", "--name-only", head).splitlines():
        if any(fnmatch.fnmatch(path, p) for p in measure.NOT_MEASURED) or not get_reader_for(path):
            continue
        try:
            source = git("show", f"{head}:{path}")
        except subprocess.CalledProcessError:
            continue
        funcs += [{**f, "path": path} for f in measure.functions(path, source)]
    high = [f for f in funcs if f["ccn"] > ccn_limit]
    worst = sorted(high, key=lambda f: (-f["ccn"], -f["nloc"]))[:10]
    return {
        "date": date.today().isoformat(), "commit": head, "ccn_limit": ccn_limit, "functions": len(funcs),
        "high": len(high), "high_share": round(len(high) / len(funcs), 4) if funcs else 0.0,
        "avg_ccn": round(sum(f["ccn"] for f in funcs) / len(funcs), 2) if funcs else 0.0,
        "avg_nloc": round(sum(f["nloc"] for f in funcs) / len(funcs), 2) if funcs else 0.0,
        "worst": [{k: f[k] for k in ("path", "line", "name", "ccn", "nloc", "params")} for f in worst],
    }


def previous(history: Path) -> dict | None:
    files = sorted(history.glob("*.json")) if history.exists() else []
    return json.loads(files[-1].read_text()) if files else None


def needs_refactor(now: dict, before: dict | None, max_high_share: float) -> list[str]:
    """Why the repository should get a refactoring feature (empty: it should not)."""
    why = []
    if now["high_share"] > max_high_share:
        why.append(f"{now['high_share']:.1%} of functions are above complexity {now['ccn_limit']} (limit {max_high_share:.0%})")
    if before and before["commit"] != now["commit"] and now["high"] > before["high"]:
        why.append(f"complex functions grew from {before['high']} to {now['high']} since {before['date']}")
    return why if now["worst"] else []


def proposal(repo_id: str, now: dict, why: list[str]) -> dict:
    listed = "\n".join(f"- {f['path']}:{f['line']} {f['name']} (complexity {f['ccn']}, {f['nloc']} lines, {f['params']} parameters)"
                       for f in now["worst"])
    return {
        "feature_id": f"REFACTOR-{now['date']}",
        "repo_id": repo_id,
        "goal": "The most complex functions of the codebase are simpler, and the behaviour is unchanged",
        "original_request": (
            f"The codebase is eroding: {'; '.join(why)}. Refactor these functions so each one is at or below complexity "
            f"{now['ccn_limit']}:\n{listed}\n\n"
            "Split each into smaller functions with one job, remove branches and options nothing uses, merge duplicated "
            "logic into the existing shared code, and delete what has become dead. Prefer removing code to adding "
            "layers: the change should delete more lines than it adds."),
        "acceptance_criteria": [
            f"Every listed function, or each function it was split into, has cyclomatic complexity <= {now['ccn_limit']}",
            "The existing tests pass unchanged; no test is weakened or deleted",
        ],
        "constraints": ["Behaviour does not change: no new feature, no API or UI change",
                        "Only the listed functions and the code they call or duplicate"],
    }
