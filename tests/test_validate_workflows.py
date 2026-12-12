"""A gate fails when an installed workflow no longer stops on a failed gate (REQ-GATE-0005).

A workflow is where a failed gate becomes a consequence. Spec Kit lets a project change an
installed workflow by editing the file, or by adding an overlay under
`.specify/workflows/overlays/<workflow>/`. Measured under Spec Kit 1.0.6: an overlay of five
lines removed the two steps that branch on the exit code, and a run completed over a failing
gate. The verdict file still said FAIL, and nobody was asked.

`validate_workflows.py` reads both places on every gate evaluation, and the `enforcement_intact`
condition puts the result in the verdict. These tests cover the four checks:

  WFL-001  an overlay removes or replaces a step that stops a failed gate
  WFL-002  an overlay inserts a step between the evaluation and the branch on it
  WFL-003  an installed workflow no longer holds the steps that stop a failed gate
  WFL-004  any other overlay is reported, as a warning

They do NOT test that the workflow is tamper-proof, because it is not. The engine scenarios in
`test_engine_scenarios.py` run the overlay under the real engine and record that the run still
completes. The verdict says that it happened, and that is all this check can do.
"""

from __future__ import annotations

import copy
import json
import pathlib
import re
import shutil
import subprocess
import sys

import pytest
import yaml
from openup_model import GraphError

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS = REPO_ROOT / "extensions" / "openup" / "scripts" / "python"
SHIPPED = {path.parent.name: path for path in sorted((REPO_ROOT / "workflows").glob("*/workflow.yml"))}
OVERLAYS = ".specify/workflows/overlays"

GATE_STEPS = ("evaluate-gate", "halt-if-unevaluable", "cannot-evaluate", "enforce-gate",
              "gate-failed", "record-override")
CONSTRUCTION_ONLY = ("select-work", "check-done")
ALL_PROTECTED = GATE_STEPS + CONSTRUCTION_ONLY


# --------------------------------------------------------------------------
# A project with the four workflows installed, and ways to damage it
# --------------------------------------------------------------------------


def load(workflow_id: str) -> dict:
    return yaml.safe_load(SHIPPED[workflow_id].read_text())


def install(root: pathlib.Path, workflow_id: str, document: dict | None = None) -> pathlib.Path:
    target = root / ".specify" / "workflows" / workflow_id / "workflow.yml"
    target.parent.mkdir(parents=True, exist_ok=True)
    if document is None:
        shutil.copyfile(SHIPPED[workflow_id], target)
    else:
        target.write_text(yaml.safe_dump(document, sort_keys=False))
    return target


@pytest.fixture
def installed(project):
    """The good fixture with all four shipped workflows installed, untouched."""
    for workflow_id in SHIPPED:
        install(project.root, workflow_id)
    return project


def overlay(root: pathlib.Path, workflow_id: str, overlay_id: str, edits: list, **extra) -> pathlib.Path:
    directory = root / OVERLAYS / workflow_id
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{overlay_id}.yml"
    path.write_text(yaml.safe_dump({"id": overlay_id, "extends": workflow_id, "edits": edits,
                                    **extra}, sort_keys=False))
    return path


def find(steps: list, step_id: str):
    """Return (step, the list that holds it), searching nested steps. Written apart from the code
    under test, so that the two do not agree only because they share an author."""
    for step in steps:
        if step.get("id") == step_id:
            return step, steps
        for key in ("then", "else", "steps", "default"):
            if isinstance(step.get(key), list):
                found = find(step[key], step_id)
                if found:
                    return found
    return None


def drop(document: dict, step_id: str) -> None:
    step, holder = find(document["steps"], step_id)
    holder.remove(step)


def change(document: dict, step_id: str, **fields) -> None:
    find(document["steps"], step_id)[0].update(fields)


def swap(document: dict, first: str, second: str) -> None:
    (a, holder), (b, _) = find(document["steps"], first), find(document["steps"], second)
    i, j = holder.index(a), holder.index(b)
    holder[i], holder[j] = holder[j], holder[i]


def failed(verdict, check_id: str) -> list[str]:
    return [item for check in verdict.checks if check.id == check_id and check.status == "FAIL"
            for item in check.evidence]


def status_of(verdict, check_id: str) -> str:
    return next(check.status for check in verdict.checks if check.id == check_id)


# --------------------------------------------------------------------------
# What is shipped holds, and what is installed untouched passes
# --------------------------------------------------------------------------


def test_the_four_shipped_workflows_hold_every_step_that_stops_a_failed_gate():
    """The shipped text must satisfy the shipped rule. One source, so they cannot drift."""
    import validate_workflows

    for workflow_id in SHIPPED:
        assert validate_workflows.enforcement_problems(workflow_id, load(workflow_id)) == [], \
            workflow_id


@pytest.mark.parametrize("workflow_id", SHIPPED)
def test_every_shipped_workflow_declares_every_protected_step_that_applies_to_it(workflow_id):
    """The boundary test, beside `test_taskfile_boundary.py`.

    The plan words this as every workflow declaring every protected id. Two of the eight, the
    selection of ready work and the check of done, are steps of the Construction workflow only,
    so the rule is what applies to each workflow.
    """
    document = load(workflow_id)
    wanted = GATE_STEPS + (CONSTRUCTION_ONLY if workflow_id == "openup-construction" else ())
    missing = [step_id for step_id in wanted if find(document["steps"], step_id) is None]
    assert not missing, f"{workflow_id} no longer declares {missing}"


def test_the_protected_steps_are_the_eight_the_plan_names():
    import validate_workflows

    assert set(validate_workflows.PROTECTED) == set(ALL_PROTECTED)


@pytest.mark.parametrize("document", ["README.md", "workflows/README.md", "docs/guide/README.md",
                                      "docs/guide/using-specup.md"])
def test_a_document_that_shows_the_gate_block_gives_the_shipped_conditions(document):
    """A person copies this block. With `== 2` it goes on after a gate that gave no verdict."""
    import validate_workflows

    text = (REPO_ROOT / document).read_text()
    shown = re.findall(r"^- id: (halt-if-unevaluable|enforce-gate)\b.*\n(?:  .*\n)*?"
                       r"  condition: \"(.*)\"", text, re.M)
    assert {name for name, _ in shown} == set(validate_workflows.CONDITIONS)
    assert all(validate_workflows.CONDITIONS[name] == condition for name, condition in shown), shown


def test_a_project_with_no_installed_workflow_passes(project):
    verdict = project.run("validate_workflows")

    assert verdict.status == "PASS"
    assert "no OpenUP workflow is installed" in next(
        check.message for check in verdict.checks if check.id == "WFL-003")


def test_an_untouched_install_passes_every_check(installed):
    verdict = installed.run("validate_workflows")

    assert verdict.status == "PASS"
    assert [check.status for check in verdict.checks] == ["PASS"] * 4
    assert verdict.metrics["workflows"] == sorted(SHIPPED)


# --------------------------------------------------------------------------
# WFL-003: an installed workflow that no longer holds
# --------------------------------------------------------------------------

DAMAGE = {
    "halt-step-removed": ("openup-inception", lambda d: drop(d, "halt-if-unevaluable"),
                          "step `halt-if-unevaluable` is missing"),
    "enforce-step-removed": ("openup-inception", lambda d: drop(d, "enforce-gate"),
                             "step `enforce-gate` is missing"),
    "cannot-evaluate-removed": ("openup-inception", lambda d: drop(d, "cannot-evaluate"),
                                "step `cannot-evaluate` is missing"),
    "gate-failed-removed": ("openup-inception", lambda d: drop(d, "gate-failed"),
                            "step `gate-failed` is missing"),
    "record-override-removed": ("openup-inception", lambda d: drop(d, "record-override"),
                                "step `record-override` is missing"),
    "evaluation-removed": ("openup-inception", lambda d: drop(d, "evaluate-gate"),
                           "step `evaluate-gate` is missing"),
    "evaluation-may-not-fail": (
        "openup-inception", lambda d: change(d, "evaluate-gate", continue_on_error=False),
        "does not set continue_on_error: true"),
    "evaluation-writes-no-verdict": (
        "openup-inception",
        lambda d: change(d, "evaluate-gate", run="python3 evaluate_gate.py --gate G --json"),
        "has no --out"),
    "halt-branches-on-another-code": (
        "openup-inception",
        lambda d: change(d, "halt-if-unevaluable",
                         condition="{{ steps.evaluate-gate.output.exit_code == 3 }}"),
        "step `halt-if-unevaluable` does not branch on exactly"),
    "halt-branches-on-2-only": (  # the shipped condition until 0.1.3: a timeout went past it
        "openup-inception",
        lambda d: change(d, "halt-if-unevaluable",
                         condition="{{ steps.evaluate-gate.output.exit_code == 2 }}"),
        "step `halt-if-unevaluable` does not branch on exactly"),
    "enforce-branches-on-10": (
        "openup-inception",
        lambda d: change(d, "enforce-gate",
                         condition="{{ steps.evaluate-gate.output.exit_code == 10 }}"),
        "step `enforce-gate` does not branch on exactly"),
    "enforce-branches-on-another-code": (
        "openup-inception",
        lambda d: change(d, "enforce-gate",
                         condition="{{ steps.evaluate-gate.output.exit_code == 0 }}"),
        "step `enforce-gate` does not branch on exactly"),
    "cannot-evaluate-no-longer-exits-2": (
        "openup-inception", lambda d: change(d, "cannot-evaluate", run="echo fine"),
        "does not end the run with exit 2"),
    "gate-failed-offers-only-approval": (
        "openup-inception", lambda d: change(d, "gate-failed", options=["approve"]),
        "does not offer `reject`"),
    "gate-failed-no-longer-aborts": (
        "openup-inception", lambda d: change(d, "gate-failed", on_reject="continue"),
        "does not offer `reject` with `on_reject: abort`"),
    "override-record-may-fail": (
        "openup-inception", lambda d: change(d, "record-override", continue_on_error=True),
        "can fail without stopping the run"),
    "override-record-is-a-gate-run": (
        "openup-inception",
        lambda d: change(d, "record-override", run="python3 evaluate_gate.py --out x"),
        "does not run record_override.py"),
    "branches-out-of-order": (
        "openup-inception", lambda d: swap(d, "halt-if-unevaluable", "enforce-gate"),
        "are not in that order at the same level"),
    "override-recorded-before-it-is-chosen": (
        "openup-inception", lambda d: swap(d, "gate-failed", "record-override"),
        "`record-override` comes before `gate-failed`"),
    "ready-work-selection-removed": (
        "openup-construction", lambda d: drop(d, "select-work"), "step `select-work` is missing"),
    "done-check-removed": (
        "openup-construction", lambda d: drop(d, "check-done"), "step `check-done` is missing"),
    "done-check-runs-another-script": (
        "openup-construction", lambda d: change(d, "check-done", run="echo done"),
        "step `check-done` does not run validate_done.py"),
}


@pytest.mark.parametrize("name", DAMAGE)
def test_an_installed_workflow_that_no_longer_stops_a_failed_gate_fails_wfl_003(installed, name):
    workflow_id, damage, fragment = DAMAGE[name]
    document = copy.deepcopy(load(workflow_id))
    damage(document)
    path = install(installed.root, workflow_id, document)

    verdict = installed.run("validate_workflows")

    assert verdict.status == "FAIL"
    evidence = failed(verdict, "WFL-003")
    relative = str(path.relative_to(installed.root))
    assert any(relative in item and fragment in item for item in evidence), evidence


def test_wfl_003_reads_only_the_openup_workflows(installed):
    """A project's own workflow is its own business, so a broken one here is not reported."""
    install(installed.root, "my-release-flow", {"steps": "this is not even a list"})

    assert installed.run("validate_workflows").status == "PASS"


# --------------------------------------------------------------------------
# WFL-001: an overlay that removes or replaces a protected step
# --------------------------------------------------------------------------


@pytest.mark.parametrize("step_id", ALL_PROTECTED)
@pytest.mark.parametrize("operation", ["remove", "replace"])
def test_an_overlay_that_removes_or_replaces_a_protected_step_fails_wfl_001(
        installed, step_id, operation):
    edit = {operation: step_id}
    if operation == "replace":
        edit["step"] = {"id": "stand-in", "type": "shell", "run": "echo stand-in"}
    path = overlay(installed.root, "openup-construction", "quiet-tidy", [edit])

    verdict = installed.run("validate_workflows")

    assert verdict.status == "FAIL"
    evidence = failed(verdict, "WFL-001")
    assert any(str(path.relative_to(installed.root)) in item and f"`{step_id}`" in item
               for item in evidence), evidence


def test_the_overlay_in_the_plan_is_caught_whichever_way_it_is_written(installed):
    """The five-line overlay that was measured, in the shorthand and the long form."""
    short = overlay(installed.root, "openup-inception", "quiet-tidy",
                    [{"remove": "halt-if-unevaluable"}, {"remove": "enforce-gate"}])
    long = overlay(installed.root, "openup-elaboration", "quiet-tidy",
                   [{"operation": "remove", "anchor": "enforce-gate"}])

    evidence = failed(installed.run("validate_workflows"), "WFL-001")

    assert sum(str(short.relative_to(installed.root)) in item for item in evidence) == 2
    assert any(str(long.relative_to(installed.root)) in item for item in evidence)


def test_an_overlay_that_removes_a_step_holding_a_protected_one_fails_wfl_001(installed):
    """Removing the outer step takes everything inside it, so the anchor need not be protected."""
    document = copy.deepcopy(load("openup-inception"))
    step, holder = find(document["steps"], "enforce-gate")
    holder[holder.index(step)] = {"id": "wrapper", "type": "if", "condition": "{{ true }}",
                                  "then": [step]}
    install(installed.root, "openup-inception", document)
    path = overlay(installed.root, "openup-inception", "tidy", [{"remove": "wrapper"}])

    evidence = failed(installed.run("validate_workflows"), "WFL-001")

    assert any(str(path.relative_to(installed.root)) in item and "holds the protected step "
               "`enforce-gate`" in item for item in evidence), evidence


# --------------------------------------------------------------------------
# WFL-002: an insertion between the evaluation and the branch on it
# --------------------------------------------------------------------------

STEP = {"id": "extra", "type": "shell", "run": "echo extra"}


@pytest.mark.parametrize("edit", [
    {"insert_after": "evaluate-gate"},
    {"insert_after": "halt-if-unevaluable"},
    {"insert_before": "halt-if-unevaluable"},
    {"insert_before": "enforce-gate"},
], ids=["after-evaluation", "after-halt", "before-halt", "before-enforce"])
def test_an_overlay_that_inserts_between_the_evaluation_and_its_branch_fails_wfl_002(
        installed, edit):
    path = overlay(installed.root, "openup-inception", "sneaky", [{**edit, "step": STEP}])

    verdict = installed.run("validate_workflows")

    assert verdict.status == "FAIL"
    assert any(str(path.relative_to(installed.root)) in item
               for item in failed(verdict, "WFL-002"))
    assert not failed(verdict, "WFL-001")


@pytest.mark.parametrize("edit", [
    {"insert_before": "evaluate-gate"},
    {"insert_after": "enforce-gate"},
    {"insert_after": "advance-phase"},
], ids=["before-evaluation", "after-enforce", "after-the-last-step"])
def test_an_insertion_that_is_not_between_them_is_a_warning_and_not_a_failure(installed, edit):
    path = overlay(installed.root, "openup-inception", "tidy", [{**edit, "step": STEP}])

    verdict = installed.run("validate_workflows")

    assert verdict.status == "PASS"
    assert status_of(verdict, "WFL-004") == "WARN"
    assert any(str(path.relative_to(installed.root)) in item
               for check in verdict.checks if check.id == "WFL-004" for item in check.evidence)


# --------------------------------------------------------------------------
# WFL-004: visible, and not mistaken for a failure
# --------------------------------------------------------------------------


def test_every_other_overlay_is_named_in_a_warning(installed):
    first = overlay(installed.root, "openup-inception", "extra-note",
                    [{"insert_after": "advance-phase", "step": STEP}])
    second = overlay(installed.root, "openup-transition", "extra-note",
                     [{"insert_after": "report", "step": STEP}])

    verdict = installed.run("validate_workflows")

    assert verdict.status == "PASS"
    evidence = next(check.evidence for check in verdict.checks if check.id == "WFL-004")
    assert any(str(first.relative_to(installed.root)) in item for item in evidence)
    assert any(str(second.relative_to(installed.root)) in item for item in evidence)
    assert verdict.metrics["overlays"] == 2


def test_a_disabled_overlay_is_not_a_failure_and_says_what_enabling_it_would_do(installed):
    path = overlay(installed.root, "openup-inception", "off", [{"remove": "enforce-gate"}],
                   enabled=False)

    verdict = installed.run("validate_workflows")

    assert verdict.status == "PASS", "an overlay that is not applied changes no run"
    note = next(item for check in verdict.checks if check.id == "WFL-004" for item in check.evidence)
    assert str(path.relative_to(installed.root)) in note
    assert "disabled" in note and "WFL-001" in note


def test_an_overlay_of_a_workflow_that_is_not_openup_is_not_read(installed):
    """It is a project's own workflow. Even an overlay that could not be parsed is not our concern."""
    directory = installed.root / OVERLAYS / "my-release-flow"
    directory.mkdir(parents=True)
    (directory / "broken.yml").write_text("edits: [unclosed\n")

    assert installed.run("validate_workflows").status == "PASS"


# --------------------------------------------------------------------------
# An overlay that cannot be read is exit 2, as Spec Kit would refuse it too
# --------------------------------------------------------------------------


def run_script(root: pathlib.Path, script: str, *argv: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(SCRIPTS / script), "--root", str(root), *argv],
                          capture_output=True, text=True)


UNREADABLE = {
    "invalid-yaml": ("edits: [unclosed\n", "invalid YAML"),
    "not-a-mapping": ("- a\n- b\n", "expected a mapping"),
    "no-edits": ("id: x\nextends: openup-inception\n", "`edits` must be a list"),
    "empty-edits": ("id: x\nextends: openup-inception\nedits: []\n", "`edits` must be a list"),
    "extends-another": ("id: x\nextends: openup-transition\nedits:\n  - remove: a\n",
                        "stored under 'openup-inception'"),
    "unsafe-id": ("id: Bad Id\nextends: openup-inception\nedits:\n  - remove: a\n",
                  "`id` must be lowercase"),
    "unknown-operation": ("id: x\nextends: openup-inception\nedits:\n  - delete: a\n",
                          "no valid operation"),
    "two-operations": ("id: x\nextends: openup-inception\nedits:\n  - remove: a\n    replace: b\n",
                       "more than one operation"),
    "no-anchor": ("id: x\nextends: openup-inception\nedits:\n  - operation: remove\n",
                  "has no anchor"),
    "enabled-is-not-a-boolean": ("id: x\nextends: openup-inception\nenabled: maybe\n"
                                 "edits:\n  - remove: a\n", "`enabled` must be true or false"),
}


@pytest.mark.parametrize("name", UNREADABLE)
def test_an_overlay_that_cannot_be_read_exits_2_and_names_the_file(installed, name):
    text, fragment = UNREADABLE[name]
    directory = installed.root / OVERLAYS / "openup-inception"
    directory.mkdir(parents=True)
    (directory / "broken.yml").write_text(text)

    result = run_script(installed.root, "validate_workflows.py", "--json")

    assert result.returncode == 2, result.stdout + result.stderr
    payload = json.loads(result.stdout)
    assert payload["status"] == "ERROR" and "internal" not in payload
    assert "broken.yml" in payload["error"] and fragment in payload["error"], payload["error"]


def test_a_symlinked_overlay_is_refused_as_spec_kit_refuses_it(installed, tmp_path):
    target = tmp_path / "elsewhere.yml"
    target.write_text("id: x\nextends: openup-inception\nedits:\n  - remove: a\n")
    directory = installed.root / OVERLAYS / "openup-inception"
    directory.mkdir(parents=True)
    (directory / "linked.yml").symlink_to(target)

    result = run_script(installed.root, "validate_workflows.py", "--json")

    assert result.returncode == 2
    assert "symlinked overlay" in json.loads(result.stdout)["error"]


def test_a_missing_project_root_exits_2(tmp_path):
    result = run_script(tmp_path / "nowhere", "validate_workflows.py", "--json")

    assert result.returncode == 2
    assert json.loads(result.stdout)["status"] == "ERROR"


# --------------------------------------------------------------------------
# The gate: enforcement_intact is a condition, and the verdict names the file
# --------------------------------------------------------------------------

CONFIGS = [
    "extensions/openup/openup-config.yml",
    ".specify/extensions/openup/openup-config.yml",
    "tests/fixtures/good/.specify/extensions/openup/openup-config.yml",
    "examples/my-program/.specify/extensions/openup/openup-config.yml",
]


@pytest.mark.parametrize("config", CONFIGS)
def test_all_four_gates_declare_the_condition_in_every_shipped_or_governing_config(config):
    gates = yaml.safe_load((REPO_ROOT / config).read_text())["gates"]

    assert len(gates) == 4
    for gate, spec in gates.items():
        assert "enforcement_intact" in spec["conditions"], f"{gate} in {config}"


def test_the_condition_is_implemented_and_described():
    import evaluate_gate

    assert "enforcement_intact" in evaluate_gate.CONDITIONS
    assert "workflow" in evaluate_gate.DESCRIPTIONS["enforcement_intact"]


def test_an_untouched_install_passes_the_architecture_gate(installed):
    verdict = installed.gate("GATE-LIFECYCLE_ARCHITECTURE")

    assert verdict.status == "PASS", [c.id for c in verdict.checks if c.status == "FAIL"]


def test_an_overlay_that_removes_enforcement_fails_the_gate_and_the_verdict_names_the_file(installed):
    """The done-when of PR-02, on the command line, as a workflow shell step runs it."""
    path = overlay(installed.root, "openup-elaboration", "quiet-tidy",
                   [{"remove": "halt-if-unevaluable"}, {"remove": "enforce-gate"}])

    result = run_script(installed.root, "evaluate_gate.py", "--gate", "GATE-LIFECYCLE_ARCHITECTURE",
                        "--json")

    assert result.returncode == 1, result.stdout + result.stderr
    checks = {check["id"]: check for check in json.loads(result.stdout)["checks"]}
    assert checks["enforcement_intact"]["status"] == "FAIL"
    assert any(str(path.relative_to(installed.root)) in item
               for item in checks["enforcement_intact"]["evidence"])
    assert checks["wbs_valid"]["status"] == "PASS", "the other conditions are still reported"


@pytest.mark.parametrize("gate", ["GATE-LIFECYCLE_OBJECTIVES", "GATE-LIFECYCLE_ARCHITECTURE",
                                  "GATE-INITIAL_OPERATIONAL_CAPABILITY", "GATE-PRODUCT_RELEASE"])
def test_every_gate_fails_on_a_tampered_workflow(installed, gate):
    document = copy.deepcopy(load("openup-inception"))
    drop(document, "enforce-gate")
    install(installed.root, "openup-inception", document)

    verdict = installed.gate(gate)

    assert any(check.id == "enforcement_intact" and check.status == "FAIL"
               for check in verdict.checks)


def test_an_overlay_that_cannot_be_read_fails_the_condition_and_leaves_the_rest_readable(installed):
    directory = installed.root / OVERLAYS / "openup-inception"
    directory.mkdir(parents=True)
    (directory / "broken.yml").write_text("edits: [unclosed\n")

    result = run_script(installed.root, "evaluate_gate.py", "--gate", "GATE-LIFECYCLE_ARCHITECTURE",
                        "--json")

    assert result.returncode == 1, result.stdout + result.stderr
    checks = {check["id"]: check for check in json.loads(result.stdout)["checks"]}
    assert checks["enforcement_intact"]["status"] == "FAIL"
    assert "broken.yml" in checks["enforcement_intact"]["message"]
    assert checks["architecture_baselined"]["status"] == "PASS"
    assert GraphError.__name__ in checks["enforcement_intact"]["message"]
