"""Expected pain: the plan names what is costly to reverse, and a human reads it before the build, whatever it costs."""

from __future__ import annotations

import subprocess

from ..conftest import plan_reply

MIGRATION = "migrations/0002_farewell_log.sql"


def _tasks() -> list[dict]:
    return [
        {"task_id": "TASK-01", "title": "Greeting ends with !", "requirement_ids": ["REQ-1"], "depends_on": [],
         "file_scope": ["app/greet.py", "tests"], "acceptance": "greeting ends with !", "estimated_minutes": 20},
        {"task_id": "TASK-02", "title": "Farewell and its log table", "requirement_ids": ["REQ-2"], "depends_on": ["TASK-01"],
         "file_scope": ["app/farewell.py", MIGRATION, "tests"], "acceptance": "farewell exists", "estimated_minutes": 20},
    ]


HARD = [{"what": "farewell_log table", "kind": "migration", "task_ids": ["TASK-02"],
         "why": "rows written by every farewell; a later change needs a data migration",
         "chosen": "one row per farewell with a timestamp", "alternatives": ["a counter column: loses the history"]}]


def _plan(hard: list[dict]):
    reply = plan_reply(_tasks())
    reply.envelope["payload"]["hard_to_change"] = hard
    return reply


def test_a_plan_that_hides_a_migration_is_sent_back(make_env):
    # the first plan forgets the migration; the second names it after the controller refused the first
    env = make_env("standard", responders={"factory-plan": [_plan([]), _plan(HARD)]},
                   **{"budget.plan_approval": "required", "budget.auto_approve_below_usd": 1000})
    job = env.submit("Add exclamation greeting and farewell")
    assert env.factory.run(job) == "NEEDS_HUMAN"
    plans = [c for c in env.runtime.calls if c.skill == "factory-plan"]
    assert len(plans) == 2
    assert f"TASK-02 changes {MIGRATION} (migration): name it in hard_to_change" in plans[1].prompt
    assert env.calls("factory-implement") == 0


def test_hard_to_change_decisions_wait_for_a_human_even_below_the_auto_approve_limit(make_env):
    env = make_env("standard", responders={"factory-plan": _plan(HARD)},
                   **{"budget.plan_approval": "required", "budget.auto_approve_below_usd": 1000})
    job = env.submit("Add exclamation greeting and farewell")
    assert env.factory.run(job) == "NEEDS_HUMAN"
    assert env.calls("factory-implement") == 0
    reason = env.store.job(job)["blocked_reason"]
    assert reason.startswith("read the hard-to-change decisions first (1): farewell_log table (migration, TASK-02)")
    assert f"factory plan show {job}" in reason
    est = env.store.job_context(job)["plan_estimate"]
    assert est["estimate_usd"] <= 1000 and est["hard_to_change"][0]["what"] == "farewell_log table"
    # the task that writes the migration never runs on the small model
    assert env.store.job_context(job)["task_difficulty"]["tasks"]["TASK-02"]["difficulty"] != "easy"

    text = env.factory.plan_review(job)
    assert "## Hard to change later" in text and "**farewell_log table** (migration; TASK-02)" in text
    assert "  - considered: a counter column: loses the history" in text
    assert '  TASK_02["TASK-02: Farewell and its log table"]:::hard' in text and "  TASK_01 --> TASK_02" in text
    assert "| TASK-02 ⚠ | Farewell and its log table |" in text

    env.factory.approve_plan(job, None, "tester", "schema read")
    env.factory.resume(job)
    assert env.factory.run(job) == "READY_TO_MERGE"
    change = env.store.job_context(job)["change_id"]
    exported = subprocess.run(["git", "show", f"{env.store.job(job)['branch']}:openspec/changes/{change}/plan-review.md"],
                              cwd=env.repo, capture_output=True, text=True)
    assert "farewell_log table" in exported.stdout, exported.stderr


def test_a_plan_without_one_way_decisions_keeps_the_auto_approve_limit(make_env):
    env = make_env("standard", **{"budget.plan_approval": "required", "budget.auto_approve_below_usd": 1000})
    job = env.submit("Add exclamation greeting and farewell")
    assert env.factory.run(job) == "READY_TO_MERGE"
    assert env.store.job_context(job)["plan_estimate"]["hard_to_change"] == []
    assert "Nothing in this plan is costly to reverse" in env.factory.plan_review(job)


def test_the_switch_turns_the_human_read_off(make_env):
    env = make_env("standard", responders={"factory-plan": _plan(HARD)},
                   **{"budget.plan_approval": "required", "budget.auto_approve_below_usd": 1000, "budget.approve_hard_to_change": False})
    job = env.submit("Add exclamation greeting and farewell")
    assert env.factory.run(job) == "READY_TO_MERGE"
