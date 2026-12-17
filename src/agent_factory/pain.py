"""Expected pain: the parts of a plan that are expensive to change once they are built and used.

A database schema, a migration or a published API contract outlives the feature: data is written in it and other code
or other teams depend on it. A wrong button colour costs one small task to fix. The planner names the hard-to-change
decisions of its plan (`PlanPayload.hard_to_change`) with the options it considered; the controller finds the ones a
file path proves, refuses a plan that leaves one of them unnamed, and asks a human to read them before the build
starts, whatever the cost estimate (`budget.approve_hard_to_change`).

Only paths are judged here, so only what a path proves is detected: a persisted format, an auth model or the choice
of a dependency is the planner's to name and the decomposition reviewer's to check.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from .policy import _MIGRATION, is_test_file
from .schemas import HardToChange, TaskSpec

_DATA_SCHEMA = re.compile(
    r"(^|/)schema\.(prisma|sql|graphql|gql|dbml)$|\.proto$|\.avsc$|(^|/)(db|database)/schema[^/]*$|(^|/)drizzle\.config\.\w+$",
    re.I)
_PUBLIC_CONTRACT = re.compile(r"(^|/)(openapi|swagger|asyncapi)[^/]*\.(ya?ml|json)$|\.graphqls?$", re.I)

DETECTED_KINDS = (("migration", _MIGRATION), ("data_schema", _DATA_SCHEMA), ("public_contract", _PUBLIC_CONTRACT))


def declared(plan: dict | None) -> list[HardToChange]:
    """The hard-to-change items of a stored plan (the trivial path's plan has none)."""
    return [HardToChange.model_validate(item) for item in (plan or {}).get("hard_to_change", [])]


def kind_of(path: str) -> str | None:
    """The hard-to-change kind a path proves, or None."""
    if is_test_file(path):
        return None
    return next((kind for kind, pattern in DETECTED_KINDS if pattern.search(path)), None)


def detect(tasks: Iterable[TaskSpec]) -> list[dict]:
    """Every (task, path) of the plan whose path proves a hard-to-change change."""
    return [{"task_id": t.task_id, "path": p, "kind": k} for t in tasks for p in t.file_scope if (k := kind_of(p))]


def problems(tasks: list[TaskSpec], declared: list[HardToChange]) -> list[str]:
    """What the controller refuses in a plan: a detected change no declared item covers, or an item naming no task."""
    ids = {t.task_id for t in tasks}
    covered = {tid for item in declared for tid in item.task_ids}
    out = [f"{d['task_id']} changes {d['path']} ({d['kind'].replace('_', ' ')}): name it in hard_to_change with why it "
           "is costly to change later, the choice and the options you considered"
           for d in detect(tasks) if d["task_id"] not in covered]
    for item in declared:
        unknown = [tid for tid in item.task_ids if tid not in ids]
        if not item.task_ids or unknown:
            out.append(f"hard_to_change {item.what!r} names {'unknown tasks ' + str(unknown) if unknown else 'no task'}")
    return out


def review(tasks: list[TaskSpec], declared: list[HardToChange]) -> list[dict]:
    """The hard-to-change decisions a human reads before approving the plan: the declared ones, then any detected path
    no declared item covers (a trivial-path task is not planned, so nothing was declared for it)."""
    items = [item.model_dump() for item in declared]
    covered = {tid for item in declared for tid in item.task_ids}
    for d in detect(tasks):
        if d["task_id"] not in covered:
            items.append({"what": d["path"], "kind": d["kind"], "task_ids": [d["task_id"]], "why": "detected by the controller",
                          "chosen": "", "alternatives": []})
    return items
