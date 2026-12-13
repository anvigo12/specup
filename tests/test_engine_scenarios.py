"""What a gate verdict does to a run, under the real Spec Kit engine.

`NON-FR-CORE-0002` is a rule about exit codes. A workflow turns an exit code into a
consequence, so the rule is only worth as much as what the engine does with it. These tests run
a stand-in workflow (`engine_harness.py`) over a project and read what the engine recorded.

The consequences that must hold:

  * exit 0   the run goes on, and the last step runs;
  * exit 1   the run pauses at the gate step, and the last step does not run;
  * exit 2   the run fails on the setup-fault branch, and the last step does not run;
  * any other code, from a timeout, a missing command or a killed process, does what exit 2 does;
  * override a person who answers `override` at the gate leaves a record of the verdict they
             were shown, and a run that cannot leave that record stops;
  * overlay an overlay that removes the branches on the exit code lets the run complete. The
             verdict then says so and names the file, which is all a verdict can do.

Before the exit-code contract was closed, a malformed configuration exited 1. The run paused at
the gate with an empty verdict on screen, and a person was offered `override`. The verdict file
it pointed at was the one from an earlier run, and that run had passed. These tests are the
scenario that showed it, kept as a regression.

The module skips, and says so, when Spec Kit is not installed. A green test that did not run the
engine would be worse than a skip. `test_workflows.py` follows the same rule.

Not asserted here: that `specify workflow run` exits 0 on a run that is paused. It does on
Spec Kit 1.0.6, and a script cannot tell a pause from a pass by the exit status. That is a fact
about the engine, and it changes when the engine changes.
"""

from __future__ import annotations

import hashlib
import json
import pathlib
import re
import subprocess
import sys

import pytest
from engine_harness import (
    CONFIG_FILE,
    ENGINE_AVAILABLE,
    GATE,
    VERDICT_FILE,
    WORKFLOW_ID,
    EngineRun,
    add_overlay,
    edit_yaml,
    engine_project,
    remove_every_high_risk_mitigation,
    resume_with_answer,
    run_workflow,
)

pytestmark = pytest.mark.skipif(not ENGINE_AVAILABLE, reason="specify-cli is not installed")


@pytest.fixture
def project(tmp_path: pathlib.Path) -> pathlib.Path:
    return engine_project(tmp_path)


def edit_the_evaluation(project: pathlib.Path, **edits) -> None:
    """Change fields of the installed `evaluate-gate` step."""
    def edit(document):
        next(s for s in document["steps"] if s["id"] == "evaluate-gate").update(edits)
    edit_yaml(project / ".specify" / "workflows" / WORKFLOW_ID / "workflow.yml", edit)


@pytest.mark.parametrize("edits", [
    {"run": "no-such-command --gate G"}, {"run": "sleep 30", "timeout": 1},
    {"run": "sh -c 'kill -9 $$'"}], ids=["command-not-found", "timeout", "killed"])
def test_a_gate_that_ends_with_no_verdict_stops_the_run(project, edits):
    """Until 0.1.3 the run stopped on exit 2 only, so each of these went on to the next phase."""
    edit_the_evaluation(project, **edits)

    run = run_workflow(project)

    assert run.exit_code("evaluate-gate") not in (0, 1, 2)
    assert run.status == "failed", run.process.stdout + run.process.stderr
    assert run.exit_code("cannot-evaluate") == 2
    stopped_before_advancing(run)


STALE_PASS = {"validator": "gate:GATE-LIFECYCLE_ARCHITECTURE", "status": "PASS", "checks": [],
              "metrics": {"planted": True}}


def stopped_before_advancing(run: EngineRun) -> None:
    assert "advance-phase" not in run.steps, (
        f"the run went on past the gate: {list(run.steps)}"
    )


def test_a_healthy_graph_passes_the_gate_and_the_run_goes_on(project):
    """The control. Without it, every other scenario could be failing for a reason of its own."""
    run = run_workflow(project)

    assert run.status == "completed", run.process.stdout + run.process.stderr
    assert run.exit_code("evaluate-gate") == 0
    assert "ADVANCED" in run.stdout("advance-phase")


def test_a_gate_that_fails_pauses_the_run_for_a_human(project):
    """Exit 1 still means a governance failure, and the run still stops for a person to decide."""
    remove_every_high_risk_mitigation(project)

    run = run_workflow(project)

    assert run.status == "paused", run.process.stdout + run.process.stderr
    assert run.exit_code("evaluate-gate") == 1
    assert run.steps["gate-failed"]["status"] == "paused"
    stopped_before_advancing(run)

    verdict = json.loads((project / VERDICT_FILE).read_text())
    assert verdict["status"] == "FAIL"
    assert any(check["id"] == "all_high_risks_have_mitigation" and check["status"] == "FAIL"
               for check in verdict["checks"])


def break_the_yaml(project: pathlib.Path) -> None:
    """The reproduction in the plan: PR-01. The configuration is not valid YAML."""
    with (project / CONFIG_FILE).open("a") as handle:
        handle.write("traceability: [unclosed\n")


def empty_a_section(project: pathlib.Path) -> None:
    """The file parses, and a section the loader indexes into holds nothing."""
    edit_yaml(project / CONFIG_FILE, lambda document: document.update(artifacts=None))


@pytest.mark.parametrize("damage", [break_the_yaml, empty_a_section],
                         ids=["config-is-not-yaml", "config-section-is-empty"])
def test_a_gate_that_cannot_be_evaluated_fails_the_run_and_never_offers_override(project, damage):
    """A setup fault is not a governance failure, so nobody is asked to override it.

    The first damage ends as a refusal somebody wrote. The second has no message written for
    it, so it ends as an unexpected exception, and only the guard around every command turns it
    into exit 2. Both have to take the same branch.
    """
    damage(project)
    # The verdict of an earlier run that passed. The scenario in the plan planted exactly this.
    verdict_file = project / VERDICT_FILE
    verdict_file.parent.mkdir(parents=True, exist_ok=True)
    verdict_file.write_text(json.dumps(STALE_PASS))

    run = run_workflow(project)

    assert run.status == "failed", run.process.stdout + run.process.stderr
    assert run.exit_code("evaluate-gate") == 2
    assert run.exit_code("cannot-evaluate") == 2
    assert "gate-failed" not in run.steps, "a person was offered override for a setup fault"
    assert "record-override" not in run.steps
    stopped_before_advancing(run)

    verdict = json.loads(run.stdout("evaluate-gate"))
    assert verdict["status"] == "ERROR"
    # The file the failed run points a person at describes this run, not the earlier one.
    assert json.loads(verdict_file.read_text()) == verdict


# --------------------------------------------------------------------------
# An override is recorded from the verdict the person was shown (REQ-GATE-0002 to 0004)
# --------------------------------------------------------------------------

OVERRIDES = ".specify/evidence/overrides"


def pause_at_a_failed_gate(project: pathlib.Path) -> EngineRun:
    """Run to the gate prompt, where the engine stops and waits for a person."""
    remove_every_high_risk_mitigation(project)
    paused = run_workflow(project)
    assert paused.status == "paused", paused.process.stdout + paused.process.stderr
    assert paused.run_id and paused.steps["gate-failed"]["status"] == "paused"
    return paused


def test_an_override_is_recorded_from_the_verdict_the_person_was_shown(project):
    """The record holds the verdict the gate step wrote. It does not evaluate the gate again."""
    paused = pause_at_a_failed_gate(project)
    shown = (project / VERDICT_FILE).read_bytes()

    run = resume_with_answer(project, paused.run_id, "override")

    assert run.status == "completed", run.process.stdout
    assert run.exit_code("record-override") == 0
    order = list(run.steps)
    assert order.index("record-override") < order.index("advance-phase")

    record = json.loads((project / OVERRIDES / f"{paused.run_id}.json").read_text())
    assert record["verdict"] == json.loads(shown)
    assert record["verdict_sha256"] == hashlib.sha256(shown).hexdigest()
    assert record["run_id"] == paused.run_id
    assert record["gate"] == GATE
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", record["overridden_at"])
    assert "status" not in record, "an override record must never read as a verdict that passed"


def test_an_override_that_cannot_be_recorded_stops_the_run(project):
    """It used to carry `continue_on_error`, so the run completed with no record at all."""
    paused = pause_at_a_failed_gate(project)
    blocker = project / OVERRIDES
    blocker.parent.mkdir(parents=True, exist_ok=True)
    blocker.write_text("a file stands where the directory of records belongs\n")

    run = resume_with_answer(project, paused.run_id, "override")

    assert run.status == "failed", run.process.stdout
    assert run.exit_code("record-override") == 2
    stopped_before_advancing(run)


def test_an_override_of_a_verdict_that_is_no_longer_a_failure_stops_the_run(project):
    """The person was shown a FAIL. A file that now says PASS is not what they were shown."""
    paused = pause_at_a_failed_gate(project)
    (project / VERDICT_FILE).write_text(json.dumps(STALE_PASS))

    run = resume_with_answer(project, paused.run_id, "override")

    assert run.status == "failed", run.process.stdout
    assert run.exit_code("record-override") == 2
    stopped_before_advancing(run)
    record = json.loads((project / OVERRIDES / f"{paused.run_id}.json").read_text())
    assert record["status"] == "ERROR", "no override was recorded, and the file says so"


def test_a_rejection_records_no_override(project):
    paused = pause_at_a_failed_gate(project)

    run = resume_with_answer(project, paused.run_id, "reject")

    assert "record-override" not in run.steps
    stopped_before_advancing(run)
    assert not (project / OVERRIDES).exists()


# --------------------------------------------------------------------------
# An overlay can remove the branches, and the verdict says so (REQ-GATE-0005)
# --------------------------------------------------------------------------

REMOVE_THE_BRANCHES = [{"remove": "halt-if-unevaluable"}, {"remove": "enforce-gate"}]


def test_an_overlay_that_removes_the_branches_lets_the_run_complete_and_the_verdict_names_it(project):
    """The workflow cannot protect itself. A five-line overlay makes the engine skip the branches.

    This test records both halves. The run completes, because nothing in the workflow layer can
    stop that. The verdict, which the gate step still writes, fails and names the overlay file,
    so the change is on record whether or not the changed workflow listens.
    """
    overlay_file = add_overlay(project, REMOVE_THE_BRANCHES)

    run = run_workflow(project)

    assert run.status == "completed", run.process.stdout + run.process.stderr
    assert "enforce-gate" not in run.steps, "the overlay did take effect"
    assert run.exit_code("evaluate-gate") == 1, "the only thing wrong is the overlay"
    verdict = json.loads((project / VERDICT_FILE).read_text())
    assert verdict["status"] == "FAIL"
    check = next(c for c in verdict["checks"] if c["id"] == "enforcement_intact")
    assert check["status"] == "FAIL"
    assert any(str(overlay_file.relative_to(project)) in item for item in check["evidence"])


def test_the_gate_command_fails_on_the_overlay_without_the_workflow(project):
    """The done-when of PR-02: the evaluator, run by itself, exits 1 and names the overlay file."""
    overlay_file = add_overlay(project, REMOVE_THE_BRANCHES)

    process = subprocess.run(
        [sys.executable, str(project / ".specify/extensions/openup/scripts/python/evaluate_gate.py"),
         "--root", str(project), "--gate", GATE, "--json"],
        capture_output=True, text=True,
    )

    assert process.returncode == 1, process.stdout + process.stderr
    checks = {c["id"]: c for c in json.loads(process.stdout)["checks"]}
    assert checks["enforcement_intact"]["status"] == "FAIL"
    assert any(str(overlay_file.relative_to(project)) in item
               for item in checks["enforcement_intact"]["evidence"])


def test_an_overlay_that_leaves_the_branches_alone_still_works(project):
    """Customisation is legal. It is reported as a warning, and the run goes on as before."""
    overlay_file = add_overlay(project, [{"insert_after": "advance-phase", "step": {
        "id": "say-so", "type": "shell", "run": "echo ADDED-BY-OVERLAY"}}], overlay_id="polite")

    run = run_workflow(project)

    assert run.status == "completed", run.process.stdout + run.process.stderr
    assert run.exit_code("evaluate-gate") == 0
    assert "ADDED-BY-OVERLAY" in run.stdout("say-so")
    verdict = json.loads(
        subprocess.run(
            [sys.executable, str(project / ".specify/extensions/openup/scripts/python/"
                                 "validate_workflows.py"), "--root", str(project), "--json"],
            capture_output=True, text=True).stdout)
    warning = next(c for c in verdict["checks"] if c["id"] == "WFL-004")
    assert warning["status"] == "WARN"
    assert any(str(overlay_file.relative_to(project)) in item for item in warning["evidence"])
