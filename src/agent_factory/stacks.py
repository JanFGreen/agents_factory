"""The repository's stack, read from its build files, picks the checks manifest when the operator named none.

Every language manifest includes the shared layer (``factory/checks/common.yaml``: complexity ratchet, change size,
hygiene and anti-slop rules, SAST), so a repository gets the same language-independent gate whatever it is written
in, plus its language's native tools (tests, types, idiomatic lint). The operator's ``--checks`` always wins.
"""

from __future__ import annotations

import json
from pathlib import Path

DEFAULT = "default"  # Python (pytest + ruff), also the fallback for a repository without a known build file


def _package(repo: Path) -> dict:
    try:
        data = json.loads((repo / "package.json").read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def detect_stack(repo: Path) -> str:
    """The manifest name for the repository's build files (without checking that the manifest exists)."""
    if (repo / "pom.xml").exists():
        return "java"
    if (repo / "build.gradle").exists() or (repo / "build.gradle.kts").exists():
        return "java-gradle"
    if (repo / "package.json").exists():
        deps = {**(_package(repo).get("dependencies") or {}), **(_package(repo).get("devDependencies") or {})}
        if "expo" in deps:
            return "node"
        if "vite" in deps:
            return "vite"
        return "typescript"
    return DEFAULT


def checks_for(repo: Path, checks_dir: Path) -> str:
    """The detected manifest if the factory ships it, else the default."""
    name = detect_stack(repo)
    return name if (checks_dir / f"{name}.yaml").exists() else DEFAULT
