"""What a gate verdict does to a run, under the real Spec Kit engine.

`NON-FR-CORE-0002` is a rule about exit codes. A workflow turns an exit code into a
consequence, so the rule is only worth as much as what the engine does with it. These tests run
a stand-in workflow (`engine_harness.py`) over a project and read what the engine recorded.

The consequences that must hold:

  * exit 0   the run goes on, and the last step runs;
  * exit 1   the run pauses at the gate step, and the last step does not run;
  * exit 2   the run fails on the setup-fault branch, and the last step does not run.

Before the exit-code contract was closed, a malformed configuration exited 1. The run paused at
the gate with an empty verdict on screen, and a person was offered `override`. These tests are
the scenario that showed it, kept as a regression.

The module skips, and says so, when Spec Kit is not installed. A green test that did not run the
engine would be worse than a skip. `test_workflows.py` follows the same rule.

Not asserted here: that `specify workflow run` exits 0 on a run that is paused. It does on
Spec Kit 1.0.6, and a script cannot tell a pause from a pass by the exit status. That is a fact
about the engine, and it changes when the engine changes.
"""

from __future__ import annotations

import json
import pathlib

import pytest
from engine_harness import (
    CONFIG_FILE,
    ENGINE_AVAILABLE,
    VERDICT_FILE,
    EngineRun,
    edit_yaml,
    engine_project,
    remove_every_high_risk_mitigation,
    run_workflow,
)

pytestmark = pytest.mark.skipif(not ENGINE_AVAILABLE, reason="specify-cli is not installed")


@pytest.fixture
def project(tmp_path: pathlib.Path) -> pathlib.Path:
    return engine_project(tmp_path)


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

    run = run_workflow(project)

    assert run.status == "failed", run.process.stdout + run.process.stderr
    assert run.exit_code("evaluate-gate") == 2
    assert run.exit_code("cannot-evaluate") == 2
    assert "gate-failed" not in run.steps, "a person was offered override for a setup fault"
    assert "record-override" not in run.steps
    stopped_before_advancing(run)

    verdict = json.loads(run.stdout("evaluate-gate"))
    assert verdict["status"] == "ERROR"
