"""A gate that has no conditions must fail (REQ-GATE-0006).

`Verdict.status` is FAIL only when a check fails. A gate with no checks therefore passed:
measured in PR-17 of `.claude/plans/production-readiness.md`, a gate whose condition list was
empty gave `status: PASS`, exit 0. The condition list of a gate is one key in one file, which
makes it the cheapest thing in the configuration to empty.

`evaluate()` now fails such a gate with `GATE-000`, the check that already fails an unknown
gate name. These tests cover an empty list, a missing key and a null, for every gate, through
the function, through the command, through the nested evaluation in `all_gates_passed`, and
through the audit.

They do NOT test what a gate with conditions does. Every other test in this directory does.
"""

from __future__ import annotations

import json
import pathlib
import subprocess
import sys

import pytest

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS = REPO_ROOT / "extensions" / "openup" / "scripts" / "python"

ARCHITECTURE = "GATE-LIFECYCLE_ARCHITECTURE"
GATES = ("GATE-LIFECYCLE_OBJECTIVES", ARCHITECTURE, "GATE-INITIAL_OPERATIONAL_CAPABILITY",
         "GATE-PRODUCT_RELEASE")


def empty(gate: str, how: str):
    """A mutation that leaves `gate` with no conditions, in one of three ways."""
    def mutate(document: dict) -> None:
        if how == "empty-list":
            document["gates"][gate]["conditions"] = []
        elif how == "null":
            document["gates"][gate]["conditions"] = None
        else:
            del document["gates"][gate]["conditions"]
    return mutate


def run_gate(root: pathlib.Path, gate: str, *extra: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(SCRIPTS / "evaluate_gate.py"), "--root", str(root), "--gate", gate,
         "--json", *extra],
        capture_output=True, text=True,
    )


def failing_ids(verdict) -> list[str]:
    return [check.id for check in verdict.checks if check.status == "FAIL"]


# --------------------------------------------------------------------------
# The gate fails, whichever way it was emptied
# --------------------------------------------------------------------------


@pytest.mark.parametrize("how", ["empty-list", "null", "missing-key"])
@pytest.mark.parametrize("gate", GATES)
def test_a_gate_with_no_conditions_fails_with_gate_000(project, gate, how):
    project.config(empty(gate, how))

    verdict = project.gate(gate)

    assert verdict.status == "FAIL"
    assert failing_ids(verdict) == ["GATE-000"]
    check = verdict.checks[0]
    assert gate in check.message and "no conditions" in check.message


def test_the_message_names_the_key_to_fix(project):
    project.config(empty(ARCHITECTURE, "empty-list"))

    verdict = project.gate(ARCHITECTURE)

    assert verdict.checks[0].evidence == [
        f"list at least one condition under gates.{ARCHITECTURE}.conditions"]


def test_the_command_exits_1_and_writes_the_same_failure_to_out(project, tmp_path):
    """The exit code is what a workflow branches on, and the file is what a person is shown."""
    project.config(empty(ARCHITECTURE, "empty-list"))
    out = tmp_path / "verdict.json"

    result = run_gate(project.root, ARCHITECTURE, "--out", str(out))

    assert result.returncode == 1, result.stdout + result.stderr
    payload = json.loads(result.stdout)
    assert payload["status"] == "FAIL"
    assert [check["id"] for check in payload["checks"]] == ["GATE-000"]
    assert json.loads(out.read_text()) == payload


# --------------------------------------------------------------------------
# What does not change
# --------------------------------------------------------------------------


def test_an_unknown_gate_still_fails_with_its_own_message(project):
    verdict = project.gate("GATE-NO_SUCH_THING")

    assert failing_ids(verdict) == ["GATE-000"]
    assert "unknown gate" in verdict.checks[0].message


def test_a_gate_with_conditions_is_not_affected(project):
    verdict = project.gate(ARCHITECTURE)

    assert verdict.status == "PASS", failing_ids(verdict)
    assert len(verdict.checks) == 8


def test_one_condition_is_not_an_empty_gate(project):
    """The rule is about nothing, and not about few. A short list is a project's decision."""
    project.config(lambda document: document["gates"][ARCHITECTURE].update(
        conditions=["wbs_valid"]))

    verdict = project.gate(ARCHITECTURE)

    assert verdict.status == "PASS"
    assert [check.id for check in verdict.checks] == ["wbs_valid"]


# --------------------------------------------------------------------------
# The two places that read a gate's verdict
# --------------------------------------------------------------------------


def test_an_empty_prior_gate_fails_the_release_gate_that_requires_every_prior_gate(project):
    """`all_gates_passed` evaluates the other gates. An empty one must not count as passed."""
    before = project.gate("GATE-PRODUCT_RELEASE")
    before_evidence = next(c.evidence for c in before.checks if c.id == "all_gates_passed")
    assert not any(ARCHITECTURE in item for item in before_evidence), \
        "the control: with its conditions the gate is not the one that fails"

    project.config(empty(ARCHITECTURE, "empty-list"))
    after = project.gate("GATE-PRODUCT_RELEASE")

    check = next(c for c in after.checks if c.id == "all_gates_passed")
    assert check.status == "FAIL"
    assert any(ARCHITECTURE in item for item in check.evidence)


def test_the_audit_fails_when_the_gate_of_the_current_phase_is_empty(project):
    """The fixture is in ELABORATION. The audit evaluates the gate for the phase it is in."""
    import audit

    class Args:
        root = str(project.root)
        json = False

    clean, clean_code = audit.audit(Args())
    assert clean["sections"]["gate"]["status"] == "PASS", "the control"
    assert clean_code == 0

    project.config(empty(ARCHITECTURE, "empty-list"))
    report, code = audit.audit(Args())

    assert report["sections"]["gate"]["status"] == "FAIL"
    assert code == 1
