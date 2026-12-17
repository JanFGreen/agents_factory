"""The shared quality layer run for real: each check in the sandbox on a git worktree, judged against the job base."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from agent_factory.evidence import EvidenceStore
from agent_factory.features import normalize
from agent_factory.runner import CheckSpec, TrustedRunner, load_checks
from agent_factory.sandbox import get_sandbox
from agent_factory.state import Store

ROOT = Path(__file__).resolve().parents[2]
SEMGREP = ROOT / "tools" / "semgrep" / ".venv" / "bin" / "semgrep"
JOB = "job-000000000001"


@pytest.fixture
def gate(tmp_path):
    data = tmp_path / "data"
    store = Store(data / "state.db")
    wt = data / "worktrees" / JOB
    wt.mkdir(parents=True)
    runner = TrustedRunner(get_sandbox(), EvidenceStore(store, data), data / "runs", factory_root=ROOT)
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=wt, check=True)
    return runner, wt


def _commit(wt: Path, msg: str) -> str:
    subprocess.run(["git", "add", "-A"], cwd=wt, check=True)
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", msg], cwd=wt, check=True)
    return subprocess.run(["git", "rev-parse", "HEAD"], cwd=wt, capture_output=True, text=True, check=True).stdout.strip()


def _check(manifest: str, name: str):
    return next(c for c in load_checks(ROOT / "factory" / "checks" / f"{manifest}.yaml").checks if c.name == name)


def _run(runner, wt, check, base):
    return runner.run_check(check, wt, job_id=JOB, head_sha=None, tree_sha=None, base_sha=base)


def _branchy(name: str, n: int, indent: str = "") -> str:
    body = "\n".join(f"{indent}    if x == {i}:\n{indent}        return {i}" for i in range(n))
    return f"{indent}def {name}(x):\n{body}\n{indent}    return -1\n"


def test_erosion_lets_legacy_code_be_but_refuses_new_or_worse_complexity(gate):
    runner, wt = gate
    check = _check("common", "erosion")
    (wt / "app").mkdir()
    (wt / "app" / "legacy.py").write_text(_branchy("route", 20))
    base = _commit(wt, "base with a legacy complex function")
    (wt / "app" / "legacy.py").write_text(_branchy("route", 20) + "\n\ndef helper():\n    return 1\n")
    (wt / "tests").mkdir()
    (wt / "tests" / "test_table.py").write_text(_branchy("test_table", 30))  # tests are not measured
    _commit(wt, "touch the file, add a simple function")
    ok = _run(runner, wt, check, base)
    assert ok.verdict == "PASS", ok.excerpt
    assert "at the job base: 1 functions" in ok.excerpt and "after the change: 2 functions" in ok.excerpt
    (wt / "app" / "legacy.py").write_text(_branchy("route", 22))
    (wt / "app" / "new.ts").write_text(
        "export function pick(x: number): number {\n"
        + "\n".join(f"  if (x === {i}) {{ return {i}; }}" for i in range(16)) + "\n  return -1;\n}\n")
    _commit(wt, "grow the legacy function, add a complex one")
    bad = _run(runner, wt, check, base)
    assert bad.verdict == "FAIL_CODE"
    assert "app/legacy.py:1: route: cyclomatic complexity 23 > 15 (was 21 at the job base)" in bad.excerpt
    assert "app/new.ts:1: pick: cyclomatic complexity 17 > 15 (new function)" in bad.excerpt
    assert "test_table" not in bad.excerpt


def test_change_size_reports_the_balance_and_refuses_an_unreviewable_task(gate):
    runner, wt = gate
    check = _check("common", "change-size")
    (wt / "app.py").write_text("".join(f"X{i} = {i}\n" for i in range(50)))
    base = _commit(wt, "base")
    (wt / "app.py").write_text("".join(f"X{i} = {i}\n" for i in range(40)))
    (wt / "test_app.py").write_text("def test_x():\n    assert True\n")
    (wt / "package-lock.json").write_text("{}\n" * 5000)  # lockfiles are not counted
    _commit(wt, "shrink")
    ok = _run(runner, wt, check, base)
    assert ok.verdict == "PASS", ok.excerpt
    assert "source: +0 / -10 (net -10)" in ok.excerpt and "tests: +2 / -0" in ok.excerpt
    (wt / "big.py").write_text("".join(f"Y{i} = {i}\n" for i in range(1200)))  # untracked files count too
    bad = _run(runner, wt, check, base)
    assert bad.verdict == "FAIL_CODE" and "touches 1210 source lines (limit 1000)" in bad.excerpt


def test_python_lint_checks_only_touched_files_with_the_factory_rules(gate):
    runner, wt = gate
    check = _check("default", "lint")
    (wt / "legacy.py").write_text('import os\nprint("%s" % 1)\n')  # pre-existing problems in a file nobody touches
    (wt / "ruff.toml").write_text('[lint]\nignore = ["UP031", "F401"]\n')  # the repo's config is not consulted
    base = _commit(wt, "base")
    (wt / "clean.py").write_text('def greet(name: str) -> str:\n    return f"Hello {name}"\n')
    _commit(wt, "clean")
    ok = _run(runner, wt, check, base)
    assert ok.verdict == "PASS", ok.excerpt
    (wt / "slop.py").write_text('from typing import List\n\n\ndef greet(names: List[str]) -> str:\n    return "Hello %s" % names\n')
    bad = _run(runner, wt, check, base)  # an untracked new file is linted as well
    assert bad.verdict == "FAIL_CODE", bad.excerpt
    assert "UP031" in bad.excerpt and "UP006" in bad.excerpt and "legacy.py" not in bad.excerpt
    (wt / "slop.py").unlink()
    with open(wt / "legacy.py", "a") as fh:  # a touched legacy file answers only for the lines the change adds
        fh.write("try:\n    run()\nexcept Exception:\n    pass\n")
    touched = _run(runner, wt, check, base)
    assert touched.verdict == "FAIL_CODE", touched.excerpt
    assert "legacy.py:5:8: BLE001" in touched.excerpt and "UP031" not in touched.excerpt and "F401" not in touched.excerpt
    assert "on unchanged lines not counted" in touched.excerpt


@pytest.mark.skipif(not SEMGREP.exists(), reason="NOT_RUN: pinned semgrep not installed (uv sync --project tools/semgrep)")
def test_hygiene_refuses_anti_slop_patterns_in_three_languages(gate):
    runner, wt = gate
    check = _check("common", "hygiene")
    (wt / "src").mkdir()
    (wt / "src" / "old.py").write_text("try:\n    x()\nexcept:\n    pass\n")  # pre-existing: not this change's fault
    base = _commit(wt, "base")
    (wt / "src" / "ok.py").write_text("def load(p):\n    try:\n        return read(p)\n    except FileNotFoundError:\n        return None\n")
    (wt / "src" / "ok.ts").write_text("export function run() { try { x(); } catch (e) { report(e); } }\n"
                                       "// @ts-expect-error -- the library types miss the overload\n")
    _commit(wt, "clean")
    ok = _run(runner, wt, check, base)
    assert ok.verdict == "PASS", ok.excerpt
    (wt / "src" / "bad.py").write_text("def load(p):\n    try:\n        return read(p)\n    except Exception:\n        return None\n"
                                       "\nY = f()  # type: ignore\n")
    (wt / "src" / "bad.ts").write_text("export function run() { try { x(); } catch {} }\nconst v = w as any;\n")
    (wt / "src" / "Bad.java").write_text("class Bad { void a() { try { x(); } catch (Exception e) {} } }\n")
    _commit(wt, "slop")
    bad = _run(runner, wt, check, base)
    assert bad.verdict == "FAIL_CODE"
    for rule in ("broad-error-to-default-py", "type-check-escape-py", "swallowed-error-js", "type-check-escape-ts",
                 "swallowed-error-java"):
        assert rule in bad.excerpt, rule
    assert "old.py" not in bad.excerpt and "ok.py" not in bad.excerpt


@pytest.mark.skipif(not SEMGREP.exists(), reason="NOT_RUN: pinned semgrep not installed (uv sync --project tools/semgrep)")
def test_semgrep_checks_report_findings_in_a_linked_worktree(tmp_path):
    """A job runs in a linked worktree whose .git is shared and not writable in the sandbox. semgrep's own
    --baseline-commit then failed with exit 2 and no output exactly when it found something (LearnEnglish replay)."""
    data = tmp_path / "data"
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=checkout, check=True)
    (checkout / "src").mkdir()
    (checkout / "src" / "speech.ts").write_text("export function say(t: string) {\n  try {\n    speak(t);\n  } finally {\n    done();\n  }\n}\n")
    base = _commit(checkout, "base")
    wt = data / "worktrees" / JOB
    wt.parent.mkdir(parents=True)
    subprocess.run(["git", "worktree", "add", "-q", "-b", "job", str(wt), base], cwd=checkout, check=True)
    (wt / "src" / "speech.ts").write_text("export function say(t: string) {\n  try {\n    speak(t);\n  } catch {\n  }\n}\n")
    (wt / "src" / "db.ts").write_text("export const q = (id: string) => db.query(`SELECT * FROM t WHERE id = ${id}`);\n")
    _commit(wt, "swallow")
    runner = TrustedRunner(get_sandbox(), EvidenceStore(Store(data / "state.db"), data), data / "runs", factory_root=ROOT)
    hygiene = _run(runner, wt, _check("common", "hygiene"), base)
    assert hygiene.verdict == "FAIL_CODE", hygiene.excerpt
    assert "src/speech.ts:2:3: swallowed-error-js:" in hygiene.excerpt  # the match starts on an unchanged line
    sast = _run(runner, wt, _check("common", "sast"), base)
    assert sast.verdict == "FAIL_CODE" and "src/db.ts:1:" in sast.excerpt, sast.excerpt
    broken = _check("common", "hygiene").model_copy(update={"argv": [a.replace("hygiene.yml", "missing.yml") for a in _check("common", "hygiene").argv]})
    failed = _run(runner, wt, broken, base)
    assert failed.verdict == "ERROR_ENV" and "semgrep failed" in failed.excerpt, failed.excerpt


def test_submit_uses_the_manifest_of_the_detected_stack(make_env):
    env = make_env("trivial")
    feature = normalize({"original_request": "Greet louder.", "acceptance_criteria": []}, source_kind="cli", repo_id="greeter")
    python_job = env.factory.submit(feature, env.repo)
    assert "checks_manifest" not in env.store.job_context(python_job)  # Python: the default manifest
    (env.repo / "package.json").write_text(json.dumps({"devDependencies": {"vite": "7"}}))
    other = normalize({"original_request": "Greet in colour.", "acceptance_criteria": []}, source_kind="cli", repo_id="greeter")
    vite_job = env.factory.submit(other, env.repo)
    assert env.store.job_context(vite_job)["checks_manifest"] == "vite"
    named = normalize({"original_request": "Greet twice.", "acceptance_criteria": []}, source_kind="cli", repo_id="greeter")
    assert env.store.job_context(env.factory.submit(named, env.repo, checks="node"))["checks_manifest"] == "node"


def test_on_risk_sends_a_sampled_candidate_to_a_human(make_env):
    env = make_env("trivial", **{"merge.enabled": True, "merge.human_interaction": "on_risk", "merge.human_review_sample_rate": 1.0})
    job = env.submit()
    assert env.factory.run(job) == "AWAITING_HUMAN_MERGE"
    reasons = json.loads(env.events(job, "merge.human_required")[0]["payload_json"])["reasons"]
    assert reasons == ["random review sample (100% of candidates)"]


@pytest.mark.parametrize("rate,advice", [(1.0, "read the change before you merge it (random review sample (100% of candidates))"),
                                         (0.0, "no human review asked by the merge policy")])
def test_with_manual_merge_the_policy_says_which_candidates_to_read(make_env, rate, advice):
    from agent_factory.cli import _status_row

    env = make_env("trivial", **{"merge.enabled": False, "merge.human_interaction": "on_risk", "merge.human_review_sample_rate": rate})
    job = env.submit()
    assert env.factory.run(job) == "READY_TO_MERGE"
    assert advice in _status_row(env.store, job)["next_step"]
    assert len(env.events(job, "merge.review_advised")) == 1
    env.factory.run(job)  # the same candidate is not measured twice
    assert len(env.events(job, "merge.review_advised")) == 1


OXLINT = ROOT / "tools" / "oxlint" / "node_modules" / ".bin" / "oxlint"


def _node_running_ts() -> str | None:
    """A Node that runs .ts plugins (22.18+): the one on PATH, else an nvm install; None = NOT_RUN."""
    import os
    import shutil

    candidates = [shutil.which("node")] + sorted(str(p / "bin" / "node") for p in (Path.home() / ".nvm/versions/node").glob("v*"))
    for node in filter(None, candidates):
        out = subprocess.run([node, "--version"], capture_output=True, text=True).stdout.strip().lstrip("v")
        major, minor = (int(x) for x in out.split(".")[:2]) if out else (0, 0)
        if (major, minor) >= (22, 18):
            return f"{Path(node).parent}{os.pathsep}{os.environ.get('PATH', '')}"
    return None


@pytest.mark.skipif(not OXLINT.exists(), reason="NOT_RUN: oxlint not installed (cd tools/oxlint && npm ci)")
def test_anti_slop_refuses_unjustified_type_assertions_on_added_lines_only(gate):
    path = _node_running_ts()
    if path is None:
        pytest.skip("NOT_RUN: no Node 22.18+ to run the TypeScript rules")
    runner, wt = gate
    check = _check("typescript", "anti-slop")
    (wt / "src").mkdir()
    (wt / "src" / "legacy.ts").write_text("export const a = (x: number[]) => x[0] as number;\n")
    base = _commit(wt, "base")
    with open(wt / "src" / "legacy.ts", "a") as fh:
        fh.write("// SAFETY: the list is never empty (checked by the caller)\nexport const b = (x: number[]) => x[0] as number;\n")
    (wt / "src" / "cast.test.ts").write_text("const v = {} as unknown as string;\n")  # tests are not measured
    _commit(wt, "justified")
    run = lambda: runner.run_check(check, wt, job_id=JOB, head_sha=None, tree_sha=None, base_sha=base, extra_env={"PATH": path})  # noqa: E731
    ok = run()
    assert ok.verdict == "PASS", ok.excerpt
    (wt / "src" / "new.ts").write_text("export const c = (v: string) => v as unknown as number;\n")
    bad = run()
    assert bad.verdict == "FAIL_CODE", bad.excerpt
    assert "src/new.ts:1" in bad.excerpt and "SAFETY" in bad.excerpt and "assertion chain" in bad.excerpt
    assert "legacy.ts" not in bad.excerpt.split("findings on added lines")[0] and "cast.test.ts" not in bad.excerpt


JSCPD = ROOT / "tools" / "jscpd" / "node_modules" / ".bin" / "jscpd"

_PRICE = """def {name}(items, tax):
    subtotal = 0
    for item in items:
        if item.discount:
            subtotal += item.price * (1 - item.discount)
        else:
            subtotal += item.price
    shipping = 5 if subtotal < 100 else 0
    return round(subtotal * (1 + tax) + shipping, 2)
"""


@pytest.mark.skipif(not JSCPD.exists(), reason="NOT_RUN: jscpd not installed (cd tools/jscpd && npm ci)")
def test_duplicates_refuses_a_new_copy_but_not_legacy_clones(gate):
    runner, wt = gate
    check = _check("default", "duplicates")
    (wt / "app").mkdir()
    (wt / "app" / "a.py").write_text(_PRICE.format(name="total"))
    (wt / "app" / "b.py").write_text(_PRICE.format(name="total"))  # a legacy clone: not this change's fault
    (wt / "app" / "c.py").write_text(_PRICE.format(name="unrelated").replace("subtotal", "acc").replace("item", "row"))
    base = _commit(wt, "base")
    (wt / "app" / "a.py").write_text(_PRICE.format(name="total") + "\n\ndef helper():\n    return 1\n")
    (wt / "tests").mkdir()
    (wt / "tests" / "test_x.py").write_text(_PRICE.format(name="test_total"))  # tests are not measured
    _commit(wt, "touch a file with a legacy clone elsewhere")
    ok = _run(runner, wt, check, base)
    assert ok.verdict == "PASS", ok.excerpt
    assert "0 touching lines this change added" in ok.excerpt
    (wt / "app" / "d.py").write_text(_PRICE.format(name="order_total").replace("subtotal", "acc"))  # renamed: still a copy
    bad = _run(runner, wt, check, base)
    assert bad.verdict == "FAIL_CODE", bad.excerpt
    assert "app/d.py:1-9 repeats" in bad.excerpt or "repeats app/d.py:1-9" in bad.excerpt
    assert "test_x.py" not in bad.excerpt


@pytest.mark.skipif(not SEMGREP.exists(), reason="NOT_RUN: pinned semgrep not installed (uv sync --project tools/semgrep)")
def test_sast_has_java_rules(gate):
    runner, wt = gate
    check = _check("java", "sast")
    (wt / "src").mkdir()
    (wt / "src" / "Old.java").write_text('class Old { void a(Statement s, String n) { s.executeQuery("x" + n); } }\n')
    base = _commit(wt, "base")
    (wt / "src" / "Safe.java").write_text(
        "class Safe {\n  Object a(Connection c, String n) throws Exception {\n"
        '    PreparedStatement p = c.prepareStatement("SELECT * FROM u WHERE n = ?");\n    p.setString(1, n);\n'
        '    return MessageDigest.getInstance("SHA-256");\n  }\n}\n')
    _commit(wt, "safe")
    ok = _run(runner, wt, check, base)
    assert ok.verdict == "PASS", ok.excerpt
    (wt / "src" / "Bad.java").write_text(
        "class Bad {\n  void a(Statement s, String n) throws Exception {\n"
        '    s.executeQuery("SELECT * FROM u WHERE n = \'" + n + "\'");\n'
        '    Runtime.getRuntime().exec("convert " + n);\n    MessageDigest.getInstance("MD5");\n'
        '    Object o = new ObjectInputStream(new FileInputStream("x")).readObject();\n  }\n}\n')
    _commit(wt, "unsafe")
    bad = _run(runner, wt, check, base)
    assert bad.verdict == "FAIL_CODE"
    assert "Old.java" not in bad.excerpt


def test_home_placeholder_is_the_checks_own_empty_home(gate):
    """Java reads user.home from the OS account, not $HOME: the Java manifests pass {home} (MAVEN_OPTS, GRADLE_OPTS)."""
    runner, wt = gate
    (wt / "README").write_text("x")
    base = _commit(wt, "base")
    check = CheckSpec(name="home", argv=["{python}", "-c", "import os; print('HOME_IS=' + os.environ['JAVA_HOME_PROBE'])"],
                      env={"JAVA_HOME_PROBE": "-Duser.home={home}"}, timeout_seconds=30, required=True, stage="task")
    ev = _run(runner, wt, check, base)
    assert ev.verdict == "PASS", ev.excerpt
    shown = ev.excerpt.split("HOME_IS=-Duser.home=", 1)[1].split()[0]
    assert shown.endswith("/home") and str(Path.home()) not in shown.replace(str(runner.work_root), "")
    for manifest, var in (("java", "MAVEN_OPTS"), ("java-gradle", "GRADLE_OPTS")):
        unit = _check(manifest, "unit")
        assert unit.env[var] == "-Duser.home={home}"
