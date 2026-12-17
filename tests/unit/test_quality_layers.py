"""Language-independent quality layer: manifest composition, stack detection, the complexity ratchet's rules,
change-size classification, the human review sample and the refactoring request."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest
import yaml

from agent_factory import erosion as erosion_report
from agent_factory.controller import in_review_sample
from agent_factory.features import normalize
from agent_factory.policy import FileDiff, evaluate_diff
from agent_factory.runner import load_checks
from agent_factory.stacks import checks_for, detect_stack

ROOT = Path(__file__).resolve().parents[2]
CHECKS = ROOT / "factory" / "checks"
UNIT = {"name": "unit", "argv": ["{python}", "-m", "pytest"], "timeout_seconds": 60}


def _script(name: str):
    spec = importlib.util.spec_from_file_location(f"check_{name}", CHECKS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _write(d: Path, name: str, data: dict) -> Path:
    (d / f"{name}.yaml").write_text(yaml.safe_dump(data))
    return d / f"{name}.yaml"


# ---------------------------------------------------------------- composition --

def test_included_layer_checks_run_after_the_manifest_own(tmp_path):
    _write(tmp_path, "common", {"schema_version": 1, "checks": [{**UNIT, "name": "shared"}],
                                "lessons": {"contrast": {"check": "shared", "since": "2026-01-01"}}})
    m = load_checks(_write(tmp_path, "py", {"schema_version": 1, "include": ["common"], "checks": [UNIT]}))
    assert [c.name for c in m.checks] == ["unit", "shared"]
    assert m.lessons["contrast"].check == "shared"


@pytest.mark.parametrize("layer,error", [
    ({"schema_version": 1, "checks": [UNIT]}, "unique"),  # same name as the manifest's own check
    ({"schema_version": 1, "checks": [{**UNIT, "name": "x"}], "include": ["other"]}, "shared layer"),
    ({"schema_version": 1, "checks": [{**UNIT, "name": "x"}], "link_from_checkout": ["deps"]}, "shared layer"),
])
def test_a_layer_cannot_duplicate_checks_nest_or_bring_links(tmp_path, layer, error):
    _write(tmp_path, "common", layer)
    with pytest.raises(ValueError, match=error):
        load_checks(_write(tmp_path, "py", {"schema_version": 1, "include": ["common"], "checks": [UNIT]}))


def test_include_names_are_manifest_names_not_paths(tmp_path):
    with pytest.raises(ValueError, match="invalid"):
        load_checks(_write(tmp_path, "py", {"schema_version": 1, "include": ["../evil"], "checks": [UNIT]}))


@pytest.mark.parametrize("name,native,js", [
    ("default", ["unit", "lint", "duplicates"], []),
    ("typescript", ["unit", "typecheck", "lint", "duplicates", "licenses"], ["anti-slop"]),
    ("java", ["unit", "lint", "duplicates"], []),
    ("java-gradle", ["unit", "lint", "duplicates"], []),
])
def test_every_language_manifest_gets_the_shared_layer(name, native, js):
    m = load_checks(CHECKS / f"{name}.yaml")
    assert [c.name for c in m.checks] == [*native, "erosion", "change-size", "sast", "hygiene", *js]
    assert all(c.required and c.stage == "task" for c in m.checks)


def test_shared_layer_judges_only_the_change_offline():
    common = load_checks(CHECKS / "common.yaml")
    assert all(c.network == "none" and "{base_sha}" in " ".join(c.argv) for c in common.checks)


# ---------------------------------------------------------------- detection --

@pytest.mark.parametrize("files,expected", [
    ({"pyproject.toml": ""}, "default"),
    ({}, "default"),
    ({"pom.xml": "<project/>"}, "java"),
    ({"build.gradle.kts": ""}, "java-gradle"),
    ({"package.json": json.dumps({"devDependencies": {"vite": "7"}})}, "vite"),
    ({"package.json": json.dumps({"dependencies": {"expo": "54", "vite": "7"}})}, "node"),
    ({"package.json": json.dumps({"dependencies": {"express": "5"}})}, "typescript"),
    ({"package.json": "not json"}, "typescript"),
])
def test_stack_is_read_from_build_files(tmp_path, files, expected):
    for name, text in files.items():
        (tmp_path / name).write_text(text)
    assert detect_stack(tmp_path) == expected


def test_a_stack_without_a_shipped_manifest_falls_back_to_default(tmp_path):
    (tmp_path / "pom.xml").write_text("<project/>")
    (tmp_path / "checks").mkdir()
    assert checks_for(tmp_path, tmp_path / "checks") == "default"
    assert checks_for(tmp_path, CHECKS) == "java"


# ---------------------------------------------------------------- erosion rules --

LIMITS = {"ccn": 15, "nloc": 120, "params": 6}


def _f(name, ccn=1, nloc=5, params=0, long_name=None):
    return {"name": name, "long_name": long_name or f"{name}()", "line": 1, "ccn": ccn, "nloc": nloc, "params": params}


def test_new_complex_function_is_a_violation_but_legacy_one_unchanged_is_not():
    v = _script("erosion").violations
    assert [x[1:] for x in v([_f("route", ccn=20)], [], LIMITS)] == [("ccn", 20, 15, "new function")]
    assert v([_f("legacy", ccn=30)], [_f("legacy", ccn=30)], LIMITS) == []
    assert v([_f("legacy", ccn=29)], [_f("legacy", ccn=30)], LIMITS) == []  # improving is always fine


def test_legacy_complex_function_may_not_get_worse_even_with_new_parameters():
    v = _script("erosion").violations
    found = v([_f("legacy", ccn=31, params=2, long_name="legacy(a, b)")], [_f("legacy", ccn=30, long_name="legacy()")], LIMITS)
    assert [(x[1], x[4]) for x in found] == [("ccn", "was 30 at the job base")]


def test_same_named_functions_are_measured_against_the_most_complex_of_them():
    v = _script("erosion").violations
    before = [_f("(anonymous)", ccn=2), _f("(anonymous)", ccn=18)]
    assert v([_f("(anonymous)", ccn=2), _f("(anonymous)", ccn=18), _f("(anonymous)", ccn=3)], before, LIMITS) == []
    assert len(v([_f("(anonymous)", ccn=19)], before, LIMITS)) == 1


def test_every_metric_has_its_own_limit():
    v = _script("erosion").violations
    found = v([_f("big", nloc=121, params=7)], [], LIMITS)
    assert sorted(x[1] for x in found) == ["nloc", "params"]


def test_tests_and_generated_code_are_not_measured():
    patterns = _script("erosion").NOT_MEASURED
    import fnmatch

    for path in ("tests/test_api.py", "src/ui/Card.test.tsx", "src/test/java/AppTest.java", "dist/app.js", "types.d.ts"):
        assert any(fnmatch.fnmatch(path, p) for p in patterns), path
    for path in ("app/api.py", "src/ui/Card.tsx", "src/main/java/App.java"):
        assert not any(fnmatch.fnmatch(path, p) for p in patterns), path


# ---------------------------------------------------------------- change size --

@pytest.mark.parametrize("path,kind", [
    ("src/api.ts", "source"), ("app/models.py", "source"), ("src/main/java/App.java", "source"), ("src/ui/app.css", "source"),
    ("tests/test_api.py", "tests"), ("src/Card.test.tsx", "tests"), ("src/test/java/AppTest.java", "tests"),
    ("README.md", "docs"), ("openspec/changes/f1-r1/proposal.md", "docs"), ("openspec/changes/f1-r1/decision.json", "docs"),
    ("data/words.json", "other"), ("config.yaml", "other"),
    ("package-lock.json", None), ("uv.lock", None), ("dist/index.js", None),
])
def test_change_size_counts_code_tests_docs_and_data_apart(path, kind):
    assert _script("changesize").kind(path) == kind


# ---------------------------------------------------------------- junit merge --

def test_junit_reports_of_every_class_merge_into_one(tmp_path):
    from agent_factory.runner import parse_junit

    junit = _script("junit")
    for i, (tests, failures) in enumerate([(3, 0), (2, 1)]):
        (tmp_path / f"TEST-{i}.xml").write_text(f'<testsuite name="S{i}" tests="{tests}" failures="{failures}" errors="0" skipped="0"/>')
    (tmp_path / "TEST-broken.xml").write_text("<testsuite")
    out = tmp_path / "report.xml"
    assert junit.merge(sorted(str(p) for p in tmp_path.glob("TEST-*.xml")), str(out)) == 2
    counts = parse_junit(out)
    assert (counts.collected, counts.failed) == (5, 1)


def test_junit_wrapper_drops_stale_reports_and_keeps_the_command_exit_code(tmp_path, monkeypatch):
    import sys

    junit = _script("junit")
    monkeypatch.chdir(tmp_path)
    (tmp_path / "TEST-stale.xml").write_text('<testsuite tests="99" failures="0" errors="0" skipped="0"/>')
    write = "open('TEST-new.xml','w').write('<testsuite tests=\"1\" failures=\"1\" errors=\"0\" skipped=\"0\"/>'); raise SystemExit(1)"
    code = junit.main(["--out", "r.xml", "--glob", "TEST-*.xml", "--", sys.executable, "-c", write])
    assert code == 1 and not (tmp_path / "TEST-stale.xml").exists()
    assert 'tests="1"' in (tmp_path / "r.xml").read_text() and 'tests="99"' not in (tmp_path / "r.xml").read_text()


# ---------------------------------------------------------------- human review sample --

def test_review_sample_is_stable_per_job_and_close_to_the_rate():
    ids = [f"job-{i:012x}" for i in range(4000)]
    picked = [j for j in ids if in_review_sample(j, 0.1)]
    assert 0.08 < len(picked) / len(ids) < 0.12
    assert picked == [j for j in ids if in_review_sample(j, 0.1)]
    assert not any(in_review_sample(j, 0.0) for j in ids) and all(in_review_sample(j, 1.0) for j in ids)


# ---------------------------------------------------------------- policy --

@pytest.mark.parametrize("line", ["x = eval(data)  # nosemgrep", "// nosemgrep: swallowed-error-js"])
def test_switching_semgrep_off_is_a_suppression(line):
    from agent_factory.config import load_config

    policy = load_config(ROOT / "factory").factory.policy
    report = evaluate_diff([FileDiff("src/app.ts", "M", f"+{line}\n")], policy)
    assert any("quality check suppressed" in v for v in report.violations), report.violations


# ---------------------------------------------------------------- refactoring request --

def _snap(high, functions=100, commit="b", worst=True):
    return {"date": "2026-12-10", "commit": commit, "ccn_limit": 15, "functions": functions, "high": high,
            "high_share": high / functions, "avg_ccn": 2.0, "avg_nloc": 6.0,
            "worst": [{"path": "app/x.py", "line": 3, "name": "route", "ccn": 22, "nloc": 40, "params": 2}] if worst else []}


def test_refactoring_is_advised_above_the_share_or_when_complex_functions_grow():
    assert erosion_report.needs_refactor(_snap(3), None, 0.05) == []
    assert "above complexity" in erosion_report.needs_refactor(_snap(6), None, 0.05)[0]
    assert "grew from 2 to 3" in erosion_report.needs_refactor(_snap(3), _snap(2, commit="a"), 0.05)[0]
    assert erosion_report.needs_refactor(_snap(3), _snap(2, commit="b"), 0.05) == []  # same commit measured twice
    assert erosion_report.needs_refactor(_snap(0, worst=False), _snap(0, commit="a"), 0.0) == []


def test_refactoring_request_is_a_valid_feature_that_keeps_behaviour():
    request = erosion_report.proposal("repo", _snap(6), ["6.0% of functions are above complexity 15"])
    feature = normalize(request, source_kind="cli", repo_id="repo")
    assert "app/x.py:3 route" in request["original_request"]
    assert any("tests pass unchanged" in c for c in feature.acceptance_criteria)
    assert any("Behaviour does not change" in c for c in feature.constraints)


def test_snapshot_measures_the_ref_not_the_working_tree(tmp_path):
    import subprocess

    def git(*a):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *a], cwd=tmp_path, check=True, capture_output=True)

    git("init", "-q", "-b", "main")
    branches = "\n".join(f"    if x == {i}:\n        return {i}" for i in range(20))
    (tmp_path / "app.py").write_text(f"def route(x):\n{branches}\n    return -1\n\ndef ok():\n    return 1\n")
    (tmp_path / "test_app.py").write_text(f"def test_big(x):\n{branches}\n")
    git("add", "-A")
    git("commit", "-qm", "base")
    (tmp_path / "app.py").write_text("def route(x):\n    return x\n")  # uncommitted: not measured
    snap = erosion_report.snapshot(tmp_path, "main", erosion_report.measure_module(ROOT / "factory"), 15)
    assert (snap["functions"], snap["high"]) == (2, 1)
    assert snap["worst"][0]["name"] == "route" and snap["worst"][0]["ccn"] == 21
