"""A run that could not be evaluated exits 2. It is never reported as a governance failure.

`NON-FR-CORE-0002` states the rule. Exit 0 is a pass, exit 1 is a governance failure, and
exit 2 means the run could not be evaluated. A workflow branches on the difference: exit 1 asks
a human to decide, and exit 2 stops the run on its setup-fault branch.

Before these tests existed the rule held only for a missing project root and for the cases
`GraphError` named. An invalid configuration, a store of the wrong shape and any other
unexpected exception all escaped as a Python traceback, and Python reports an uncaught
exception as exit 1. A setup fault then looked like a failed gate.

These tests use real processes where the exit code matters, because only the process boundary
shows whether a crash becomes exit 1 or exit 2. The property test in
`test_exit_contract_properties.py` covers the inputs nobody thought of.
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import re
import subprocess
import sys

import pytest
from openup_model import GraphError, guarded

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS = REPO_ROOT / "extensions" / "openup" / "scripts" / "python"

CONFIG = ".specify/extensions/openup/openup-config.yml"
GATE = ("--gate", "GATE-LIFECYCLE_OBJECTIVES")


def run(root: pathlib.Path, script: str, *argv: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(SCRIPTS / script), "--root", str(root), *argv],
        capture_output=True, text=True,
    )


def refused(result: subprocess.CompletedProcess) -> dict:
    """Assert the run ended as a deliberate refusal, and return its parsed verdict.

    A refusal is exit 2 with an ERROR verdict that is parseable on stdout, no traceback on
    stderr, and no `internal` key. The last one is what separates a message somebody wrote
    from a crash somebody has to fix.
    """
    assert result.returncode == 2, result.stdout + result.stderr
    assert "Traceback" not in result.stderr
    payload = json.loads(result.stdout)
    assert payload["status"] == "ERROR"
    assert "internal" not in payload, payload
    return payload


# --------------------------------------------------------------------------
# The configuration is parsed, not trusted
# --------------------------------------------------------------------------


def test_a_config_that_is_not_valid_yaml_exits_2_and_names_the_file(project):
    """The reproduction in the plan: PR-01. It exited 1 with a traceback and no verdict."""
    with (project.root / CONFIG).open("a") as handle:
        handle.write("traceability: [unclosed\n")

    payload = refused(run(project.root, "evaluate_gate.py", *GATE, "--json"))

    assert "openup-config.yml" in payload["error"]
    assert "invalid YAML" in payload["error"]


def test_a_config_that_is_not_a_mapping_exits_2(project):
    (project.root / CONFIG).write_text("- a\n- b\n")

    payload = refused(run(project.root, "evaluate_gate.py", *GATE, "--json"))

    assert "expected a mapping at the top level" in payload["error"]


def test_a_store_that_is_not_valid_utf8_exits_2_and_names_the_file(project):
    (project.root / ".specify/wbs/wbs.yaml").write_bytes(b"\xff\xfe\x00\x80")

    payload = refused(run(project.root, "validate_wbs.py", "--json"))

    assert ".specify/wbs/wbs.yaml" in payload["error"]
    assert "cannot read" in payload["error"]


# --------------------------------------------------------------------------
# Each store is checked for shape before anything indexes it
# --------------------------------------------------------------------------

WRONG_SHAPES = {
    "wbs-not-a-list": (".specify/wbs/wbs.yaml", "nodes: not a list\n",
                       ["`nodes` must be a list of WBS node mappings", "found str"]),
    "risks-not-a-list": (".specify/risks/risk-register.yaml", 'risks: "not a list"\n',
                         ["`risks` must be a list of risk mappings", "found str"]),
    "artifacts-a-number": (".specify/traceability/requirements.yaml", "artifacts: 7\n",
                           ["`artifacts` must be a list of artifact mappings", "found int"]),
    "edges-a-mapping": (".specify/traceability/traceability.yaml", "edges:\n  a: 1\n",
                        ["`edges` must be a list of edge mappings", "found dict"]),
    "edge-item-a-string": (".specify/traceability/traceability.yaml", 'edges:\n  - "oops"\n',
                           ["`edges[0]` must be a edge mapping", "found str"]),
    "risk-item-second-a-number": (".specify/risks/risk-register.yaml",
                                  "risks:\n  - id: RISK-0001\n  - 42\n",
                                  ["`risks[1]` must be a risk mapping", "found int"]),
}


@pytest.mark.parametrize("name", WRONG_SHAPES)
def test_a_store_of_the_wrong_shape_exits_2_naming_the_file_the_key_and_the_index(project, name):
    """It used to crash on `.get()` with `'str' object has no attribute 'get'`, exit 1."""
    relative, content, fragments = WRONG_SHAPES[name]
    (project.root / relative).write_text(content)

    payload = refused(run(project.root, "evaluate_gate.py", *GATE, "--json"))

    assert relative in payload["error"]
    for fragment in fragments:
        assert fragment in payload["error"], payload["error"]


def test_an_empty_store_is_an_empty_graph_and_not_a_crash(project):
    (project.root / ".specify/risks/risk-register.yaml").write_text("")

    result = run(project.root, "validate_risk.py", "--json")

    assert result.returncode in (0, 1), result.stdout + result.stderr
    assert "Traceback" not in result.stderr


# --------------------------------------------------------------------------
# Every command with its own main() is covered, not only the ones behind run()
# --------------------------------------------------------------------------


def broken_risks(project) -> None:
    (project.root / ".specify/risks/risk-register.yaml").write_text('risks: "not a list"\n')


@pytest.mark.parametrize("script, argv", [
    ("audit.py", ("--json",)),
    ("impact.py", ("--of", "REQ-AUTH-0014", "--json")),
    ("render_views.py", ("--write",)),
    ("derive_edges.py", ("--write",)),
    ("select_work.py", ("--json",)),
    ("approve_edge.py", ("--from", "REQ-AUTH-0014", "--relation", "refines",
                         "--to", "BUS-OBJ-0017", "--by", "product-owner")),
], ids=lambda value: value if isinstance(value, str) else "")
def test_every_command_exits_2_with_no_traceback_on_a_store_of_the_wrong_shape(
        project, script, argv):
    broken_risks(project)

    result = run(project.root, script, *argv)

    assert result.returncode == 2, result.stdout + result.stderr
    assert "Traceback" not in result.stderr
    assert "risk-register.yaml" in result.stdout + result.stderr


def test_the_ids_only_selector_still_prints_an_array_when_it_cannot_evaluate(project):
    """A fan-out passes stdout through `from_json`. An object there would be a second fault."""
    broken_risks(project)

    result = run(project.root, "select_work.py", "--ids-only")

    assert result.returncode == 2
    assert json.loads(result.stdout) == []
    assert "risk-register.yaml" in result.stderr


def test_init_exits_2_when_the_scaffold_itself_fails(tmp_path):
    """A crash that is not about the graph at all: a file stands where a directory belongs."""
    (tmp_path / ".specify").mkdir()
    (tmp_path / ".specify" / "lifecycle").write_text("not a directory\n")

    result = subprocess.run(
        [sys.executable, str(SCRIPTS / "init_openup.py"), "--root", str(tmp_path), "--json"],
        capture_output=True, text=True,
    )

    assert result.returncode == 2, result.stdout + result.stderr
    assert "Traceback" not in result.stderr
    payload = json.loads(result.stdout)
    assert payload["status"] == "ERROR"
    assert payload["internal"] is True
    assert payload["error"].startswith("FileExistsError")


# --------------------------------------------------------------------------
# The --out file never describes an earlier run (NON-FR-CORE-0003)
# --------------------------------------------------------------------------

# A verdict from an earlier run that passed. It is the worst thing a crashed gate can leave
# behind, because the prompt that follows points a person at the file.
STALE = {"validator": "gate:GATE-LIFECYCLE_OBJECTIVES", "status": "PASS", "checks": [],
         "metrics": {"planted": True}}


def plant_stale(path: pathlib.Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(STALE))


def error_record(path: pathlib.Path) -> dict:
    """Read the `--out` file and assert that it is an ERROR record and not the stale verdict."""
    record = json.loads(path.read_text())
    assert record != STALE, "the stale verdict survived a run that could not be evaluated"
    assert record["status"] == "ERROR", record
    assert isinstance(record["error"], str) and record["error"], record
    return record


def break_the_yaml(project) -> None:
    with (project.root / CONFIG).open("a") as handle:
        handle.write("traceability: [unclosed\n")


def empty_a_section(project) -> None:
    """The file parses and no message was written for it, so it ends as an internal failure."""
    import yaml

    path = project.root / CONFIG
    document = yaml.safe_load(path.read_text())
    document["artifacts"] = None
    path.write_text(yaml.safe_dump(document, sort_keys=False))


def wrong_shape(project) -> None:
    (project.root / ".specify/risks/risk-register.yaml").write_text('risks: "not a list"\n')


@pytest.mark.parametrize("damage", [break_the_yaml, empty_a_section, wrong_shape],
                         ids=["invalid-yaml", "internal-failure", "wrong-shape"])
@pytest.mark.parametrize("flags", [("--json",), ()], ids=["json", "text"])
def test_a_run_that_cannot_evaluate_replaces_the_stale_out_file(project, tmp_path, damage, flags):
    damage(project)
    out = tmp_path / "verdict.json"
    plant_stale(out)

    result = run(project.root, "evaluate_gate.py", *GATE, *flags, "--out", str(out))

    assert result.returncode == 2, result.stdout + result.stderr
    record = error_record(out)
    if "--json" in flags:
        assert json.loads(result.stdout) == record, "stdout and the file describe different runs"


def test_a_failing_gate_replaces_the_stale_out_file_too(project, tmp_path):
    """Exit 1 always did. It is here so the two exit codes that matter are held together."""
    wrong_a_risk = project.root / ".specify/risks/risk-register.yaml"
    import yaml

    document = yaml.safe_load(wrong_a_risk.read_text())
    for risk in document["risks"]:
        if risk["probability"] * risk["impact"] >= 0.40:
            risk["mitigation"] = []
    wrong_a_risk.write_text(yaml.safe_dump(document, sort_keys=False))
    out = tmp_path / "verdict.json"
    plant_stale(out)

    # The Elaboration gate is the one that checks that a high risk has a mitigation.
    result = run(project.root, "evaluate_gate.py", "--gate", "GATE-LIFECYCLE_ARCHITECTURE",
                 "--json", "--out", str(out))

    assert result.returncode == 1, result.stdout + result.stderr
    record = json.loads(out.read_text())
    assert record["status"] == "FAIL" and record != STALE


@pytest.mark.parametrize("argv", [
    ["--out", "{out}"],
    ["--out={out}"],
    ["--out", "{out}", "--gate", "GATE-LIFECYCLE_OBJECTIVES", "--no-such-flag"],
], ids=["missing-required", "equals-form", "unknown-flag"])
def test_an_argument_error_replaces_the_stale_out_file(project, tmp_path, argv):
    """argparse ends a run it cannot parse with exit 2, which is a run that could not evaluate."""
    out = tmp_path / "verdict.json"
    plant_stale(out)

    result = run(project.root, "evaluate_gate.py", *[item.format(out=out) for item in argv])

    assert result.returncode == 2, result.stdout + result.stderr
    assert "usage:" in result.stderr, "argparse's own message is still printed"
    record = error_record(out)
    assert record["validator"] == "evaluate_gate.py"


def test_a_missing_pyyaml_replaces_the_stale_out_file(project, tmp_path):
    """The commonest setup fault, and the one that ends the run at import time."""
    blocked = tmp_path / "blocked"
    blocked.mkdir()
    (blocked / "yaml.py").write_text('raise ImportError("blocked for test")\n')
    out = tmp_path / "verdict.json"
    plant_stale(out)

    result = subprocess.run(
        [sys.executable, str(SCRIPTS / "evaluate_gate.py"), "--root", str(project.root),
         *GATE, "--json", "--out", str(out)],
        capture_output=True, text=True, env={**os.environ, "PYTHONPATH": str(blocked)},
    )

    assert result.returncode == 2, result.stdout + result.stderr
    assert "PyYAML is required" in result.stderr
    assert "Traceback" not in result.stderr
    assert "PyYAML is required" in error_record(out)["error"]


def test_a_run_with_no_out_argument_writes_no_file(project, tmp_path):
    wrong_shape(project)

    result = run(project.root, "evaluate_gate.py", *GATE, "--json")

    assert result.returncode == 2
    assert not list(tmp_path.glob("*.json"))


# --------------------------------------------------------------------------
# The guard itself
# --------------------------------------------------------------------------


def arguments(**overrides) -> argparse.Namespace:
    return argparse.Namespace(**{"json": False, "out": None, **overrides})


def test_the_guard_returns_the_exit_code_of_the_work_unchanged():
    assert guarded(lambda: 0, arguments(), "demo") == 0
    assert guarded(lambda: 1, arguments(), "demo") == 1


def test_the_guard_keeps_a_deliberate_refusal_as_a_plain_exit_2(capsys):
    def refuse() -> int:
        raise GraphError("the store is wrong")

    assert guarded(refuse, arguments(json=True), "demo") == 2

    payload = json.loads(capsys.readouterr().out)
    assert payload == {"validator": "demo", "status": "ERROR", "error": "the store is wrong"}


def test_the_guard_reports_any_other_exception_as_internal_without_a_traceback(capsys):
    def explode() -> int:
        raise RuntimeError("boom")

    assert guarded(explode, arguments(json=True), "demo") == 2

    captured = capsys.readouterr()
    payload = json.loads(captured.out)
    assert payload["status"] == "ERROR"
    assert payload["internal"] is True
    assert payload["error"] == "RuntimeError: boom"
    assert re.fullmatch(r"test_exit_contract\.py:\d+", payload["where"]), payload["where"]
    assert "Traceback" not in captured.err


def test_the_guard_writes_a_message_to_stderr_when_json_is_not_requested(capsys):
    def explode() -> int:
        raise RuntimeError("boom")

    assert guarded(explode, arguments(), "demo") == 2

    captured = capsys.readouterr()
    assert captured.out == ""
    assert "ERROR: RuntimeError: boom" in captured.err


def test_the_guard_does_not_catch_an_argument_error_or_an_interrupt():
    """`SystemExit` carries argparse's exit 2 and `KeyboardInterrupt` carries Ctrl-C."""
    def stop() -> int:
        raise SystemExit(2)

    def interrupt() -> int:
        raise KeyboardInterrupt

    with pytest.raises(SystemExit):
        guarded(stop, arguments(), "demo")
    with pytest.raises(KeyboardInterrupt):
        guarded(interrupt, arguments(), "demo")


def test_the_guard_prints_the_replacement_stdout_when_the_caller_needs_one(capsys):
    def explode() -> int:
        raise RuntimeError("boom")

    assert guarded(explode, arguments(json=True), "demo", stdout_on_error="[]") == 2

    captured = capsys.readouterr()
    assert captured.out == "[]\n"
    assert "ERROR: RuntimeError: boom" in captured.err


def test_the_guard_still_exits_2_when_the_out_path_cannot_be_written(tmp_path, capsys):
    """A reporter that can crash would turn the one path that must exit 2 into exit 1."""
    blocker = tmp_path / "a-file"
    blocker.write_text("")

    def explode() -> int:
        raise RuntimeError("boom")

    assert guarded(explode, arguments(json=True, out=str(blocker / "verdict.json")), "demo") == 2

    captured = capsys.readouterr()
    assert json.loads(captured.out)["status"] == "ERROR"
    assert "could not write the verdict to --out" in captured.err
