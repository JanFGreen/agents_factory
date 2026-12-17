# Operations

Run all commands from the root of the factory repo (`factory doctor` looks for
`factory.lock.json` and `tools/openspec/...` relative to the current directory). Pass global flags
**before** the subcommand: `uv run factory --json --data-dir <dir> --factory-dir <dir> <cmd>`.
`--factory-dir` defaults to `$AGENT_FACTORY_DIR` or `factory`.

Exit codes (`cli.py`): `0` ok, `2` usage/configuration error, `3` refusal (`TransitionRefused`, wrong
`--revision`, `--mode` not matching the configuration), `4` job halted (`HALTED`) or no sandbox.

## Installation

```sh
uv sync                        # Python 3.12 (.python-version), dependencies from uv.lock
uv run pytest                  # offline; live tests are skipped
(cd tools/openspec && npm ci)  # only if node_modules is missing; version in factory.lock.json
uv sync --project tools/graphify  # pinned graphify, needed for repos with a knowledge graph or an Obsidian vault
```

The Claude CLI must be installed (`runtime.claude_binary`, default `claude` in `PATH`) and logged in
locally. The factory does not pass an API key through the environment.

## `factory doctor`

Reports: configuration validation and `policy_digest`, `data_dir`, database schema version, sandbox
probe result, path and version of `claude`, `factory.lock.json`, presence of the OpenSpec binary, the
skill list, registered repos, credential information. Exit 4 when the sandbox does not work or `claude`
is missing. Doctor makes no paid model call — working auth is confirmed only by the live smoke
(`AGENT_FACTORY_LIVE=1 uv run pytest tests/live`).

## Registering a repo

```sh
uv run factory init --repo /path/to/repo --mode local [--repo-id app] [--base-branch main] [--checks node]
```

The repo must have `.git` and an `origin` remote (the worktree is created from `origin/<base>` after
`git fetch`). `--mode` must equal `policy.mode` in `factory/config.yaml` — changing the mode is a
configuration change made by the operator. Without `--base-branch` the base branch is determined from
`origin/HEAD` or `ls-remote`. Registry: `data_dir/repos.json`.

`--checks <name>` selects the trusted manifest `factory/checks/<name>.yaml` for the repo. Without it the
stack is detected from the repo's build files (`stacks.py`): `pom.xml` → `java`, `build.gradle[.kts]` →
`java-gradle`, `package.json` with `expo` → `node`, with `vite` → `vite`, otherwise → `typescript`; anything
else (Python, or no known build file) → `default` (pytest + ruff). The name is stored in the job context at `submit`, so a job does not change
its manifest midway; the digest of the `checks/` directory still invalidates results after an edit.
`node.yaml` (vitest + `tsc` + `eslint --max-warnings=0` + `expo export --platform web`) has
`link_from_checkout: ["node_modules"]`: the operator runs `npm ci` in the repo checkout, and each
worktree gets a symlink to those dependencies (checks have no network). The link must be ignored by git
(`node_modules` without a trailing `/`), otherwise the job ends in `BLOCKED_ENV`; a missing directory in
the checkout also gives `BLOCKED_ENV`. Tools cannot write to the linked directory (sandbox), so keep
caches in the repo (e.g. vitest `cacheDir`, `--configLoader runner`). New dependency = the operator
updates the checkout. Node must be in the factory process `PATH` (e.g. `nvm use 24`).

### Shared quality layer (`common.yaml`) and language manifests

Every language manifest has `include: [common]`: the language-independent checks are written once and run
after the manifest's own (native tests, types, idiomatic lint). All of them run offline in the sandbox
and judge only what the change did relative to the job base, so legacy code never blocks a task:

| Check | What it refuses |
|---|---|
| `erosion` (`checks/erosion.py`, lizard: Python, TS/JS, Java and ~20 more) | a new function above cyclomatic complexity 15, 120 lines or 6 parameters, or an existing one made worse on any of them; tests and generated code are not measured. Prints the changed files' totals before and after. |
| `change-size` (`checks/changesize.py`) | more than 1000 changed source lines in a task. Prints lines added/deleted for source, tests, docs and data, and the new files, on every task (lockfiles and generated files not counted). |
| `sast` | semgrep security rules (`semgrep/security.yml`). |
| `hygiene` | `semgrep/hygiene.yml`: debug leftovers, `TODO`, localhost URLs, third-party loads, and anti-slop patterns: swallowed errors (Python, JS/TS, Java), every exception turned into an empty result, `as any`, a bare `@ts-expect-error`/`# type: ignore`/`eslint-disable-next-line`, `@SuppressWarnings("all")`, `printStackTrace()`. |

| `anti-slop` (layer `js.yaml`, TS/JS manifests only) | vendored [dmmulroy/anti-slop](https://github.com/dmmulroy/anti-slop) Oxlint rules (`tools/oxlint`, choice and reasons in `checks/oxlint-slop.jsonc`): a type assertion without a `// SAFETY:` comment, chained assertions, widen-then-assert, `unknown` aliases, `object` parameters, `Reflect.get/apply`, quadratic accumulator copies. Lines the change adds, tests not measured; needs `cd tools/oxlint && npm ci` and the repo's Node 22.18+. |

| `duplicates` (Python and Java manifests; TS repos keep their own jscpd with a baseline) | `checks/duplicates.py` with the factory's pinned jscpd (`tools/jscpd`, `npm ci` there): a clone that touches a line the change added, also with renamed variables (`--ignore-identifiers`); legacy clones, tests and vendored code are not counted. |

`sast` and `hygiene` run semgrep through `checks/semgrep_changed.py`: only the changed files, and a finding counts when
any line of its match was added by the change. Not semgrep's `--baseline-commit`: on a finding it runs
`git worktree add` into the repo's shared `.git`, which the sandbox refuses in a job's linked worktree, so it failed
with exit 2 and no output exactly when it had found something (found by a replay over LearnEnglish, 2026-12). A
check's `env_error_codes` mark exits by which its tool says it failed: an environment error, never a rework.
`sast` rules cover JS/TS, Python and Java (SQL and command injection, deserialization, weak crypto, TLS checks off,
XXE, predictable random for secrets, Spring CSRF off, all actuator endpoints exposed).

`nosemgrep` in an added line is a policy violation like `@ts-ignore`. Language manifests: `default` (Python:
pytest, `ruff` with the factory's `checks/ruff-slop.toml` — SlopCodeBench's curated slop codes plus F, B, UP, SIM;
no repo config is read — counted on the lines the change adds: `UP` catches Python-2 habits such as `%`
formatting, `BLE` blind excepts, `ERA` commented-out code), `typescript` (vitest,
`tsc` if `tsconfig.json`, eslint, jscpd if `.jscpd.json`, licences), `vite`, `node`, and
`java` (Maven, read-only chained repo `m2repo`) and `java-gradle` (Gradle, `GRADLE_RO_DEP_CACHE`). The Java manifests
were run in the sandbox on sample projects (Maven 3.10, Gradle 9.9, JDK 27: unit, Checkstyle, duplicates, sast,
hygiene; each failing on a planted defect), not yet on a real job; their headers say how the operator fills the
offline dependency cache. Java takes `user.home` from the OS account, not `$HOME`, so they pass the check's own empty
home (`{home}`) explicitly: otherwise Maven writes to the operator's `~/.m2` and reads its `settings.xml`.

`factory erosion --repo-id <id> [--write]` measures the whole repo at its base branch with the same rules,
keeps a dated snapshot in `data_dir/erosion/<id>/`, prints the trend and the worst functions, and, when more
than 5% of functions are above the limit (`--max-high-share`) or their number grew since the last snapshot,
writes a refactoring feature request (behaviour unchanged, existing tests unchanged) to submit.

With `merge.human_interaction: on_risk`, `merge.human_review_sample_rate` (config: 0.1) also sends that share
of the candidates no other rule sends to a human, picked by a hash of the job id (stable across resumes).
With `merge.enabled: false` the operator merges by hand and the same policy only advises: at `READY_TO_MERGE`
`factory status` says either "read the change before you merge it (reasons)" or that no review is asked
(event `merge.review_advised`, once per candidate head). The shipped config uses `on_risk`: linters and agent
reviewers are not enough, so a human reads the subset the stakes pick.

### End-to-end tests in the browser (`e2e`, `vite.yaml`)

The `e2e` check runs `playwright test` after `web-build` on every task gate, offline in the sandbox
(localhost only), and only in repositories that have `playwright.config.ts` (`when_exists`; a job that
deletes the config still runs it and fails). The operator enables it once per repo:

```sh
npm i -D @playwright/test
PLAYWRIGHT_BROWSERS_PATH=0 npx playwright install chromium --only-shell   # browsers inside node_modules
```

`playwright.config.ts` takes tests from `e2e/*.e2e.ts` (test files to the scope rule, invisible to
vitest), serves `dist` with `node_modules/.bin/vite preview --configLoader runner --port <port>` as its
`webServer` on a port chosen once per run (parallel lanes; e.g. `4300 + pid % 1000` stored in an
environment variable the workers inherit), and writes `outputDir` to the temp dir, not the worktree.
Add `"e2e": "PLAYWRIGHT_BROWSERS_PATH=0 playwright test"` to `package.json`. Builders then prove a
user-visible criterion or UI finding with an e2e test instead of a hand-made browser script, and it
stays as a regression guard that runs without agents. Reference setup: tic-tac-toe2.

## Submitting and running

```sh
uv run factory submit --file feature.yaml [--repo-id app] [--mode guided|auto]   # or --text "description"
uv run factory run --job job-0123456789ab
uv run factory run [--max-jobs N]                            # active jobs one by one; --queue changes nothing
```

YAML file (`features.FeatureFile`, unknown fields rejected): only `original_request` is required;
optional are `feature_id`, `repo_id` (must match the selected repo), `goal`, `constraints`,
`acceptance_criteria`, `future_directions`. No `feature_id` → `FEAT-<8 hex of the content
hash>`. (`workflow.yaml: feature_input.required_fields` is validated, but the code does not enforce
it.) Resubmitting identical content returns the existing active job; changed content for the same
`feature_id` creates a new revision and a new job. `--issue` is not supported.

### Spec mode: `guided` or `auto` (`spec`)

At `submit` you choose who settles the product decisions the request leaves open (limits, default
behavior, who can do what, what happens on error, visual direction). Without `--mode` the CLI asks in
the terminal; without a terminal it uses `spec.default_mode` (default `guided`).

- `guided` (an interview): intake returns up to `spec.max_decisions` (7) decisions, each with options
  and a proposed answer. The job stops in `NEEDS_INFO` before classification and analysis (cost:
  intake only). When an answer differs from its proposal, intake runs again with the settled answers
  and asks only what they opened, up to `spec.interview_rounds` (3) rounds in all; accepted proposals
  end the interview (the agent predicted the answers). `--skip` ends it at once: the agent settles
  the rest (`source: delegated`).
- `auto`: proposed answers are accepted as assumptions (`source: assumed`) and the job does not stop,
  unless a decision is `critical`.

A `critical` decision is asked in every mode, also after `--skip`: security or permissions, data loss
or migration, payments or plans, privacy, irreversible changes, requirements that contradict each
other. Intake looks up facts in the repository, its docs and vault itself and asks only what the
operator alone knows.

```sh
uv run factory status --job <id>                    # decisions: id, question, proposal, answer
uv run factory decide <id>                          # in the terminal: question by question (Enter = proposal, number = option)
uv run factory decide <id> --answer Q-1="text" --answer Q-3="..." [--accept-proposed | --skip]
```

After the last answer `decide` resumes the job (`factory run --job <id>`). The answers go into
`feature.decisions` of all subsequent stages: a human answer (`human`, `accepted`) is binding like the
request text — the spec maps it to a requirement (`source: decision:Q-n`), and the spec evaluator
blocks when it is missing or contradicted. An assumption (`assumed`, `delegated`) is only a default.
The `COMPLEXITY_ASSESSMENT` guard refuses the transition while any decision is awaiting an answer.

### Split proposal

When a request bundles several features that are each testable on their own, intake proposes
`scope_split` (2-5 parts in build order). The controller asks it as a `critical` decision in every
mode, before classification and analysis. Accepting the split cancels the job and writes each part
as a feature file in `<data_dir>/splits/<job>/<feature-id>-A.yaml`, `-B.yaml`...; `factory status`
lists the `factory submit` commands. "Keep it as one feature" goes on as before.

### Decision register and documents the request names (`spec.decisions_dir`)

At integration the controller writes `docs/decisions/<feature-id>.md` into the job branch: the
settled decisions with their source, the chosen approach, "Not doing" (intake's `not_doing` plus
future directions that are not built now) and "Goal beyond the goal": the outcome the request serves
and up to 3 next features intake proposes toward it (`outcome`; proposals for the operator, never part
of this job's spec or plan). Intake, options, spec author, planner and decomposition
review get `project_notes`:

- `named_docs`: tracked documents the request names by path (`docs/PRODUCT.md`) or as a vault
  `[[wikilink]]`, which the request says apply;
- `decision_register`: the notes of earlier features. A settled decision is not reopened, and
  nothing listed under Not doing is built, unless the request asks for it; a conflict is a finding.

Both together are capped at `spec.notes_max_chars` (40000); a truncated document tells the agent to
read the file.

`factory run` ends at a terminal state, a halted state, or at `READY_TO_MERGE` when
`merge.enabled: false` (result accepted locally on the `factory/<job-id>` branch, without merge).

## Status and diagnosis

```sh
uv run factory --json status [--job <id>]
uv run factory inspect <id>                       # + last 50 events, findings, results
uv run factory feature classify <feature-id>
uv run factory feature inspect-analysis <feature-id>
uv run factory verify <id>                        # re-verify result signatures and hashes
```

`status` fields: `state`, `path`, `risk`, `blocked_reason`, `head_sha`, `base_sha`, `analysis_rounds`
(`used/limit`), `build_attempts`, `budget {limit, committed, spent}`, `tasks`, `last_checkpoint`
(handoff artifact id), `next_step`, `criteria_digest` (only in `AWAITING_HUMAN_MERGE`, otherwise `null`).

| `state` | `next_step` (from `cli._next_step`) | What to do |
|---|---|---|
| `ANALYSIS_LIMIT_REACHED` | inspect-analysis, raise-limit with a reason, or reject | `feature inspect-analysis`, then `feature raise-limit` and `resume`, or `cancel` |
| `BUDGET_EXHAUSTED` | raise the budget with a reason, `resume` | see "Budget" |
| `BLOCKED_ENV` | fix the environment per `blocked_reason`, `resume` | e.g. missing tool, baseline FAIL, missing skill, agent run `failed`; `resume` works only when `resume_state` = `BUILD_TASK` (see "Resuming") |
| `NEEDS_INFO` | new feature revision | fix the file and `submit` again; the old job stays in `NEEDS_INFO` (cancel it) |
| `NEEDS_HUMAN` | read `blocked_reason`; `resume` or `cancel` | `guard refused: …` = stale evidence (see "Changing and reverting a factory change") |
| `AWAITING_HUMAN_MERGE` | `approve|reject|rework --revision <digest>` | |
| `READY_TO_MERGE` | merge disabled | check the branch; enable `merge.enabled` in the configuration if you want a merge |

`blocked_reason` is the exact reason from `StageBlocked`/the exception (e.g. `guard for REVIEW refused: gate result
is stale for head_sha`, `reserving $1.50 for build would exceed ...`).

## Resuming

```sh
uv run factory resume <id>
```

Restores the `resume_state` saved at the halt and immediately calls `run`. Round, attempt and budget
counters are not reset. The transition must be legal (`legal()`), otherwise exit 3; the target state's
guard is not checked on resume, only on the next transition. For a state that is not halted the
command changes nothing and only starts `run`.

Known limitation: from `BLOCKED_ENV` the only legal return is to `BUILD_TASK`, and from `NEEDS_INFO`
only to `INTAKE`. A job halted in `BLOCKED_ENV` from another state (e.g. baseline in `SINGLE_TASK_READY`,
gate `ERROR_ENV` in `CHECKS`, missing handler in `MERGING`) cannot be resumed with `resume`
(`cannot resume BLOCKED_ENV -> …`) — what remains is `cancel` and a fresh `submit`. Details in
`state-machine.md`.

## Analysis round limit

```sh
uv run factory feature raise-limit <feature-id> --analysis-rounds 5 --reason "..."
uv run factory resume <job-id>
```

The new limit must be higher than the current one; a reason is required; event `analysis.limit_raised`.
`raise-limit` does not start the job; `resume` does. The next round starts at the stage the stopped
round would have retried (a rejected plan is patched at `DECOMPOSE`, a rejected spec is redrafted at
`OPTION_SELECTED`), not from options. A plan is patched even when the spec was redrafted since; the
planner and the decomposition review then get `revision.spec_changed` and recheck every task.

## Analysis cost guards (`workflow.analysis`, `workflow.decomposition`)

Code defaults in `config.py`, not in `workflow.yaml` (the yaml is in the policy digest).

- `decomposition.revise_by_patch` (on): a plan the decomposition review rejected, for the same spec,
  is patched rather than rewritten. The planner gets `revision: {mode: patch, plan_digest}` and returns
  only changed and new tasks (`revision_of`, `removed_task_ids`). The controller merges them into the
  previous plan (event `plan.revised`). The next review gets `revision` (`changed`, `added`, `removed`,
  `previous_findings`) and checks the previous findings and the touched tasks, not the whole plan.
  A full plan without `revision_of` still replaces the old one. A `revision_of` that names another
  plan stops the job (`NEEDS_INFO`).
- `analysis.api_map` (on), `api_map_max_chars` (60000): the options draft, spec evaluation, planner
  and decomposition review get `api_map`. It holds the exported signatures and type bodies of every
  non-test source file (`repomap.py`: TS/JS `export …`, Python public `def`/`class`). Files past the
  cap are listed in `omitted`. Without it the planner read whole files for their signatures, which
  costs cache writes on Opus (LearnEnglish F5b: 18 files, about 128k tokens).

## Budget

```sh
uv run factory budget raise <job-id> --to 40 --reason "reason for the raise"
uv run factory resume <job-id>
```

`budgets.raise_budget`: the new limit must be higher than the current one, a reason is required, actor = `$USER`,
event `budget.raised`. An agent cannot raise the limit.

## Cancelling

```sh
uv run factory cancel <id>
```

`CANCELLING` → stop live agent processes (SIGTERM, then SIGKILL of the group) → `CANCELLED`,
`active=0`. The worktree stays (remove it with `cleanup`).

## Human decision at merge

Active only with `merge.enabled: true` and `human_interaction` = `before_merge` or `on_risk`.
`--revision` is the `criteria_digest` = digest of `{head, base, spec_digest, policy_digest}` of the current
candidate. Get it from `uv run factory --json status --job <id>` (field `criteria_digest`).
`on_risk` asks for a human on high risk, on a change of `auth`, `secrets`, `dependency` or `migration`, and on a
diff above 1500 changed lines (`merge.human_review_triggers`, `merge.human_review_max_changed_lines`;
see state-machine.md). `status` also carries `needs_you`, the dashboard's "Needs you" block: what is asked and
what each offered action does.

```sh
uv run factory approve <id> --revision <digest>
uv run factory reject  <id> --revision <digest> --reason "..."
uv run factory rework  <id> --file feedback.md --revision <digest>
```

Stale `--revision` → exit 3. An approval whose digest no longer matches (new commit, new base,
spec or policy change) is invalidated (`approval.invalidated`). Rework passes the file contents to the
builder's `human_feedback` and returns to `BUILD_TASK` of the last task. All three commands require
`--revision`.

## Pausing

```sh
uv run factory pause <id>                              # at the next safe point
uv run factory pause <id> --after TASK-16,TASK-17      # build just these tasks, then pause
uv run factory resume <id> --only TASK-16,TASK-17      # the same when resuming (also `run --job <id> --only ...`)
uv run factory pause <id> --clear                      # withdraw a pause that has not taken effect
```

A pause never kills an agent: running calls finish, nothing new starts, then the job is `PAUSED`. A
plain pause halts at the next step boundary. With a task list, only those tasks are built: lanes and
the sequential build skip every other ready task, and the job pauses once the listed tasks are accepted
or failed, before feature acceptance. `resume` clears the pause (event `state.resumed` after
`pause.requested`). In `run` and `resume`, the first Ctrl-C or SIGTERM is such a pause. A second one
ends the job's agent runs at once (`os.killpg`). Then run `factory recover --all` before `resume`.

**Subscription limit.** Every Claude run reports the fill of the plan's windows (`rate_limit_event`:
5 hours, 7 days). The controller keeps the last report in `data_dir/plan-usage.json`, and once a window
reaches `execution.plan_pause_at` (default 0.95; `null` turns it off) every job pauses the same way, with
the window and its reset time as the reason, so no run stops half way at 100%. A `resume` before the reset
pauses again at once; after it the job goes on.

**Memory.** Before an agent starts, the controller reads free memory (macOS `kern.memorystatus_level` and the
kernel's pressure level, Linux `MemAvailable`). Below `execution.min_free_memory_percent` (default 10; 0 turns it
off) or at critical pressure the call waits (event `memory.waiting`). After `memory_wait_seconds` (default 600)
the job stops in BLOCKED_ENV with the numbers. An agent killed at full swap costs more than the wait.

**Interrupted runs go on.** When the same call (same prompt digest) ran before and ended without a result
(stalled, killed, lost, rejected by the API), the next run continues it instead of starting over. On Claude
it resumes the session (`--resume`, with the full sandbox policy of a new call). A second interruption, or
another runtime or model, starts a fresh session. A builder is then told that the working directory still
holds its edits. A run that had done nothing yet (no assistant event in its log) starts fresh. Event
`agent.continued`.

## Library docs for the builder (Context7, off by default)

With `docs: {context7: true}` in config.yaml the controller reads which declared dependencies (package.json,
pyproject.toml) the task's existing files import. For up to `docs.max_libraries` of them (default 3) it fetches
docs from context7.com (`docs.max_tokens`, default 3000; optional `CONTEXT7_API_KEY`). The docs are cached per
installed version in `data_dir/context7/` and go to the builder as `library_docs`, untrusted data next to
`installed_version`. Only dependency names leave the machine, never code. Agents get no network for this: the
controller fetches. A failing service is skipped, never blocking.

## Production signals (`factory collect`)

```sh
SENTRY_AUTH_TOKEN=... uv run factory collect --repo-id <id> --sentry <org>/<project> [--since 2026-11-05T00:00:00Z]
uv run factory collect --repo-id <id> --file errors.json [--since ...]   # an export from any tool
```

The controller reads the unresolved error groups (Sentry API, or a JSON list `{id, title, culprit, count, users,
first_seen, last_seen, link}`). It scrubs personal data in code: e-mails, IPs, UUIDs, JWTs, `token=`/`password=`
values, phone-like numbers. Each group is then sorted against the ledger of earlier runs
(`data_dir/collect/<repo-id>/ledger.json`) and the release time `--since`:

- `regressed`: quiet before, seen again after the release;
- `new`;
- `ongoing`: seen after the release;
- `quiet`: not seen since the release, probably fixed.

The report (`report-<time>.md`) lists them in that order. No agent reads raw telemetry and nothing starts a job: the
operator turns what matters into `factory submit`. A source that cannot be read stops the command with exit 4
("source unavailable"); it is never shown as an empty report.

## GitHub status mirror (one way)

```sh
uv run factory mirror <id> --github owner/name
```

Creates or updates one issue per job (label `agent-factory`). The issue shows the state, the tasks with their
attempts, the budget, the "Needs you" asks and the next step. No code, diff or findings go out. The text is
written by the controller through the outbox (`github.mirror`, reconciled after a lost response). A terminal
state closes the issue. The factory never reads the issue back: a comment there is not an approval and not
input. It needs `policy.external_messages: true`; otherwise the command refuses (exit 3) and nothing is sent.
It uses the operator's `gh` login in the controller process, never in the sandbox. Do not use it for a repo
that must not have a GitHub copy (LearnEnglish).

## Recovery after a crash

```sh
uv run factory recover --all
```

For each active job (`recovery.recover_job`): verify result signatures → check that the worktree
exists and is on `factory/<job-id>` → live agent processes are kept for adoption, dead ones are marked
`lost` → release expired leases of dead owners → reconcile the outbox (`lookup` before
retrying; a confirmed merge in `MERGING` → `MERGED`, `active=0` and `_post_merge_cleanup`) →
release orphaned budget reservations. `actions`/`problems` report in JSON. Then
`factory run --job <id>`.

A run that was killed or lost before it reported its cost is charged to its reservation
(`Factory.charge_dead_attempt`, also on `cancel` and when a lane pool is recovered). Earlier its
reservation was released, so the run cost nothing in the books. The cost comes from the run's
event log (`adapters/claude.py::estimate_from_log`): the exact `total_cost_usd` when a result event
exists. Otherwise each assistant message's input and cache tokens count once, and the output is
estimated at 1.8 visible characters per token. Measured against reported costs, the estimate came
to 0.97x for Opus and 1.03x for Sonnet. Prices are in `INPUT_PRICE_PER_MTOK`. A model without a
price, or a run without a log, is charged the full reservation. The usage row keeps
`cost_known = 0` and `source = recovery:<runtime>`.

## Cleanup

```sh
uv run factory cleanup <id> --dry-run
uv run factory cleanup <id>
```

`git worktree remove` without `--force`; a worktree with uncommitted changes is kept (error).
The `factory/<job-id>` branch is deleted only with `git branch -d` and only when the job is `MERGED`. After
a successful merge cleanup runs automatically (`_post_merge_cleanup`); a cleanup error produces the event
`cleanup.warning`, and the state stays `MERGED`.

## Factory eval

```sh
uv run factory eval --suite tests/evals/dev.yaml --profile full|single-agent
```

`evals.run_suite`: each task from the suite file (`tests/evals/dev.yaml`: 20 tasks in the categories
simple-fix, regression, crud, api, ui, auth, migration, incomplete) gets a fresh copy of the fixture
(`tests/fixtures/repos/greeter`) with a local bare remote, its own `state.db` and `data_dir` in
`data_dir/evals/<suite>-<profile>-<id>/`. `full` runs the whole factory, `single-agent` a single
`factory-implement` call without analysis or review. Success is decided by the golden tests from the suite file,
added to a scratch copy of the final tree (without `.git`) and run by `TrustedRunner` in the
sandbox. Report (`report.json`): `success`, `false_accepts`, `false_rejects`, cost, median time,
and per task: final state, golden result, cost, attempts, rounds. With n < 30 the report marks the result as
a pilot. The command makes real, paid Claude calls. Results: `acceptance-report.md`.

## Feature walkthrough (UX at acceptance)

Live finding (tic-tac-toe): the task UI reviews judged single screens and passed a game whose
settings sat below the fold on a phone, whose next round took two clicks, whose board jumped by
about 68px at start, and whose result said "X" instead of "You". A checked option under the pointer
was also hard to read. So when the job has a `ui` surface and a served build, feature acceptance
first runs one UI review in `mode: feature` (`_feature_ui_review`). Besides the screen checks, the
reviewer must deliver:

- `flows` (at least two): the first run on a phone and the action the user repeats most, with
  every step, the number of actions and screenshots;
- `first_screen`: at 360x640 before scrolling, the primary action **and** the choices it needs;
- `layout_shifts`: the main element measured with `getBoundingClientRect()` before and after each
  state change;
- `interaction_states`: hover and focus (and checked, checked+hover, checked+focus for selectable
  controls), with contrast measured from computed colors.

A walkthrough that leaves a part out is inconclusive and re-runs with a note saying what is
missing. Measurements over the limits in `config.yaml → design` (`max_layout_shift_px: 8`,
`min_text_contrast: 4.5`, `min_indicator_contrast: 3.0`) and a first screen without the needed
choices become blocking `CTRL-*` findings. The walkthrough then returns `CHANGES` and the owner
task is rebuilt. The guard into INTEGRATION requires a current PASS of the walkthrough
(`feature_ui_required`). Heuristic H2 now asks for people's names ("You", "Computer") rather than
tokens ("X", "O"). `DESIGN.md` gains a "First screen and stability" section, and the focus ring
must reach 3:1 on the checked background too.

### Defects older than the feature

The walkthrough may mark a finding as pre-existing (`pre_existing` with the finding's
`location.path`, or `pre_existing_path` on a measurement). The controller accepts the claim only
when that file exists at the job base, the job did not change it, and (with a code graph) it uses
no file the job changed. An accepted claim becomes a non-blocking `[pre-existing]` follow-up: no
task goes back to rework, and the defect is listed under "Known defects" in the feature's decision
note. A refused claim stays blocking (`ui_feature.pre_existing` event: `set_aside`, `refused`).

## Failure modes, probes and the second look at findings

Live finding (tic-tac-toe): an external review found four defects the factory reviewers passed.
A retry duplicated a saved result, a hung request blocked saving, focus on a checked option was
invisible, and the typed nickname was lost after visiting the leaderboard. The code reviewer had
reported the last one, but rated it `low`. Three controls address this class:

- **Failure-mode table (code review).** The controller finds the diff's effect sites itself
  (`policy.effect_sites`: network calls, request handlers, persistent writes, browser storage,
  timers). For every such file the code review must fill `failure_modes`: `timeout`,
  `cancellation`, `retry_idempotent`, `lost_response`, `double_submit`, `unmount_or_navigation`
  and `partial_failure`, each `PASS | FAIL | NOT_APPLICABLE` with evidence
  (`code-review/references/failure-modes.md`). A missing file makes the review inconclusive
  (`code_review.inconclusive`), and it re-runs with a controller note.
- **Probes.** For those reviews the reviewer gets a writable, disposable copy of the candidate
  (`data_dir/probes/…`, Bash, and the repo's `test_command`) and may prove a `FAIL` with a probe
  test. The controller re-runs every named probe in the trusted runner. A probe that fails there
  makes its finding blocking (at least `medium`) and the review `CHANGES`. A probe that passes
  changes nothing. Probes are stored as `probe` artifacts (event `review.probes`), and the copy
  is removed afterwards.
- **Severity rubric** (`_shared/contract.md`): lost, duplicated or wrong user data and a stuck
  user are blocking, whatever the size of the fix.
- **Second look at acceptance.** Feature acceptance (product-verify) gets every open non-blocking
  finding (`open_findings`) and may list confirmed user-facing defects in `payload.escalate`.
  The controller accepts only findings that are on record, makes them blocking, sets acceptance
  to `CHANGES` and reopens the finding's task (event `findings.escalated`). An escalation is
  sticky: a later review may close the finding but cannot rate it non-blocking again.
- **Production readiness and legal exposure (code review).** The code reviewer acts as the lead
  the builders report to (`code-review/references/production-and-legal.md`). It checks for debug
  leftovers, hard-coded environment and missing input limits. It also checks the legal exposure
  the diff adds: licences of new dependencies, copied code and assets; personal data collected,
  logged or sent to third parties (including CDN fonts and scripts); storage and tracking without
  consent; accessibility of new controls (European Accessibility Act, WCAG 2.1 AA); user content
  shown to others; product claims. A legal-exposure finding is at least `medium` and blocking
  (severity table in `_shared/contract.md`). When the answer needs an operator decision (a
  licence policy, a legal basis), the finding names that decision.
- **Deterministic hygiene and licences (gate).** Two trusted checks (`hygiene` in the shared layer
  `checks/common.yaml`, `licenses` in `checks/node.yaml` and `checks/vite.yaml`) move what the prompts ask for into code. `hygiene` (semgrep,
  `checks/semgrep/hygiene.yml`, only lines the change adds) refuses `console.log/debug/trace`
  outside tests, debugger statements, `TODO/FIXME/XXX/HACK`, hard-coded `localhost` URLs and
  scripts, styles, fonts or images loaded from a third-party server (each visit sends the user's
  IP there). `licenses` (`checks/licenses.py`, offline) reads `package-lock.json`: every shipped
  package needs a licence from `checks/licenses.json`; a package without one fails; build tools
  (`dev`) fail only for licences that bind their users (AGPL, SSPL, BUSL...). An operator
  decision goes into the repository's protected `.license-exceptions.json`
  (`{"package": "reason"}`).
- **Self-review is required.** A passing builder envelope whose handoff has no `Self-review:`
  line is rejected by the validator and sent back once with a note.
- **Escaped defects (`factory defect`).** A defect found after merge is recorded against the
  job that shipped it: `factory defect report <job> --area failure-mode --location
  src/ui/leaderboard-api.ts:24 --problem "a hung request blocks saving" --missed-by code-review`.
  `factory defect list [--repo PATH]` shows the escapes and their rate per review and per merged
  job (event `defect.escaped`). Every later planner, test designer and reviewer of the same
  repository gets the last 20 as `past_escapes` and checks the change for the same class first
  (`_shared/contract.md`, "Past escapes").
- **Senior bar (builder).** Before the handoff the builder re-reads its whole diff as a senior
  engineer reviewing a stranger's pull request (`implement/references/senior-bar.md`): names,
  no clever code, one source of truth, no leftovers, deliberate failure paths, comments that say
  why, consistency with the surrounding code, tests of behaviour, no unrelated changes. The
  handoff's `Self-review:` line says what the re-read changed, never a self-assessment.

## Proof by a run (`review.proof_required`)

Measured on LearnEnglish F1-F6c: none of the 89 blocking findings of code-review (29) and
test-adequacy (60) came with a run, and each cost a task attempt. A `low` or `medium` finding of
the reviews in `review.proof_required` (default: both) now blocks only when a run proves it:

- **code-review.** Every review gets the probe workspace, not only reviews with effect sites. A
  probe test named in `failure_modes[].probe` or `payload.probes` (`{finding_id, path}`) that fails
  in the trusted runner proves its finding.
- **test-adequacy.** A missed fault is proven by a mutation: the reviewer names `{finding_id, path,
  find, replace}` in `payload.mutations` (`find` occurs once, never in a test file). The controller
  applies each mutation to a fresh copy of the candidate (at most `review.max_mutations`, default
  4) and runs the unit check. `SURVIVED` (the tests pass with the defect) proves the finding,
  `KILLED` refutes it, a malformed one is `INVALID`. Event `review.mutations`, artifacts `mutation`.
- **No proof needed:** `high` and `critical` findings, the controller's own (`CTRL-…`), findings on
  a test file the task changed (a weakened test or a bad fixture is visible in the diff), and
  findings feature acceptance escalated.
- **Unproven** findings stay on record as open, non-blocking follow-ups with the prefix
  `[unproven: no run showed it]` (event `findings.unproven`); feature acceptance can still escalate
  one. A proven finding stays blocking in later rounds of the task until it is fixed (ctx
  `proven_findings`).

Set `review.proof_required: []` to go back to blocking on the reviewer's word.

## Recurring defects (`factory lessons`)

A defect class that reviews keep finding belongs in the trusted gate, where the builder sees it
before any review. `agent_factory.lessons` groups the findings of a repository by class (matchers
over the finding text: `contrast`, `target-size`, `layout-shift`, `focus-ring`, `first-screen`;
more in `lessons.classes` as name -> regex). A class found in `lessons.min_jobs` jobs (default 3) is
recurring.

- `factory lessons --repo-id learnenglish` lists the classes. `--write` writes one feature request
  per class to `data_dir/lessons/<repo>/<class>.yaml`, with past findings as examples. The request
  asks for a check in the existing test command, preferring a design that makes the defect impossible
  over a test, and a test over a written rule, proven on a fixture that reproduces a past finding.
  Submitting it is the operator's decision.
- **Rule table.** The checks manifest pairs each enforced class with its check:

  ```yaml
  lessons:
    contrast: {check: unit, since: 2026-11-10, note: "src/theme/contrast.test.ts"}
  ```

  An enforced class is listed again only when a finding of the class turns up after `since`: the
  check does not catch it. The table is not part of the manifest digest, so adding a row keeps
  the results of running jobs current.
- **Builder.** Until a class is enforced (and when it repeats after), `factory-implement` gets it as
  `recurring_defects` with two examples and checks its change for it before the handoff.

## Dashboard

```sh
nvm use 24                                   # actions run the factory with this process's PATH
uv run factory dashboard [--port 8765] [--read-only]
# open http://127.0.0.1:8765
```

Live view (refreshes every 3–5 s, without reloading the page):

- **job list** in groups: "Needs you" (halted states), "Running", "Ready to merge", "Finished";
  each with task progress and budget;
- **job**: state, path, risk, goal; KPIs (spent / budget with the estimate marker, tasks, attempts,
  time); **task graph** (columns by dependency, state color, attempts, cost; selecting a task
  shows the verdicts of all reviews, criteria, files and open findings); cost per role;
  **screenshots** from browser reviews; findings (open / blocking / all); event timeline;
  background run log.

Actions (without `--read-only`), each is the same CLI command as in the terminal (`dashboard/actions.py`,
fixed argv list, no shell), so the controller's guards work unchanged:

| Button | Command | Mode |
|---|---|---|
| Save answers / Accept all proposals / Skip the interview | `factory decide <id> --answer Q-n=… / --accept-proposed / --skip` | immediate |
| Approve plan and build | `factory plan approve <id> --budget X`, then `resume` | immediate + background |
| Raise budget and resume | `factory budget raise <id> --to X --reason …`, then `resume` | immediate + background |
| Run / Resume | `factory run --job <id>` / `factory resume <id>` | background (`caffeinate -i` on macOS) |
| Approve merge / Reject | `factory approve|reject <id> --revision <digest>` | background |
| Cancel job | `factory cancel <id>` | immediate |
| Retry TASK-NN (decision window) | `factory task retry <id> <task> --attempts N --reason …` | immediate |
| Raise the attempt cap (decision window) | `factory attempts raise <id> --to N --reason …` | immediate |
| Reopen the job (decision window) | `factory reopen <id> --reason …` | immediate |

**What the factory asks of you.** A job waiting for the operator shows "Needs your decision" in the
job list and a banner on the job page, with the questions in plain words (`data.human`: which task
failed and what it holds up, whether the remaining tasks fit in the budget, which cap was reached).
"Open decision", or selecting a FAILED task in the graph, opens a window with: proposals prefilled
from the state (retry the task with N attempts, raise the budget to an amount computed from the
cost per accepted task so far, raise the attempt cap, resume, cancel), a "Your decision" field and
"Resume the job afterwards". For a retry, the field starts with the expected fixes of the task's
open blocking findings; what you write there is the `--reason`, and the builder reads it as the
operator's instruction. Below it are the blocking findings (problem and expected fix), the
non-blocking ones collapsed, the controller message and the earlier decisions on the job with their
notes. The proposals are suggestions only: each runs the CLI command in the table above, and the
controller still refuses what it does not allow.

Background runs: one per job at a time; log in `data_dir/dashboard/runs/`. A controller refusal
(exit 3) comes back as a message, not as success.

Security: `127.0.0.1` only; the `Host` header must point to localhost (DNS rebinding);
POST requires a token generated at server start (in the page) and this server's `Origin` (CSRF);
CSP `script-src 'self'`, no external scripts; data is inserted only as text. Of the artifacts, only
screenshots are served. `/job/<id>` and `/plain` are pages without JavaScript.

## Backup and restore

Stop `factory run` before the backup or use the SQLite backup API (safe with WAL):

```sh
D=~/.local/share/agent-factory
sqlite3 "$D/state.db" ".backup '$BACKUP/state.db'"
# or through the Python API (same as Store.conn.backup):
# uv run python -c "import sqlite3; sqlite3.connect('$D/state.db').backup(sqlite3.connect('$BACKUP/state.db'))"
rsync -a "$D/artifacts/" "$BACKUP/artifacts/"
cp -p "$D/keys/evidence.key" "$BACKUP/keys/"   # without the key no result will pass verification
cp -p "$D/repos.json" "$BACKUP/"
```

The `evidence.key` key is a secret — store the backup with `0600` permissions. Restore: stop the
controller, restore `state.db` (remove old `-wal`/`-shm`), `artifacts/`, `keys/`, `repos.json`, then
run `factory recover --all` and `factory verify <id>` for active jobs. Worktrees (`data_dir/worktrees`)
are Git data — restore them from the `factory/<job-id>` branches in the target repo or from a copy of the directory; recover
reports a missing worktree as a problem.

## Retention

There is no automatic retention. Artifacts, agent logs (`agent-logs/`), runner scratch (`runs/`) and
events grow without limit. Logs may contain data from the repo — clean them up manually after jobs finish
(delete artifacts referenced by `results` only together with their rows, otherwise `verify` reports an error).

## Changing and reverting a factory change

A change to the controller, policy, checks or skills is a separate change in the factory repo (tests + review), not
part of an application job. Revert: `git revert <commit>` in the factory repo and `uv run pytest`.

Effects on running jobs:

- `policy_digest` = digest of the contents of `config.yaml` + `models.yaml` + `workflow.yaml` + `selection.yaml`. Any change
  (including a role's model) makes stale all results that depend on `policy_digest` (that is,
  practically all of them). A revert restores exactly the previous digest, so results from before the change
  are current again, and results produced under the faulty configuration become stale.
- A change to `factory/checks/` or `factory/skills/` changes `checks_digest` (computed live by
  `Controller.checks_digest()`), so it invalidates `gate`, review, acceptance and integration results. A job in
  `REVIEW` with a stale gate returns to `CHECKS` and reruns the checks without a rebuild. Analysis results
  (spec, decomposition) do not depend on `checks_digest`.
- `factory/prompts/` and `environment_digest` (frozen at `INTAKE`) invalidate nothing.
- When a guard rejects a transition because of stale evidence, the job moves to `NEEDS_HUMAN` with
  `blocked_reason = "guard refused: …"`. For analysis results after a policy change there is no path
  for re-evaluation (`resume` repeats the refusal) — workaround: `cancel` and a fresh `submit`.

## Plan cost estimate and approval (`budget.plan_approval`)

After the plan (or micro-spec) is accepted, the controller computes an estimate (`estimate.py`): per task
`rounds × (builder + reviewers [+ ui-review for UI files])` plus feature verification, from factory
history (average call cost per role, average number of attempts per accepted task; ≥ 5 samples),
otherwise from default values. Backtest on LearnEnglish: −20%…+25% relative to the actual cost.
The job stops in `NEEDS_HUMAN` with the amount, the basis and a suggested limit (25% margin + reserve for
verification), unless the estimate is ≤ `auto_approve_below_usd`. The `BUILD_TASK` guard requires an approval
for the current `plan_digest` — a new plan requires a new approval.

```sh
uv run factory --json status --job <id>            # plan_estimate field
uv run factory plan show <id> [--out plan.md]      # the plan to read: hard-to-change decisions, task graph, tasks
uv run factory plan approve <id> [--budget 60]     # sets the job limit (default: the suggested one)
uv run factory resume <id>
```

### Expected pain (`pain.py`, `budget.approve_hard_to_change`)

Human attention goes where a mistake is costly to reverse. The planner names each such decision of its plan in
`hard_to_change` (`migration`, `data_schema`, `persisted_format`, `public_contract`, `dependency`, `auth_model`,
`external_integration`, `other`), with the tasks that make it, what a later change would cost, the choice and the
options considered; cheap, reversible details (copy, layout, internal helpers) it decides quickly. Then:

- the controller refuses a plan whose task changes a migration, schema (`schema.prisma`, `db/schema.ts`, `.proto`…)
  or published contract file (`openapi.yaml`, `.graphql`) that no item names (an analysis round goes back to the
  planner); the decomposition review judges the rest (persisted formats, auth, dependencies) — checklist point 9;
- a task that changes such a file is at least `medium` difficulty: it never runs on the small model;
- a plan with any hard-to-change item waits for `factory plan approve` even below `auto_approve_below_usd`; the
  stop reason lists the items first, and the dashboard shows them above the approve button
  (`approve_hard_to_change: false` turns this off);
- `factory plan show` renders the plan for reading: the items, a Mermaid task graph (drawn by GitHub, Obsidian and
  VS Code; one-way tasks outlined in red) and a table with each task's title, difficulty, risk, dependencies and files.
  The same page is exported as `openspec/changes/<id>/plan-review.md`. Tasks carry a short `title` for this.

## Knowledge graph and Obsidian vault (`knowledge.py`)

A repository opts in by tracking `graphify-out/graph.json` (graphify) and/or a folder with `.obsidian/`
(an Obsidian vault). Then the controller, not a prompt:

- **plans with it**: before the decomposition review it builds a fresh code graph offline in the sandbox
  (`graphify extract --code-only`, outside the worktree) and gives the reviewer and each builder `dependents`:
  per file in a task's `file_scope`, the files that import, call or reference it. Planner, reviewer and builder
  also get `knowledge` (the graph report and the vaults);
- **keeps it current at integration** (mandatory): `graphify update` rebuilds the code graph; when the job changed
  docs (`.md/.mdx/.txt/.rst`, the exported spec included) the docs are re-extracted with the small model
  (haiku, graphify's own recommendation; the per-repo extraction cache in `<data_dir>/knowledge/cache/<repo>` keeps it to
  the changed files); communities are named again (haiku); the graph is exported into `<vault>/graph/` with
  `GRAPH_REPORT.md`. The folder is emptied first: an export over the previous one left notes numbered by an older
  graph, and their links broke (LearnEnglish F6a). The result is committed as `factory: refresh knowledge graph and
  Obsidian vault` (event `knowledge.refreshed`);
- **holds the vault to its links**: a `[[wikilink]]` in a hand-written vault note that names no file of the vault
  sends the job back to rework with the list of broken links. A broken link in the generated `<vault>/graph/` notes
  stops the job in `BLOCKED_ENV`: no builder may edit them, so a rework cannot fix it.

Fail-closed: a repo with a graph or a vault and no pinned graphify, a graphify error, or a model call that graphify
degraded to placeholders stops the job in `BLOCKED_ENV` instead of merging a stale graph. Model calls run with the
agents' sandbox policy (the claude CLI's own login), everything else with network `none`.

## A task that exhausted its attempts

An attempt whose agent run died (a killed process, no agent slot: `BLOCKED_ENV`) or that the budget refused before
the builder ran is given back, so `resume` repeats it instead of charging the task.

The feature as a whole has a build-attempt limit: `max_build_attempts_per_feature` (workflow.yaml) or two per planned
task, whichever is higher. Reaching it halts the job in `NEEDS_HUMAN` with its accepted tasks kept:

```sh
uv run factory attempts raise <id> --to 50 --reason "..."   # event build_attempts.raised
uv run factory resume <id>
uv run factory reopen <id> --reason "..."  # only a job an older controller FAILED for this cap -> NEEDS_HUMAN
```

`factory task retry --reason` reaches the builder as `operator_note`: say how to fix the task within its scope.

The task moves to `FAILED` on its own: its rejected attempts are reverted from the job branch (patch stored as an artifact),
and independent tasks keep building. When nothing is left to build, the job waits in `NEEDS_HUMAN`
with a list of failed, blocked and accepted tasks.

```sh
uv run factory inspect <id>                                        # task findings
uv run factory task retry <id> TASK-04 --attempts 1 --reason "..."  # more attempts (1-3)
uv run factory resume <id>
```

`--allow-file PATH` lets the task change a file outside its `file_scope`. `task retry` also reopens an
ACCEPTED task while the job is halted in the build or at feature acceptance (`factory pause --after` stops before
acceptance). Use it for one fix that spans tasks: feature acceptance would route its defects to one owner task per
round. The reopened task builds and is reviewed again, then the job goes back to feature acceptance.

## Rebuild and review-loop guards (`workflow.implementation`)

Measured on LearnEnglish F4-F5a, where one task cost $30 in six review rounds. The defaults live in `config.py`,
not in `workflow.yaml`. That file's text is part of the policy digest, and adding keys to it would make the evidence of every
running job stale. Set a key in `workflow.yaml` to override it.

- `gate_fixups_per_attempt` (default 1): a gate that refuses an attempt (`FAIL_CODE` or a `FAIL_POLICY` such as a file
  outside the scope) first gets a narrow builder pass in the same attempt. The pass gets `gate_fixup` in its inputs and
  runs on `gate_fixup_model`. Then the checks run again. Event `gate.fixup`. `TIMEOUT` and rewritten history never get one.
- Every builder gets `file_scope_rule` with a self-check: compare `git status` with `file_scope` before handing over.
- A task whose UI review found no touched screen on show (`touched_screens_rendered: false`) is not UI-reviewed again.
  That holds until it touches a new UI file or has an open blocking UI finding. Event `ui_review.skipped`.
- `demote_medium_after_review_rounds` (default 3): from the next round on, low and medium findings of code review, test
  adequacy and UI review become open, non-blocking follow-ups with the prefix `[follow-up after N review rounds]`.
  Event `findings.demoted`. High and critical findings, security review and product verification still block. Feature
  acceptance sees the open follow-ups and can make a user-facing one blocking again.

## Review cost (`review`)

Task reviews run in tiers (`review.tiers`): CHANGES in the first tier (code, test adequacy,
UI) skips the expensive product-verify and security-review in that attempt; they run once the tier passes.
Tasks of jobs whose risk is in `cheaper_models_for_risk` (default `low`) get cheaper reviewers
(`cheaper_models`); feature acceptance and integration always use the full role bindings.

Guards measured on LearnEnglish F5a. There, an Opus code review cost $1.30 a round, and reviewers re-read the first 60k
characters of a 256k feature diff. The defaults live in `config.py`, as with the build guards above.

- `task_diff_only` (default on): task reviewers get the diff of the task's own attempts (`diff_base_sha`). The files that
  earlier, accepted tasks of the feature changed arrive only as a list in `other_feature_files`, and only effect sites in the
  task's files need a failure-mode table. Security inputs and triage still use the whole feature's files.
- `fix_check_reviews` (default code review and test adequacy): when the last review of a task asked for changes and the
  new head builds on the reviewed one, the next round is a fix check. The reviewer gets `review_mode: fix_check`,
  `previous_review` (its open findings), `fix_delta` (the change since the reviewed head) and `task_files`, but not the
  full diff. A new low or medium finding outside the delta becomes an open, non-blocking follow-up with the prefix
  `[follow-up: outside the fix delta]` (event `findings.outside_delta`). High and critical findings still block. After a
  failed task, or when the history was rewritten, the next review is a full one again.
- `lighter_models` and `lighter_models_for_difficulty` (default `code_reviewer: claude-sonnet-5-5` for easy and medium
  tasks): these tasks and every fix-check round get the lighter model at any risk. A hard task's first round keeps the
  role binding. Event `review.routed`.
- `repeat_round_models` (default Sonnet for `spec_evaluator`, `planner`, `decomposition_reviewer`): a round that redoes
  a rejected one runs these roles on the lighter model. That means the spec evaluation of a redraft (there are
  previous findings), the planner's patch of its plan and the review of that patch. The first round keeps the
  role binding. Event `analysis.routed`.
- Rework in a parallel lane builds on the rejected attempt. The lane starts at the attempt's head,
  rebased onto the current job head when other tasks landed meanwhile (event `lanes.rework_continued`).
  The job context's `review_head_alias` maps the reviewed head to the moved one, so the next code and
  test reviews are fix-check rounds. A conflicting
  rebase starts from the job head as before (`lanes.rework_restarted`). After a `FAIL_POLICY`, a
  requeue (another lane won), a failed task or `task retry`, the next attempt starts fresh. A review
  that passed while another one asked for changes also reviews only the delta in the next round.
- `execution.short_cache_for_read_only` (default on): read-only claude calls run with `FORCE_PROMPT_CACHING_5M=1`, so the
  CLI writes a 5-minute prompt cache instead of a 1-hour one. Read-only calls are reviewers, analysis and planning. A
  5-minute write costs 1.25x the input price, a 1-hour write 2x. Builders keep the 1-hour cache, because a long test run
  between two of their turns would let a 5-minute cache expire.

## Security: tools, triggers, deduplication (`review.security`)

Deterministic checks run before the agent review:

- **secret scan** in the policy gate (`policy.py::scan_secrets`), always on, no dependencies.
  It blocks secret files (`.env`, `*.pem`, `*.key`, `credentials.json`; `.env.example` templates
  pass) and key-shaped literals: private key, AWS, GitHub, OpenAI/Anthropic, Google,
  Slack, Stripe live, JWT, and outside tests also `password = "<random value>"`. The result is FAIL_POLICY
  with the file and line. The value never goes into evidence;
- **`sast`** (shared layer `common.yaml`, every language manifest): pinned semgrep (`tools/semgrep`, `uv sync --project tools/semgrep`)
  with the local rules `factory/checks/semgrep/security.yml`. Works offline, with no network in the sandbox,
  `--metrics=off`. With `--baseline-commit {base_sha}` it reports only code added by the job.
  The rules cover eval, command and SQL injection, HTML sinks (XSS), weak randomness and password hashes,
  unverified JWT, disabled TLS and open redirect. Without the program, a repo with `sast` stops in BLOCKED_ENV
  (`factory doctor` → `sast.present`). Another manifest adds the same check;
- **`npm audit` is not a check**: the gate has no network, and `package.json` and the lockfile are protected,
  so a new dependency and its audit are done by the operator.

Agent review:

- **per task: baseline** on the model `review_models.security_baseline` (Sonnet). The controller passes
  `security_triggers` from the actual diff (`auth`, `secrets`, `endpoint`, `sql`, `outbound-request`,
  `html-sink`, `process-exec`, `file-upload`, `webhook`, `crypto`, `dependency`, `sensitive-path`)
  and `known_findings`. The reviewer checks the threats of those triggers, not the whole threat model;
- **once per feature: full analysis** (role `security_reviewer`, Opus) of the whole diff before acceptance,
  when there was a trigger or high risk (`feature_review: on_trigger`; `always`/`off`). CHANGES reopens
  the task whose `file_scope` covers the finding's file. The guard for the transition to INTEGRATION requires
  a current PASS of this review;
- **triage in the controller**: a finding in a file outside the diff never blocks (prefix `[outside this
  diff]`), and a finding another task has already reported (same path, ≥60% of the same words, not
  `fixed`) is skipped. A CHANGES that had only such findings becomes PASS. Event:
  `findings.triaged`. Code review gets the same triage against other tasks' code-review findings
  (its `known_findings` input), with "outside the diff" meaning outside this task's changes;
- `full_per_task_for_risk: [high]` restores a full review of every task for high risk.

## Engineering principles and quality checks (`_shared/engineering-principles.md`)

Concrete rules instead of SOLID/DRY/KISS slogans: each has an ID (`EP-1`…`EP-21`) and is marked
as *gate* (checked by a tool) or *review* (judged by the code reviewer). The builder, code reviewer and
planner have them in their prompt (`Follow ../_shared/engineering-principles.md` in `SKILL.md`). The controller
appends to the prompt every `_shared` file the skill points to, plus the skill's own `references/*.md`:
the agent does not read `factory/`, so otherwise the checklists would not reach it.

- **Gate (Node profile, `checks/node.yaml`)**: lint with limits (complexity ≤ 10, nesting ≤ 3,
  ≤ 4 parameters, function ≤ 60 lines, file ≤ 300 lines), layer boundaries (`no-restricted-imports`),
  `@typescript-eslint/no-deprecated` and `duplicates`: jscpd with a baseline, a new clone ≥ 50 tokens
  fails the gate. The configuration lives in the application repo (`eslint.config.*`, `.jscpd.json`,
  `.jscpd-baseline.json`) and is protected (`policy.protected_paths`): the builder cannot change it.
- **Baseline**: code from before the limits is on an explicit list (the "Legacy baseline" block in ESLint, clones in
  `.jscpd-baseline.json`). The baseline only shrinks; after a refactor the operator narrows it manually
  (`npx jscpd --config .jscpd.json --baseline .jscpd-baseline.json --update-baseline`).
- **Policy**: disabling a check with a comment (`eslint-disable` of a whole block or of a limit
  or layer rule, `@ts-ignore`, `@ts-nocheck`, `jscpd:ignore`, `noqa: C901`, bare `noqa`,
  `#[allow(clippy::too_many_lines)]`, `CHECKSTYLE:OFF`) in a code file is a policy violation.
  Targeted exceptions (`eslint-disable-next-line react-hooks/exhaustive-deps`, `@ts-expect-error`)
  are allowed.
- **Review**: the code reviewer reports only *review* rules, with ID and cost; it does not repeat what
  the gate checked. The Python, Rust and Java profiles (tools for each *gate* rule) are described in the
  principles document; their checks manifest has to be added with the first such repo.
- **Time, concurrency and invalid data (EP-16…EP-19)**, from an independent senior review of
  LearnEnglish F5c that the factory's reviews had missed or rated low:
  - EP-16: the read a write depends on happens inside its transaction, and transaction APIs run
    synchronous work only;
  - EP-17: fetched UI state has loading/failed/ready states and named refresh events;
  - EP-18: config and stored values that grant access fail closed (NaN limit, unparsable expiry);
  - EP-19: functions return the whole value their callers decide on.

  The code review checklist and the security threat checklist ask about each of them.
- **Smallest complete change (EP-5, EP-20, EP-21)**, adapted from ponytail (MIT). In the 1136 findings recorded
  up to 2026-11-08 no reviewer cited EP-5, while dead code was left behind in two LearnEnglish tasks and
  caught only as an unmet task output or a planned follow-up. Now:
  - EP-5 is an ordered ladder the builder climbs before writing new code: needed now, already in the
    codebase, standard library or platform, installed dependency, one line, only then new code. What the
    task did not need goes on the handoff's `Skipped:` line;
  - EP-20: a changed function's callers all keep working, a shared bug is fixed in the shared code, moved
    code keeps its validation;
  - EP-21: a limit taken on purpose carries `shortcut: <limit>, <when to upgrade>` and is a decision, not
    a finding, until the expected load crosses it;
  - "What lean never cuts": trust-boundary validation, data-loss error handling, security, accessibility,
    fail-closed checks, the planned tests, anything the task asks for;
  - patterns and ports only for a problem the change has now; a port needs a second implementation or a
    test that would otherwise need real I/O, time or randomness;
  - the code reviewer runs a lean pass (delete, reuse, stdlib, yagni, merge); its findings are `low`
    and non-blocking, except EP-4's same rule written twice.
  Test-adequacy requires, for every claimed guarantee, a test that fails when the mechanism is removed.
  In JavaScript, `Promise.all` over synchronous handlers does not interleave them. A time-dependent UI test
  changes the value while the screen stays mounted.

## UI review in the browser (`browser`, `preview` in the checks manifest)

When the repo's checks manifest has `preview` (e.g. `node.yaml`: `static_dir: dist`, built by the
`web-build` check), and `config.yaml` has `browser`, ui-review and product-verify (task review and feature
acceptance) get the `served` environment instead of `local-checkout`:

- the controller serves the built worktree directory on `127.0.0.1:<port from the pool>` (`preview.py`; unknown
  paths → `index.html` for SPAs, `/x` → `x.html` for static export); the server lives until the end of
  `factory run` for the given job;
- the reviewer gets Bash and the Playwright CLI (`tools/playwright-cli`, version in `factory.lock.json`):
  `open`, `resize`, `snapshot` (accessibility tree with refs), `click`/`fill`/`press`, `console`,
  `screenshot`. It runs in the factory sandbox: worktree read-only, writes only to the evidence
  directory; `PLAYWRIGHT_MCP_SANDBOX=false`, because Chrome's internal sandbox does not start inside the factory
  sandbox, `ISOLATED=true` (in-memory profile), `ALLOWED_ORIGINS` = the preview address;
- after the call the controller closes the browser session (`close`), and stores the screenshots from the evidence directory
  as artifacts (`screenshots` in the review result, event `browser.screenshots`).

Without a build (no `dist/index.html`) or without the program (`factory doctor` → `browser.present: false`)
the review stays `local-checkout`. Installation: `cd tools/playwright-cli && npm ci`; the browser comes
from the Playwright cache (`playwright-cli install-browser`, if it is missing).

### The app's backend at feature acceptance (`preview.backend`)

Task reviews see the static build only. With `preview.backend` in the checks manifest, the feature
walkthrough and product-verify also get the app's own server, so screens behind sign-in can be reached
(LearnEnglish F5c: the Account plan section; the static preview redirected `/account` to onboarding).

- `argv` (`{python}`, `{worktree}`, `{port}`), `env` (values may use `{port}`, `{origin}` = the preview,
  `{secret}` = 32 random bytes as hex, `{scratch}`), `build_url`, `ready_path`, `ready_timeout_seconds`.
- The controller reserves two free ports. It starts the server in the sandbox (`runner.start_service`):
  it writes only to its scratch dir, so the database starts empty; network is localhost only. It waits
  until `ready_path` answers below 500.
- The preview serves the build with `build_url` (the API URL baked into it, e.g. `expo.extra.apiBaseUrl`)
  replaced by the server's URL in html/js/css/json. So the build calls this server, never another app on
  the same port. `ALLOWED_ORIGINS` = the preview and the server.
- The reviewer gets `environment.backend_url` and the instruction to create a test account through the
  app's own sign-up. Event `preview.started` carries `backend`. The server stops with the previews at the
  end of `factory run`.
- A server that exits or does not answer stops the job in `BLOCKED_ENV` with its log tail. Linux
  (bwrap): the fresh network namespace hides the server from the browser, so the factory refuses with
  `BLOCKED_ENV` rather than give it open network (fail-closed).

### Sample data for UI review (`preview.seed`)

A fresh preview has no user data, so screens that need it (due reviews, history, a full list) do not
render. The checks manifest can name a command that writes a Playwright storage state:

```yaml
preview:
  static_dir: dist
  seed:
    argv: ["node", "--import", "tsx", "scripts/preview-seed.ts", "{out}", "{origin}"]
    shows: "a learner with 12 reviews due and 40 known words"
```

Placeholders: `{python}`, `{worktree}`, `{out}` (the JSON file to write: `{"cookies": [], "origins":
[{"origin": "<{origin}>", "localStorage": [...]}]}`), `{origin}` (the preview), `{backend}` (the app
server at feature acceptance, else empty). It runs in the sandbox (scratch dir writable, localhost
network) before each browser review. Reviewers get `environment.sample_data`: `state-load` the
file and reload for screens with data, `delete-data` for first-run flows. A failing seed is
recorded (`preview.seed_failed`) and the review goes on without it. The script belongs to the
target repository (an app change), not to the factory.

## UX assessment from screenshots and visual direction (`design`)

ui-review assesses screens from the screenshots it took itself (`factory-ui-review/references/ux-heuristics.md`):

- **Nielsen heuristics** `H1`..`H10`: each `PASS | FAIL | NOT_APPLICABLE | NOT_RUN` with screenshots;
- **visual quality**: `hierarchy`, `layout`, `typography`, `color`, `consistency`, `polish`, a 1-5 score
  from the rubric;
- **conformance to the visual direction** (`design_direction`): comparison with `docs/DESIGN.md` and the reference
  images in `docs/design/` (paths in `config.yaml` → `design`).

The controller does not trust the reviewer's claims and checks the ui-review result:

- in `served` mode every viewport from `browser.viewports` must have a screenshot saved in the evidence directory
  and listed in `viewports[].evidence_ids`. Names in `evidence_ids` must be collected files.
  All 10 heuristics and 6 visual scores must be filled in. Otherwise the result is `UNKNOWN`
  (event `ui_review.inconclusive`), and the review is repeated with a `controller_note` saying what was missing.
  After 3 attempts the job moves to `NEEDS_HUMAN`;
- a PASS with a visual score below `design.min_visual_score` (default 3) is turned into CHANGES
  with a blocking finding `CTRL-visual-<aspect>`. Only a subsequent review closes it, not the builder;
- when `docs/DESIGN.md` exists, `design_direction` must be `PASS` or `FAIL`, even without a browser.

Visual direction (`_shared/design-direction.md`): when a feature changes screens and the repo has no
`docs/DESIGN.md`, intake in guided mode asks about the direction: 2-4 concrete variants (character,
palette, density, reference product). The spec adds a requirement to write the document (direction,
tokens, layout, components, motion, tone). The plan turns it into the first UI task, on which the screen
tasks depend. Reference images (mockups, screenshots of the accepted look) go into
`docs/design/`. The reviewer opens them and compares the screenshots against them.
