"""An unknown configuration key must cause a failure (NON-FR-CORE-0010).

Measured in PR-08 of `.claude/plans/production-readiness.md`: with `high_exposure_threshold`
misspelt as `high_exposure_treshold: 0.99`, `validate_risk.py` exited 0 and reported the
threshold as 0.4. The key was ignored in silence.

`load_config` now refuses a key that `config.schema.json` does not name. The run ends at exit 2,
with the id CFG-001 and the keys that were allowed at that place. It is exit 2, and not a failed
check, because every command that reads the configuration loads it the same way, and none of
them can say what a misspelt setting was meant to be. The loader checks keys with the standard
library alone, so a machine that has only PyYAML still loads a configuration.

The schema names KEYS and constrains no value. A value of the wrong type is still found by the
code that reads it, and these tests say so, so that a reader does not take the schema for more.

Two readings of the same schema are compared throughout: the loader's, which is a few lines of
the standard library, and `jsonschema`'s, which is the reference. Where they differ, one is wrong.

They do NOT test the registry, which is ART-000 in `test_validate_trace.py`.
"""

from __future__ import annotations

import json
import pathlib
import subprocess
import sys

import pytest
import yaml
from jsonschema import Draft202012Validator
from openup_model import GraphError, load_config, unknown_keys

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS = REPO_ROOT / "extensions" / "openup" / "scripts" / "python"
SCHEMA = REPO_ROOT / "extensions" / "openup" / "schemas" / "config.schema.json"
CONFIG = ".specify/extensions/openup/openup-config.yml"
SHIPPED = [
    "extensions/openup/openup-config.yml",
    ".specify/extensions/openup/openup-config.yml",
    "tests/fixtures/good/.specify/extensions/openup/openup-config.yml",
    "examples/my-program/.specify/extensions/openup/openup-config.yml",
]

# The commands that load the configuration and print a verdict. `validate_workflows.py` reads
# workflow files and no configuration, so a misspelt key cannot reach it.
COMMANDS = [
    ("validate_wbs.py", ()), ("validate_risk.py", ()), ("validate_trace.py", ()),
    ("validate_done.py", ()), ("validate_context.py", ()), ("validate_approvals.py", ()),
    ("validate_docs.py", ()), ("validate_evidence.py", ()),
    ("select_work.py", ()), ("derive_edges.py", ()), ("render_views.py", ()), ("audit.py", ()),
    ("evaluate_gate.py", ("--gate", "GATE-LIFECYCLE_ARCHITECTURE")),
]

# One misspelt key for each depth the configuration has.
TYPOS = {
    "at the top": (lambda d: d.update(riks={"x": 1}), "riks"),
    "one level down": (lambda d: d["risk"].update(high_exposure_treshold=0.99),
                       "risk.high_exposure_treshold"),
    "two levels down": (lambda d: d["traceability"]["perimeter"].update(includes=["src/**"]),
                        "traceability.perimeter.includes"),
    "in the coverage thresholds": (
        lambda d: d["traceability"]["coverage_thresholds"].update(forwards=0.5),
        "traceability.coverage_thresholds.forwards"),
    "in a gate": (lambda d: d["gates"]["GATE-LIFECYCLE_ARCHITECTURE"].update(condition=["x"]),
                  "gates.GATE-LIFECYCLE_ARCHITECTURE.condition"),
    "in the contracts": (lambda d: d["contracts"]["microcks"].update(enable=True),
                         "contracts.microcks.enable"),
}


def schema() -> dict:
    return json.loads(SCHEMA.read_text())


def run_script(root: pathlib.Path, script: str, *argv: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(SCRIPTS / script), "--root", str(root), "--json", *argv],
        capture_output=True, text=True)


def reference_unknown(document: dict) -> list[str]:
    """What `jsonschema` says is unexpected, as dotted paths. The second reading."""
    found = []
    for error in Draft202012Validator(schema()).iter_errors(document):
        if error.validator == "additionalProperties":
            unexpected = [key for key in error.instance if key not in error.schema.get("properties", {})
                          and not isinstance(error.schema.get("additionalProperties"), dict)]
            found += [".".join([*map(str, error.absolute_path), key]) for key in unexpected]
    return sorted(found)


# --------------------------------------------------------------------------
# The configurations that ship hold no unknown key
# --------------------------------------------------------------------------


@pytest.mark.parametrize("path", SHIPPED)
def test_every_shipped_or_governing_configuration_loads(path):
    document = yaml.safe_load((REPO_ROOT / path).read_text())

    assert unknown_keys(document, schema()) == []
    assert reference_unknown(document) == []


@pytest.mark.parametrize("path", SHIPPED)
def test_no_shipped_configuration_is_refused_by_the_loader(path, tmp_path):
    destination = tmp_path / ".specify" / "extensions" / "openup"
    destination.mkdir(parents=True)
    (destination / "openup-config.yml").write_text((REPO_ROOT / path).read_text())

    assert load_config(tmp_path)["lifecycle"] is not None


def test_every_key_the_schema_names_is_read_by_something():
    """A schema that names a key nothing reads reads as a promise, as a config key does.

    `contracts` is declared in the shipped configuration and read by no code, under a header that
    says so. `schema_version` is a label. Everything else must appear in a script.
    """
    source = "\n".join(path.read_text() for path in (SCRIPTS).glob("*.py"))
    unread = []

    def walk(node: dict, prefix: str) -> None:
        for key, child in node.get("properties", {}).items():
            dotted = f"{prefix}.{key}" if prefix else key
            if dotted.split(".")[0] in {"contracts", "schema_version"}:
                continue
            if f'"{key}"' not in source and f"'{key}'" not in source:
                unread.append(dotted)
            walk(child, dotted)
        extra = node.get("additionalProperties")
        if isinstance(extra, dict):
            walk(extra, prefix)

    walk(schema(), "")

    assert unread == [], f"named by config.schema.json and read by no script: {unread}"


# --------------------------------------------------------------------------
# The plan's own example, and every depth
# --------------------------------------------------------------------------


def test_the_misspelt_threshold_in_the_plan_now_stops_the_command(project, tmp_path):
    """`high_exposure_treshold: 0.99` used to exit 0 and report the threshold as 0.4."""
    project.config(lambda document: document["risk"].update(high_exposure_treshold=0.99))
    out = tmp_path / "verdict.json"

    result = run_script(project.root, "validate_risk.py", "--out", str(out))

    assert result.returncode == 2, result.stdout + result.stderr
    payload = json.loads(result.stdout)
    assert payload["status"] == "ERROR" and "internal" not in payload
    assert "CFG-001" in payload["error"] and "risk.high_exposure_treshold" in payload["error"]
    assert json.loads(out.read_text()) == payload


@pytest.mark.parametrize("where", TYPOS)
def test_an_unknown_key_is_refused_at_every_depth_and_named(project, where):
    mutate, dotted = TYPOS[where]
    project.config(mutate)

    with pytest.raises(GraphError) as caught:
        project.run("validate_wbs")

    assert "CFG-001" in str(caught.value) and f"`{dotted}`" in str(caught.value)


@pytest.mark.parametrize("script, argv", COMMANDS, ids=[script for script, _ in COMMANDS])
def test_every_command_refuses_an_unknown_key(project, script, argv):
    project.config(lambda document: document["risk"].update(high_exposure_treshold=0.99))

    result = run_script(project.root, script, *argv)

    assert result.returncode == 2, result.stdout + result.stderr
    payload = json.loads(result.stdout)
    assert payload["status"] == "ERROR" and "CFG-001" in payload["error"]


def test_the_message_lists_the_keys_that_were_allowed_there(project):
    project.config(lambda document: document["risk"].update(high_exposure_treshold=0.99))

    with pytest.raises(GraphError) as caught:
        project.run("validate_risk")

    for allowed in ("high_exposure_threshold", "critical_exposure_threshold",
                    "require_residual_reduction"):
        assert allowed in str(caught.value)


def test_every_unknown_key_is_reported_in_one_run(project):
    def damage(document):
        document["risk"].update(high_exposure_treshold=0.99)
        document["wbs"].update(depth_polcy="strict")
        document.update(riks={})

    project.config(damage)

    with pytest.raises(GraphError) as caught:
        project.run("validate_risk")

    for dotted in ("risk.high_exposure_treshold", "wbs.depth_polcy", "riks"):
        assert f"`{dotted}`" in str(caught.value)


def test_the_product_copy_is_read_through_the_same_check(tmp_path):
    directory = tmp_path / "extensions" / "openup"
    directory.mkdir(parents=True)
    document = yaml.safe_load((REPO_ROOT / "extensions/openup/openup-config.yml").read_text())
    document["gherkin"]["require_ac_tags"] = True
    (directory / "openup-config.yml").write_text(yaml.safe_dump(document))

    with pytest.raises(GraphError, match="gherkin.require_ac_tags"):
        load_config(tmp_path)


# --------------------------------------------------------------------------
# What the check does not do
# --------------------------------------------------------------------------


def test_any_gate_id_is_accepted_and_its_two_keys_are_named(project):
    project.config(lambda document: document["gates"].update(
        {"GATE-MY_OWN": {"phase": "CONSTRUCTION", "conditions": ["vision_present"]}}))

    verdict = project.gate("GATE-MY_OWN")

    assert [item.id for item in verdict.checks] == ["vision_present"]


def test_a_value_of_the_wrong_type_is_not_refused_as_an_unknown_key(project):
    """The schema names keys. A wrong value is the reader's to find, and it does not say CFG-001."""
    project.config(lambda document: document["risk"].update(high_exposure_threshold="high"))

    result = run_script(project.root, "validate_risk.py")

    assert "CFG-001" not in result.stdout
    assert result.returncode == 2, "the code that reads the value still refuses it"


def test_a_configuration_with_no_key_at_all_loads(tmp_path):
    destination = tmp_path / ".specify" / "extensions" / "openup"
    destination.mkdir(parents=True)
    (destination / "openup-config.yml").write_text("")

    assert load_config(tmp_path)["lifecycle"]["phase"] == "INCEPTION"


def test_a_section_that_is_not_a_mapping_is_left_to_the_code_that_reads_it():
    assert unknown_keys({"risk": "a string"}, schema()) == []
    assert unknown_keys({"risk": ["a", "list"]}, schema()) == []


def test_an_unreadable_schema_ends_the_run_at_exit_2(project, tmp_path, monkeypatch):
    import openup_model

    monkeypatch.setattr(openup_model, "SCHEMA_DIR", tmp_path / "no-schemas-here")

    with pytest.raises(GraphError, match="cannot read config.schema.json"):
        load_config(project.root)


# --------------------------------------------------------------------------
# The loader and the reference agree
# --------------------------------------------------------------------------


@pytest.mark.parametrize("where", TYPOS)
def test_the_loader_and_jsonschema_find_the_same_key(project, where):
    mutate, dotted = TYPOS[where]
    document = yaml.safe_load((REPO_ROOT / ".specify/extensions/openup/openup-config.yml").read_text())
    mutate(document)

    mine = sorted(path for path, _ in unknown_keys(document, schema()))

    assert mine == reference_unknown(document) == [dotted]


def test_the_loader_and_jsonschema_agree_on_the_gate_id_rule():
    document = {"gates": {"anything-at-all": {"phase": "X", "conditions": []}}}

    assert unknown_keys(document, schema()) == [] and reference_unknown(document) == []
    document["gates"]["anything-at-all"]["extra"] = 1
    assert [path for path, _ in unknown_keys(document, schema())] == ["gates.anything-at-all.extra"]
    assert reference_unknown(document) == ["gates.anything-at-all.extra"]
