---
name: factory-plan
description: Use in controller state DECOMPOSE, after the selected option and a current spec-evaluation PASS, to produce the design, shared contracts and task DAG for a standard or complex feature.
---

# factory-plan

Follow ../_shared/contract.md
Follow ../_shared/engineering-principles.md
Follow ../_shared/design-direction.md

## Purpose

Turn the AI-selected option and the evaluated spec into an executable plan:
`design.md`, shared contracts, and a DAG of small verifiable leaf tasks plus a
final feature-level acceptance task. Split by outcomes and dependencies, not by
files. The plan is reviewed by `factory-decomposition-review`; you never approve
your own plan. Trivial features do not use this skill (a single task comes from
the micro-spec).

## Required inputs

- Frozen feature snapshot (original request, goal, constraints, acceptance criteria, future directions).
- `decision.json` (selected option) and the current `spec-evaluation.json` PASS with matching `spec_digest`.
- OpenSpec change: `proposal.md`, `specs/**/spec.md`, `intent-map.yaml`, `test-plan.md` if already present.
- Repository map from `factory-repo-map` (modules, commands, trust boundaries).
- `api_map` (when given): the exported signatures and type bodies of every non-test source file,
  extracted by the controller. Plan against it; read a file only for a body or detail it does not show.
- Decomposition policy: `max_depth` 3, `max_leaf_tasks_per_feature` 20, `target_task_minutes` 45.
- `analysis_round_id` and, in rounds 2-3, the open findings of the previous decomposition review.
- `project_notes` (when present): `named_docs`, the documents the request says apply (follow them), and
  `decision_register`, the settled decisions, chosen approaches and "Not doing" lists of earlier features.
  Do not reopen or contradict a settled decision, or build what a feature listed under Not doing, unless
  this request asks for it; then name the conflict in a finding.

## Procedure

1. Verify inputs are current: `inputs.spec_evaluation.spec_digest` equals the snapshot
   `spec_digest`. Mismatch => `UNKNOWN`, do not plan on stale input. The decision and the
   spec-evaluation PASS arrive in `<inputs>` (`decision`, `spec_evaluation`), not as files.
   If the spec itself looks wrong (e.g. a requirement that makes the tests impossible),
   still plan the closest faithful DAG and add a non-blocking finding; do not stop.
2. Spend your analysis where a mistake hurts later (expected pain). A database schema, a migration, a
   persisted file or storage format, a published API or event contract, the auth model, a new dependency or an
   external integration is costly to reverse once data is written in it or other code depends on it: think it
   through, compare options, and name each one in `hard_to_change` (Output). A button label, a layout or an
   internal helper is cheap to change: decide it quickly and move on; a review or a follow-up task fixes it.
   The controller refuses a plan whose task changes a migration, schema or contract file that no `hard_to_change`
   item names, and a human reads the list before the build starts.
3. Design for the selected option only. If it proves unworkable, return `CHANGES`
   with a finding routed to option selection; never switch option silently.
4. Identify shared contracts (API shape, schema, events, config keys) and make each
   a task that precedes all its consumers. In `design.md`, place each new unit in a layer
   (EP-1) and name the pattern for each extension point the request needs (engineering
   principles, "Design patterns"); plan a pattern only for a problem the feature has.
   Name the domain classes and what each one owns (EP-15); where the design is
   functional instead, say why.
5. Build vertical increments early: connect API, data and UI incrementally rather
   than finishing isolated layers. Each leaf task has: one or more `requirement_ids`
   (or a necessary dependency it serves), a short `title` (what it delivers, for the human reading the plan), `inputs`, `outputs`, disjoint `file_scope`,
   `risk`, `estimated_minutes`, an observable `acceptance` and named `verification`.
6. Include, within feature scope: migrations with rollback, seed/test data, error
   paths, observability and docs. Do not add speculative features.
7. Label each leaf with `difficulty` (`easy | medium | hard`, rubric in
   `references/task-schema.md`) and `difficulty_reasons`. The label picks the builder model:
   easy runs on a small model, so an easy task must be atomic (see the reference) and carry
   its contract in the record: exact files, function or component signatures in `outputs`,
   the test cases in `verification`. Split a hard leaf along its contracts; keep it hard only
   with `"indivisible: <why>"` in `difficulty_reasons`. The controller may raise a label
   (structural floor, decision model), never lower it.
8. Use the fewest tasks that keep each leaf within `target_task_minutes`: every task
   pays for a build and a full review round. A feature that one executor can finish
   within the target is exactly one task. Each task owns the tests for its own
   behavior (test files are always in scope for the builder); never plan test-only
   tasks or tasks with an empty `file_scope`. End-to-end acceptance of the whole
   feature against the original request is the controller's FEATURE_ACCEPTANCE stage;
   do not add a separate end-to-end task for it. Green leaf tasks never mark the parent done.
   Never plan deleting a test file or test case: the gate refuses removed tests. When a task removes
   code, its tests are rewritten for the code that replaces it, in the same file or moved with it
   (LearnEnglish F5c: an output "tier.test.ts deleted" cost a refused build).
9. UI: when the spec requires the design direction document (`design.exists` is false), the
   first UI task writes `design.doc`, the tokens module and the shared base components it
   lists; every task that builds a screen `depends_on` it. Screens never define their own
   colors, type sizes or spacing.
10. Mark `parallel_safe_with` only when file scopes and contracts are disjoint and no
   lockfile/API change is shared. Follow `file_scope_rule` from the inputs: list every
   non-test file the task changes, including production callers of a signature or type it
   changes (search for them, or read them from `dependency_map` when the controller gives it: file ->
   the files that import, call or reference it); a task that changes a shared type or signature is not
   parallel-safe with tasks whose files or tests use it.
11. Classify every future direction as `required_now`, `committed_next` or
   `hypothetical`. Build only `required_now`; record `committed_next` as
   `future_constraints` on affected tasks; `hypothetical` is a note only.
12. Check limits: depth <= 3, leaves <= 20. If the feature cannot fit, return
   `BLOCKED` with a staging proposal (epics) in findings; never drop requirements.
13. Self-check before output: acyclic `depends_on`, every requirement covered, every
    referenced task ID exists (see `references/task-schema.md`).

## Revision rounds

With `inputs.revision` (`mode: "patch"`) the decomposition review rejected `previous_plan`, and
`previous_findings` says why. Fix those findings; do not rewrite the plan. With
`inputs.revision.spec_changed` the spec was redrafted since that plan: also patch every task whose
requirement IDs, acceptance or contracts no longer match the current spec.
Return only the tasks you change or add, each in full, in `tasks`; list the tasks you drop in
`removed_task_ids`; set `revision_of` to `inputs.revision.plan_digest`. The controller merges
the patch into the previous plan, and the merged plan is reviewed again. Change an unchanged
task only when a fix needs it, e.g. a renamed contract or a new `depends_on`. Leave
`future_needs` empty to keep the previous ones. When the findings cannot be fixed by a patch,
return a full plan without `revision_of`.

## Output

Envelope per contract, `kind: "plan"`. Payload:

```json
{
  "tasks": [
    {
      "task_id": "TASK-01",
      "title": "History API contract",
      "requirement_ids": ["REQ-1"],
      "depends_on": [],
      "inputs": ["spec:history-api"],
      "outputs": ["history-api-contract-v1"],
      "file_scope": ["src/history/contract.py"],
      "risk": "low",
      "estimated_minutes": 30,
      "acceptance": "Contract schema validates sample responses",
      "difficulty": "easy",
      "difficulty_reasons": ["one file, schema follows src/operations/contract.py"],
      "verification": ["history-contract-test"],
      "parallel_safe_with": [],
      "future_constraints": []
    }
  ],
  "future_needs": [{"description": "History export", "status": "hypothetical"}],
  "hard_to_change": [
    {
      "what": "history API response shape",
      "kind": "public_contract",
      "task_ids": ["TASK-01"],
      "why": "the mobile client caches responses; a renamed field breaks installed app versions",
      "chosen": "cursor pagination with opaque cursor, fields named after the domain model",
      "alternatives": ["offset pagination: simpler, but pages shift while new operations arrive"]
    }
  ]
}
```

- `hard_to_change`: one item per costly-to-reverse decision (`kind`: `migration | data_schema | persisted_format |
  public_contract | dependency | auth_model | external_integration | other`), with the tasks that make it, what
  changing it later would cost, the choice and the options you considered. Empty when nothing is costly to reverse;
  never pad it with cheap decisions: the human reads every item.

- `risk`: `low | medium | high`, never lower than the feature risk floor for that area.
- `PASS`: complete plan, self-check clean. `CHANGES`: the plan cannot be made valid
  from current inputs (e.g. selected option conflicts with the spec) and a finding
  says what upstream artifact must change. `BLOCKED`: limits exceeded or a required
  credential/decision is missing.

## Limits

- Shares the feature budget of max 3 analysis rounds; replanning or adding subtasks
  does not reset the counter or multiply the budget.
- No implementation code; no edits to policy, gates, budgets or evidence.
- No implicit scope change: neither reduce scope to fit limits nor add unrequested
  functionality. No human approval of the plan is requested.
- A 45-minute estimate is a heuristic, not proof of atomicity.
