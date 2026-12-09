"""A machine-local file must not change a threshold, a perimeter, or a gate condition (NON-FR-CORE-0004).

`load_config` used to merge a second file, `openup-config.local.yml`, over the first. Measured in
PR-17 of `.claude/plans/production-readiness.md`: a local file that set one gate's `conditions`
to an empty list made that gate pass. The file was not tracked in a project installed with Spec
Kit 1.0.6, so nobody reviewed it and a continuous-integration run never saw it. A local verdict
and a CI verdict could disagree, and nothing said why.

The maintainer chose to remove the layer, and not to list the keys it may not set. So the rule
holds by construction, and these tests check the construction: whatever a local file holds, in
either place it used to be read, the configuration and the verdict are the same as without it.

They do NOT test that a local file is reported. Nothing reads it, so it changes nothing, and it
is not a finding. They do NOT test the configuration schema, which is PR-08.
"""

from __future__ import annotations

import json
import pathlib
import shutil
import subprocess
import sys

import pytest
import yaml
from openup_model import DEFAULT_CONFIG, _deep_merge, load_config

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS = REPO_ROOT / "extensions" / "openup" / "scripts" / "python"
CONFIG = ".specify/extensions/openup/openup-config.yml"
LOCAL = ".specify/extensions/openup/openup-config.local.yml"
ARCHITECTURE = "GATE-LIFECYCLE_ARCHITECTURE"
CONSTRUCTION = "GATE-INITIAL_OPERATIONAL_CAPABILITY"

# One local document per class of governance key. The plan names them: the gates, the risk
# thresholds, the perimeter, the coverage thresholds, the provenance floor, the witness floor,
# the docstring ratchet, the Gherkin rules, and what the audit fails on.
LOCAL_DOCUMENTS = {
    "an empty gate": {"gates": {CONSTRUCTION: {"conditions": []}}},
    "a gate with one condition left": {"gates": {ARCHITECTURE: {"conditions": ["wbs_valid"]}}},
    "a looser risk threshold": {"risk": {"high_exposure_threshold": 0.99,
                                         "critical_exposure_threshold": 0.99}},
    "a narrower perimeter": {"traceability": {"perimeter": {"include": ["nowhere/**"]}}},
    "lower coverage thresholds": {"traceability": {"coverage_thresholds": {
        "forward": 0.0, "backward": 0.0}}},
    "a lower provenance floor": {"traceability": {"baseline_min_provenance": "asserted"}},
    "a witness floor": {"approvals": {"require_witness_at_or_above": "BASELINED"}},
    "a docstring ratchet": {"docs": {"enforce": ["DOC-001", "DOC-003"]}},
    "a scenario rule that is off": {"gherkin": {"require_scenario_per_ac": False}},
    "an audit that fails on nothing": {"audit": {"fail_on": []}},
}


def write_yaml(path: pathlib.Path, document: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(document))


def run_gate(root: pathlib.Path, gate: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(SCRIPTS / "evaluate_gate.py"), "--root", str(root), "--gate", gate,
         "--json"],
        capture_output=True, text=True,
    )


def checks_of(result: subprocess.CompletedProcess) -> list[dict]:
    return json.loads(result.stdout)["checks"]


# --------------------------------------------------------------------------
# The configuration is the same with a local file and without one
# --------------------------------------------------------------------------


@pytest.mark.parametrize("name", LOCAL_DOCUMENTS)
def test_a_local_file_does_not_change_the_configuration(project, name):
    baseline = load_config(project.root)
    document = LOCAL_DOCUMENTS[name]
    assert _deep_merge(baseline, document) != baseline, \
        "the control: this document would have changed something under the old merge"

    write_yaml(project.root / LOCAL, document)

    assert load_config(project.root) == baseline


@pytest.mark.parametrize("name", LOCAL_DOCUMENTS)
def test_a_local_file_beside_the_product_copy_is_not_read_either(tmp_path, name):
    """The old loader looked in two places. The second is the product copy under `extensions/`."""
    directory = tmp_path / "extensions" / "openup"
    directory.mkdir(parents=True)
    shutil.copyfile(REPO_ROOT / "extensions" / "openup" / "openup-config.yml",
                    directory / "openup-config.yml")
    baseline = load_config(tmp_path)

    write_yaml(directory / "openup-config.local.yml", LOCAL_DOCUMENTS[name])

    assert load_config(tmp_path) == baseline


def test_a_local_file_that_is_not_yaml_is_not_opened(project):
    """A refusal would be a read. Before this, such a file ended every command at exit 2."""
    (project.root / LOCAL).write_text("gates: [unclosed\n")

    config = load_config(project.root)

    assert config["gates"], "the project's own gates are still there"


# --------------------------------------------------------------------------
# What remains of the loader still works
# --------------------------------------------------------------------------


def test_the_project_copy_wins_over_the_product_copy(tmp_path):
    write_yaml(tmp_path / "extensions" / "openup" / "openup-config.yml",
               {"risk": {"high_exposure_threshold": 0.11}})
    assert load_config(tmp_path)["risk"]["high_exposure_threshold"] == 0.11

    write_yaml(tmp_path / CONFIG, {"risk": {"high_exposure_threshold": 0.22}})

    assert load_config(tmp_path)["risk"]["high_exposure_threshold"] == 0.22


def test_a_project_with_no_configuration_file_gets_the_defaults(tmp_path):
    assert load_config(tmp_path) == DEFAULT_CONFIG


def test_the_file_that_is_read_is_merged_over_the_defaults(tmp_path):
    write_yaml(tmp_path / CONFIG, {"risk": {"high_exposure_threshold": 0.33}})

    config = load_config(tmp_path)

    assert config["risk"]["high_exposure_threshold"] == 0.33
    assert config["risk"]["critical_exposure_threshold"] == \
        DEFAULT_CONFIG["risk"]["critical_exposure_threshold"]


# --------------------------------------------------------------------------
# The verdict is the same, and the reproduction in the plan now exits 1
# --------------------------------------------------------------------------


@pytest.mark.parametrize("name", ["an empty gate", "an audit that fails on nothing",
                                  "a lower provenance floor"])
def test_the_verdict_is_the_same_with_and_without_a_local_file(project, name):
    without = run_gate(project.root, ARCHITECTURE)
    write_yaml(project.root / LOCAL, LOCAL_DOCUMENTS[name])

    with_file = run_gate(project.root, ARCHITECTURE)

    assert with_file.returncode == without.returncode == 0, with_file.stdout + with_file.stderr
    assert checks_of(with_file) == checks_of(without)


def test_the_local_file_in_the_plan_no_longer_empties_the_gate(project):
    """The reproduction from PR-17: an empty gate, and the acceptance evidence deleted.

    Before this, the command printed `status: PASS` with no checks and exited 0. Now the file
    is not read, the real conditions run, and the missing evidence fails the gate.
    """
    (project.root / ".specify" / "evidence" / "acceptance-results.json").unlink()
    write_yaml(project.root / LOCAL, LOCAL_DOCUMENTS["an empty gate"])

    result = run_gate(project.root, CONSTRUCTION)

    assert result.returncode == 1, result.stdout + result.stderr
    checks = {check["id"]: check["status"] for check in checks_of(result)}
    assert "GATE-000" not in checks, "the gate was not empty, because the file was not read"
    assert len(checks) == 8
    assert checks["acceptance_scenarios_passing"] == "FAIL"
