import pytest

from agent_factory.config import load_config
from agent_factory.policy import BrokerDenied, FileDiff, authorize_side_effect, evaluate_diff, merge_signals

from ..conftest import make_factory_dir


@pytest.fixture
def policy(tmp_path):
    return load_config(make_factory_dir(tmp_path)).factory.policy


def test_af11_auth_endpoint_in_ui_change_raises_risk(policy):
    diff = FileDiff("app/views.py", "M", '+@app.route("/admin")\n+def admin():\n+    token = request.args["token"]\n')
    report = evaluate_diff([diff], policy)
    assert report.risk == "high" and "security" in report.surfaces


@pytest.mark.parametrize("line", ["const session = startStudySession()", "tokens.push(token)", "color: tokens.primary"])
def test_a_study_session_or_a_parse_token_is_not_auth(policy, line):
    report = evaluate_diff([FileDiff("src/game.ts", "M", f"+{line}\n")], policy)
    assert report.risk == "low" and "security" not in report.surfaces


@pytest.mark.parametrize("line", ["const accessToken = res.json()", "req.session.user = id", "headers.Authorization = `Bearer ${t}`"])
def test_auth_forms_of_session_and_token_raise_risk(policy, line):
    assert evaluate_diff([FileDiff("src/api.ts", "M", f"+{line}\n")], policy).risk == "high"


def test_a_test_file_naming_a_password_does_not_raise_risk(policy):
    assert evaluate_diff([FileDiff("src/scores.test.ts", "M", '+const password = "x"\n')], policy).risk == "low"


def test_ui_surface_detected(policy):
    assert "ui" in evaluate_diff([FileDiff("web/Button.tsx", "M", "+x")], policy).surfaces


@pytest.mark.parametrize("diff,needle", [
    (FileDiff("tests/test_a.py", "M", "+@pytest.mark.skip\n"), "test weakening"),
    (FileDiff("tests/test_a.py", "M", "-    assert x == 1\n+    assert True\n"), "test weakening"),
    (FileDiff("tests/test_a.py", "M", "-def test_one():\n-    assert f()\n"), "test cases removed"),
    (FileDiff("tests/test_a.py", "D", ""), "test file deleted"),
    (FileDiff("conftest.py", "A", "+collect_ignore=['tests']"), "protected"),
    (FileDiff("package.json", "M", '+"test": "exit 0"'), "protected"),
    (FileDiff(".github/workflows/ci.yml", "M", "+x"), "protected"),
    (FileDiff("factory/checks/default.yaml", "M", "+x"), "protected"),
    (FileDiff("src/ui/Card.test.tsx", "M", "+  it.skip('flips', () => {\n"), "test weakening"),
    (FileDiff("src/domain/srs.test.ts", "M", "+describe.only('srs', () => {\n"), "test weakening"),
    (FileDiff("src/domain/srs.test.ts", "M", "-    expect(next.interval).toBe(6);\n+    expect(true).toBe(true);\n"), "test weakening"),
    (FileDiff("src/domain/srs.test.ts", "M", "-  it('grows', () => {\n-    expect(a).toBe(1);\n"), "test cases removed"),
    (FileDiff("src/ui/Card.test.tsx", "D", ""), "test file deleted"),
    (FileDiff("tsconfig.json", "M", '+"strict": false'), "protected"),
    (FileDiff("eslint.config.mjs", "M", "+rules: {}"), "protected"),
    (FileDiff("package-lock.json", "M", "+x"), "protected"),
])
def test_af13_weakening_and_protected_inputs(policy, diff, needle):
    report = evaluate_diff([diff], policy)
    assert any(needle in v for v in report.violations)


def test_file_scope_enforced(policy):
    report = evaluate_diff([FileDiff("app/other.py", "M", "+x")], policy, task_file_scope=["app/greet.py"])
    assert any("outside task file_scope" in v for v in report.violations)
    assert evaluate_diff([FileDiff("app/greet.py", "M", "+x")], policy, task_file_scope=["app/greet.py"]).ok


def test_a_scope_entry_with_brackets_matches_itself(policy):
    """Expo Router dynamic routes: as a glob, "[id]" matches one character, never the literal file name."""
    scope = ["src/app/sources/[id].tsx", "src/app/[...rest]/"]
    assert evaluate_diff([FileDiff("src/app/sources/[id].tsx", "A", "+x")], policy, task_file_scope=scope).ok
    assert evaluate_diff([FileDiff("src/app/[...rest]/index.tsx", "A", "+x")], policy, task_file_scope=scope).ok
    assert not evaluate_diff([FileDiff("src/app/sources/i.tsx", "A", "+x")], policy, task_file_scope=scope).ok


@pytest.mark.parametrize("path", ["src/ui/Card.test.tsx", "src/a.spec.ts", "src/b.test.mjs", "tests/helpers.ts", "app/test_x.py",
                                  "e2e/game.e2e.ts"])
def test_js_and_python_test_files_are_always_in_scope(policy, path):
    assert evaluate_diff([FileDiff(path, "A", "+x")], policy, task_file_scope=["src/domain/"]).ok


DEAD = [FileDiff("src/ui/WelcomeScreen.tsx", "D", "-export const W = 1;\n"),
        FileDiff("src/ui/WelcomeScreen.test.tsx", "D", "-it('renders', () => {\n-  expect(render()).toBeTruthy();\n")]


def test_dead_code_may_be_removed_with_its_test_when_the_task_names_it(policy):
    """Live finding (LearnEnglish F2): the plan said 'remove the placeholder screen and its test', the policy
    forbade any test deletion, and the task FAILED after 3 attempts."""
    scope = ["src/ui/WelcomeScreen.tsx", "src/ui/WelcomeScreen.test.tsx", "src/app/index.tsx"]
    assert evaluate_diff(DEAD, policy, task_file_scope=scope).ok


@pytest.mark.parametrize("files,scope", [
    (DEAD[1:], ["src/ui/WelcomeScreen.tsx", "src/ui/WelcomeScreen.test.tsx"]),  # subject still exists
    (DEAD, ["src/ui/WelcomeScreen.tsx"]),  # the task does not name the test
    (DEAD, None),  # no task scope at all
    ([FileDiff("src/ui/Other.tsx", "D", "-x\n"), DEAD[1]], ["src/ui/"]),  # a different module was removed
])
def test_test_deletion_without_its_subject_or_scope_is_still_refused(policy, files, scope):
    report = evaluate_diff(files, policy, task_file_scope=scope)
    assert any("test file deleted" in v for v in report.violations)


def test_python_test_goes_with_its_module(policy):
    files = [FileDiff("app/legacy.py", "D", "-x = 1\n"), FileDiff("tests/test_legacy.py", "D", "-def test_x():\n-    assert x\n")]
    assert evaluate_diff(files, policy, task_file_scope=["app/legacy.py", "tests/test_legacy.py"]).ok


def test_af40_local_mode_broker_denies_comments_and_deploy(policy):
    for op in ("github.comment", "github.create_pr", "github.merge", "deploy"):
        with pytest.raises(BrokerDenied):
            authorize_side_effect(policy, op)
    authorize_side_effect(policy, "local.merge")


@pytest.mark.parametrize("path,line", [
    ("src/ui/Big.tsx", "/* eslint-disable */"),
    ("src/ui/Big.tsx", "/* eslint-disable react-hooks/rules-of-hooks */"),
    ("src/domain/rules.ts", "// eslint-disable-next-line complexity"),
    ("src/domain/rules.ts", "  // eslint-disable-next-line max-lines-per-function, max-params"),
    ("src/domain/rules.ts", "// eslint-disable-line no-restricted-imports"),
    ("src/domain/rules.ts", "// eslint-disable-next-line @typescript-eslint/no-deprecated"),
    ("src/domain/rules.ts", "// @ts-ignore"),
    ("src/domain/rules.ts", "// @ts-nocheck"),
    ("src/ui/Copy.tsx", "// jscpd:ignore-start"),
    ("app/rules.py", "def route(a, b, c, d, e, f):  # noqa: C901"),
    ("app/rules.py", "def route(a, b, c, d, e, f):  # noqa: PLR0913"),
    ("app/rules.py", "import thing  # noqa"),
    ("src/lib.rs", "#[allow(clippy::too_many_lines)]"),
    ("src/Main.java", "// CHECKSTYLE:OFF"),
    ("src/Main.java", '@SuppressWarnings("PMD.CyclomaticComplexity")'),
])
def test_suppressing_a_quality_check_is_a_violation(policy, path, line):
    report = evaluate_diff([FileDiff(path, "M", f"+{line}\n")], policy)
    assert any("quality check suppressed" in v for v in report.violations), report.violations


@pytest.mark.parametrize("path,line", [
    ("src/ui/Screen.tsx", "  // eslint-disable-next-line react-hooks/exhaustive-deps"),
    ("src/ui/Screen.test.tsx", "  // @ts-expect-error the prop is required"),
    ("app/rules.py", "LONG = 'x'  # noqa: E501"),
    ("docs/ENGINEERING.md", "- No `@ts-ignore`/`eslint-disable` to silence a real issue."),
])
def test_targeted_suppressions_and_prose_are_allowed(policy, path, line):
    report = evaluate_diff([FileDiff(path, "M", f"+{line}\n")], policy)
    assert not any("quality check suppressed" in v for v in report.violations), report.violations


@pytest.mark.parametrize("path", [".jscpd.json", ".jscpd-baseline.json", ".dependency-cruiser.cjs", "ruff.toml"])
def test_quality_check_configs_and_baselines_are_protected(policy, path):
    assert any("protected" in v for v in evaluate_diff([FileDiff(path, "M", "+x\n")], policy).violations)


def test_merge_signals_name_the_kinds_of_change_and_count_code_lines(policy):
    files = [FileDiff("package.json", "M", '+  "left-pad": "1.3.0"\n'), FileDiff("db/migrations/002_add.sql", "A", "+ALTER TABLE t ADD c;\n"),
             FileDiff("src/a.ts", "M", "+a\n-b\n"), FileDiff("src/a.test.ts", "M", "+x\n"), FileDiff("README.md", "M", "+y\n")]
    signals = merge_signals(files, policy)
    assert {"dependency", "migration"} <= set(signals["triggers"]) and signals["changed_lines"] == 4
