"""An override is recorded from the verdict the person was shown, or the run stops.

A phase workflow offers `override` when a gate fails. Choosing it is a person's authority, and
the record is what stops it being invisible: an undocumented override is indistinguishable from
a gate that never ran. Three requirements say what the record must be.

  REQ-GATE-0002  An override record must contain the verdict that the gate step wrote.
  REQ-GATE-0003  An override record must name the run and the time of the override.
  REQ-GATE-0004  A workflow must stop when it cannot record an override.

Before these tests existed the `record-override` step ran the gate again, so the record held a
verdict from the moment of the override and not the one the person had seen. The step also
carried `continue_on_error`, so an override that could not be recorded went on to complete and
left nothing at all.

The first half of this file tests the command. The second half tests the four shipped workflows,
because the command is only as good as the step that calls it. The engine scenarios in
`test_engine_scenarios.py` run the step for real.
"""

from __future__ import annotations

import datetime
import hashlib
import json
import pathlib
import re
import subprocess
import sys

import pytest
import yaml

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPT = REPO_ROOT / "extensions" / "openup" / "scripts" / "python" / "record_override.py"
WORKFLOWS = sorted((REPO_ROOT / "workflows").glob("*/workflow.yml"))

GATE = "GATE-LIFECYCLE_ARCHITECTURE"
VERDICT = {
    "validator": f"gate:{GATE}",
    "status": "FAIL",
    "checks": [
        {"id": "all_high_risks_have_mitigation", "status": "FAIL",
         "message": "1 violation(s)", "evidence": ["RISK-0007: no mitigation"]},
        {"id": "wbs_valid", "status": "PASS", "message": "ok", "evidence": []},
    ],
    "metrics": {"gate": GATE, "phase": "ELABORATION", "conditions": 6, "failed": 1},
}


def write_verdict(directory: pathlib.Path, document=VERDICT) -> pathlib.Path:
    path = directory / "verdict.json"
    path.write_text(json.dumps(document, indent=2) + "\n")
    return path


def record(tmp_path: pathlib.Path, *extra: str, verdict: pathlib.Path | None = None,
           run_id: str = "6ec0521a", gate: str = GATE, out: pathlib.Path | None = None):
    """Run the command the way a workflow step runs it, and return the finished process."""
    verdict = verdict or tmp_path / "verdict.json"
    out = out or tmp_path / "override.json"
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--root", str(tmp_path), "--gate", gate,
         "--verdict", str(verdict.relative_to(tmp_path)) if verdict.is_relative_to(tmp_path)
         else str(verdict),
         "--run-id", run_id, "--out", str(out), *extra],
        capture_output=True, text=True,
    )


@pytest.fixture
def shown(tmp_path) -> pathlib.Path:
    """The verdict file a gate step left behind, which is what a person was shown."""
    return write_verdict(tmp_path)


# --------------------------------------------------------------------------
# The record holds the verdict, the run and the time
# --------------------------------------------------------------------------


def test_the_record_contains_the_verdict_the_gate_step_wrote(tmp_path, shown):
    result = record(tmp_path)

    assert result.returncode == 0, result.stdout + result.stderr
    written = json.loads((tmp_path / "override.json").read_text())
    assert written["verdict"] == VERDICT
    assert written["verdict_sha256"] == hashlib.sha256(shown.read_bytes()).hexdigest()
    assert written["gate"] == GATE
    assert written["verdict_file"] == "verdict.json"


def test_the_record_names_the_run_and_the_time_of_the_override(tmp_path, shown):
    before = datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0)

    result = record(tmp_path, run_id="d912d6ef")

    after = datetime.datetime.now(datetime.timezone.utc)
    assert result.returncode == 0, result.stdout + result.stderr
    written = json.loads((tmp_path / "override.json").read_text())
    assert written["run_id"] == "d912d6ef"
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", written["overridden_at"])
    stamped = datetime.datetime.strptime(written["overridden_at"], "%Y-%m-%dT%H:%M:%SZ")
    assert before <= stamped.replace(tzinfo=datetime.timezone.utc) <= after


def test_the_record_has_no_status_so_it_cannot_read_as_a_verdict_that_passed(tmp_path, shown):
    record(tmp_path)

    written = json.loads((tmp_path / "override.json").read_text())
    assert "status" not in written
    assert written["kind"] == "override"


def test_json_output_is_the_record_that_was_written(tmp_path, shown):
    result = record(tmp_path, "--json")

    assert result.returncode == 0
    assert json.loads(result.stdout) == json.loads((tmp_path / "override.json").read_text())


def test_text_output_says_what_was_recorded_and_where(tmp_path, shown):
    result = record(tmp_path)

    assert f"recorded the override of {GATE} for run 6ec0521a" in result.stdout
    assert "override.json" in result.stdout


def test_the_verdict_is_read_relative_to_the_root(tmp_path):
    (tmp_path / "evidence").mkdir()
    write_verdict(tmp_path / "evidence")

    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--root", str(tmp_path), "--gate", GATE,
         "--verdict", "evidence/verdict.json", "--run-id", "r1",
         "--out", str(tmp_path / "override.json")],
        capture_output=True, text=True,
    )

    assert result.returncode == 0, result.stdout + result.stderr


def test_the_command_does_not_evaluate_the_gate_again(tmp_path, shown):
    """The root holds no governance tree at all. A command that evaluated would exit 2 here."""
    assert not (tmp_path / ".specify").exists()

    result = record(tmp_path)

    assert result.returncode == 0, result.stdout + result.stderr


# --------------------------------------------------------------------------
# It refuses, with exit 2 and no record, when it cannot honestly record
# --------------------------------------------------------------------------


def overwrite(path: pathlib.Path, text: str) -> None:
    path.write_text(text)


REFUSALS = {
    "verdict-missing": (lambda tmp: (tmp / "verdict.json").unlink(), "cannot be read"),
    "verdict-not-json": (lambda tmp: overwrite(tmp / "verdict.json", "{ not json"), "is not JSON"),
    "verdict-not-an-object": (lambda tmp: overwrite(tmp / "verdict.json", "[1, 2]"),
                              "is not a verdict object"),
    "verdict-from-another-gate": (
        lambda tmp: write_verdict(tmp, {**VERDICT, "validator": "gate:GATE-PRODUCT_RELEASE"}),
        "not from gate:" + GATE),
    "verdict-passed": (lambda tmp: write_verdict(tmp, {**VERDICT, "status": "PASS"}),
                       "an override records a gate that failed"),
    "verdict-is-an-error-record": (
        lambda tmp: write_verdict(tmp, {"validator": f"gate:{GATE}", "status": "ERROR",
                                        "error": "could not evaluate"}),
        "an override records a gate that failed"),
}


@pytest.mark.parametrize("name", REFUSALS)
def test_it_refuses_a_verdict_that_is_not_a_failed_verdict_for_this_gate(tmp_path, shown, name):
    damage, fragment = REFUSALS[name]
    damage(tmp_path)

    result = record(tmp_path, "--json")

    assert result.returncode == 2, "nothing here is a governance finding, so never exit 1"
    assert "Traceback" not in result.stderr
    payload = json.loads(result.stdout)
    assert payload["status"] == "ERROR" and fragment in payload["error"], payload
    assert "internal" not in payload
    # The file says that no override was recorded. It never holds a record of one.
    written = json.loads((tmp_path / "override.json").read_text())
    assert written["status"] == "ERROR" and "kind" not in written


def test_it_refuses_an_empty_run_id(tmp_path, shown):
    result = record(tmp_path, run_id="  ")

    assert result.returncode == 2
    assert "--run-id is empty" in result.stderr


def test_it_exits_2_when_the_record_cannot_be_written(tmp_path, shown):
    blocker = tmp_path / "overrides"
    blocker.write_text("a file stands where the directory belongs\n")

    result = record(tmp_path, out=blocker / "override.json")

    assert result.returncode == 2, result.stdout + result.stderr
    assert "cannot record an override" in result.stderr
    assert "Traceback" not in result.stderr


def test_it_requires_somewhere_to_write_the_record(tmp_path, shown):
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--root", str(tmp_path), "--gate", GATE,
         "--verdict", "verdict.json", "--run-id", "r1"],
        capture_output=True, text=True,
    )

    assert result.returncode == 2
    assert "--out is required" in result.stderr


# --------------------------------------------------------------------------
# The four shipped workflows call it, and cannot hide its failure
# --------------------------------------------------------------------------


def steps_of(document: dict) -> list[dict]:
    """Every step, including those nested in `then`, `else` and loops."""
    found: list[dict] = []

    def walk(steps) -> None:
        for step in steps or []:
            found.append(step)
            for key in ("then", "else", "steps"):
                walk(step.get(key))

    walk(document.get("steps"))
    return found


def flag(run: str, name: str) -> str:
    """The value after `--name`. A `{{ ... }}` expression counts as one word, spaces and all."""
    match = re.search(rf"--{name}\s+((?:\{{\{{[^}}]*\}}\}}|\S)+)", run)
    assert match, f"{name} is missing from: {run}"
    return match.group(1)


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda p: p.parent.name)
def test_every_workflow_records_an_override_from_the_verdict_it_wrote(path):
    steps = {step["id"]: step for step in steps_of(yaml.safe_load(path.read_text()))}
    evaluated = steps["evaluate-gate"]["run"]
    recording = steps["record-override"]["run"]

    assert "record_override.py" in recording, "the override step must call the command"
    assert flag(recording, "gate") == flag(evaluated, "gate")
    assert flag(recording, "verdict") == flag(evaluated, "out"), (
        "the record must be copied from the file the gate step wrote, not from another one"
    )
    assert flag(recording, "run-id") == "{{ context.run_id }}"
    assert flag(recording, "out") == ".specify/evidence/overrides/{{ context.run_id }}.json"


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda p: p.parent.name)
def test_no_workflow_hides_the_failure_to_record_an_override(path):
    """REQ-GATE-0004. A step that swallows its own failure lets the run go on without a record."""
    document = yaml.safe_load(path.read_text())
    steps = steps_of(document)
    ids = [step["id"] for step in steps]
    recording = next(step for step in steps if step["id"] == "record-override")

    assert not recording.get("continue_on_error"), "an override that cannot be recorded must stop"
    assert ids.index("record-override") == ids.index("gate-failed") + 1, (
        "the record is made at once, by the step that follows the person's answer"
    )
    # The earlier design re-ran the gate into the overrides directory.
    reevaluated = [step["id"] for step in steps
                   if "evaluate_gate.py" in step.get("run", "") and "overrides" in step["run"]]
    assert not reevaluated, f"{reevaluated} evaluates the gate again to make a record"
