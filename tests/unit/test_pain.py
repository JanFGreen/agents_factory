"""Which paths prove a hard-to-change decision, and what the controller refuses in a plan."""

from __future__ import annotations

import pytest

from agent_factory import pain
from agent_factory.difficulty import structural_floor
from agent_factory.schemas import HardToChange, TaskSpec


@pytest.mark.parametrize("path,kind", [
    ("migrations/0003_cards.sql", "migration"),
    ("server/db/migrate/20261201_add_plan.ts", "migration"),
    ("src/db/schema.ts", "data_schema"),
    ("prisma/schema.prisma", "data_schema"),
    ("proto/cards.proto", "data_schema"),
    ("api/openapi.yaml", "public_contract"),
    ("schema/cards.graphql", "public_contract"),
    ("src/screens/Settings.tsx", None),
    ("src/domain/schemaVersion.ts", None),   # a module about schemas is not a schema file
    ("package.json", None),                  # a dependency is the planner's to name: a script change is not one
    ("tests/migrations/test_0003.py", None),  # tests are never one-way
])
def test_kind_of(path, kind):
    assert pain.kind_of(path) == kind


def _task(tid: str, *files: str, **kw) -> TaskSpec:
    return TaskSpec(task_id=tid, requirement_ids=["REQ-1"], file_scope=list(files), acceptance="x", **kw)


def test_problems_name_the_unnamed_change_and_a_dangling_item():
    tasks = [_task("TASK-01", "src/app.ts"), _task("TASK-02", "migrations/0002.sql")]
    item = HardToChange(what="cards table", kind="migration", task_ids=["TASK-09"], why="rows")
    assert pain.problems(tasks, [item]) == [
        "TASK-02 changes migrations/0002.sql (migration): name it in hard_to_change with why it is costly to change "
        "later, the choice and the options you considered",
        "hard_to_change 'cards table' names unknown tasks ['TASK-09']",
    ]
    assert pain.problems(tasks, [item.model_copy(update={"task_ids": ["TASK-02"]})]) == []


def test_review_adds_what_was_detected_but_not_declared():
    tasks = [_task("TASK-01", "api/openapi.yaml")]
    assert pain.review(tasks, []) == [{"what": "api/openapi.yaml", "kind": "public_contract", "task_ids": ["TASK-01"],
                                       "why": "detected by the controller", "chosen": "", "alternatives": []}]


def test_a_task_that_writes_a_schema_is_never_easy():
    level, reasons = structural_floor(_task("TASK-01", "src/db/schema.ts", difficulty="easy"))
    assert level == "medium" and "hard to change later: data schema" in reasons
