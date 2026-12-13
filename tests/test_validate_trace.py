"""An artifact entry that does not conform to the artifact schema must cause a failure (REQ-TRACE-0004).

The artifact registry, `requirements.yaml`, was never checked against `artifact.schema.json`.
The traceability stores had `TRC-000`, the WBS had `WBS-000` and the risk register had
`RISK-000`, and the registry had nothing. An entry with no title, a type outside the closed set,
or a status that is not a governance state was loaded and used.

`ART-000` is a check of `validate_trace.py`, as the other three are checks of their own
validators. It fails with exit 1, and it reaches the gates and the audit through the verdict of
`validate_trace.py`: `traceability_final` reads that verdict, and so does the audit.

Running it over the registry of this repository found one entry in a test that was not valid: a
test artifact at `IMPLEMENTED` with no approval, which the schema forbids.

They do NOT test the other files of `validate_trace.py`. `test_validators.py` does.
"""

from __future__ import annotations

import json
import pathlib
import subprocess
import sys

import pytest
from conftest import failing
from openup_model import load_graph, schema_errors

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS = REPO_ROOT / "extensions" / "openup" / "scripts" / "python"
RELEASE_GATE = "GATE-PRODUCT_RELEASE"


def check(verdict, check_id: str):
    return next(item for item in verdict.checks if item.id == check_id)


def add(project, **entry) -> None:
    """Register one more artifact, with sensible defaults a test then breaks on purpose."""
    base = {"id": "REQ-AUTH-0099", "type": "requirement", "title": "A requirement under test",
            "status": "DRAFT", "owner": "product-owner"}
    project.artifacts(lambda document: document["artifacts"].append({**base, **entry}))


# --------------------------------------------------------------------------
# The registry as it stands
# --------------------------------------------------------------------------


def test_the_good_fixture_passes_art_000(project):
    verdict = project.run("validate_trace")

    result = check(verdict, "ART-000")
    assert result.status == "PASS"
    assert "all 14 artifact entries conform" in result.message


@pytest.mark.parametrize("root", [".", "tests/fixtures/good", "examples/my-program"])
def test_the_three_registries_in_this_repository_conform(root):
    """A second reading of the same schema, over the registries that ship with the repository."""
    graph, _ = load_graph(str(REPO_ROOT / root))

    problems = [f"{artifact_id}: {error}" for artifact_id, artifact in graph.artifacts.items()
                for error in schema_errors(artifact, "artifact.schema.json")]

    assert problems == []


# --------------------------------------------------------------------------
# What an entry may not be
# --------------------------------------------------------------------------


@pytest.mark.parametrize("name, entry, fragment", [
    ("no title", {"title": ""}, ": title:"),
    ("a title over 200 characters", {"title": "x" * 201}, ": title:"),
    ("a type outside the closed set", {"type": "idea"}, ": type:"),
    ("a status that is not a governance state", {"status": "FINISHED"}, ": status:"),
    ("an id that is an absolute path", {"id": "/etc/passwd"}, ": id:"),
    ("a priority outside the set", {"priority": "urgent"}, ": priority:"),
    ("a baseline with no version", {"baseline": {}}, "'version'"),
    ("an approval with no name", {"approvals": [{"at": "2026-09-10T09:00:00Z"}]}, "'by'"),
    ("duplicate tags", {"tags": ["a", "a"]}, ": tags:"),
    ("a source path that is absolute", {"source": "/etc/passwd"}, ": source:"),
])
def test_an_entry_that_does_not_conform_fails_art_000_and_is_named(project, name, entry, fragment):
    add(project, **entry)

    verdict = project.run("validate_trace")

    result = check(verdict, "ART-000")
    assert result.status == "FAIL", name
    assert any(fragment in item for item in result.evidence), result.evidence
    assert "ART-000" in failing(verdict)


def test_a_status_that_needs_an_approval_fails_without_one(project):
    """The defect ART-000 found in this repository's own tests: IMPLEMENTED with no approval."""
    add(project, id="UNIT-AUTH-0098", type="unit-test", status="IMPLEMENTED", owner="qa-team")

    result = check(project.run("validate_trace"), "ART-000")

    assert result.status == "FAIL"
    assert any("UNIT-AUTH-0098" in item and "approvals" in item for item in result.evidence)


def test_the_same_status_passes_with_an_approval(project):
    add(project, id="UNIT-AUTH-0098", type="unit-test", status="IMPLEMENTED", owner="qa-team",
        approvals=[{"by": "qa-lead", "at": "2026-09-10T09:00:00Z"}])

    assert check(project.run("validate_trace"), "ART-000").status == "PASS"


def test_a_baselined_entry_needs_an_owner(project):
    add(project, status="BASELINED", approvals=[{"by": "qa-lead", "at": "2026-09-10T09:00:00Z"}])
    project.artifact("REQ-AUTH-0099")(lambda artifact: artifact.pop("owner"))

    assert check(project.run("validate_trace"), "ART-000").status == "FAIL"


def test_an_entry_may_carry_fields_the_schema_does_not_name(project):
    """`additionalProperties` is true on an artifact, so a note, a `cites` list or a priority is fine."""
    add(project, cites=[{"document": "specup.md", "clause": "§1", "value": "x"}], note="free text",
        priority="high")

    assert check(project.run("validate_trace"), "ART-000").status == "PASS"


def test_every_defective_entry_is_reported_at_once(project):
    add(project, id="REQ-AUTH-0097", title="")
    add(project, id="REQ-AUTH-0098", status="FINISHED")
    add(project, id="REQ-AUTH-0099", type="idea")

    evidence = check(project.run("validate_trace"), "ART-000").evidence

    for artifact_id in ("REQ-AUTH-0097", "REQ-AUTH-0098", "REQ-AUTH-0099"):
        assert any(item.startswith(artifact_id) for item in evidence), (artifact_id, evidence)


def test_an_entry_in_a_feature_store_is_checked_too(project):
    project.config(lambda c: c["artifacts"].update(
        stores=[".specify/traceability/requirements.yaml", "specs/*/artifacts.yaml"]))
    (project.root / "specs/001-auth/artifacts.yaml").write_text(
        'schema_version: "1.0"\n'
        "artifacts:\n"
        "  - id: REQ-AUTH-0090\n"
        "    type: requirement\n"
        '    title: "A feature requirement with a status that does not exist"\n'
        "    status: FINISHED\n"
    )

    result = check(project.run("validate_trace"), "ART-000")

    assert result.status == "FAIL" and any("REQ-AUTH-0090" in item for item in result.evidence)


# --------------------------------------------------------------------------
# Where the failure goes
# --------------------------------------------------------------------------


def test_the_command_exits_1_for_a_non_conforming_entry(project):
    add(project, type="idea")

    result = subprocess.run(
        [sys.executable, str(SCRIPTS / "validate_trace.py"), "--root", str(project.root), "--json"],
        capture_output=True, text=True)

    assert result.returncode == 1, result.stdout + result.stderr
    checks = {item["id"]: item["status"] for item in json.loads(result.stdout)["checks"]}
    assert checks["ART-000"] == "FAIL"


def test_the_release_gate_fails_on_it_through_the_traceability_condition(project):
    """`traceability_final` reads the whole verdict of `validate_trace.py`, so ART-000 reaches it."""
    add(project, type="idea")

    verdict = project.gate(RELEASE_GATE)

    condition = next(item for item in verdict.checks if item.id == "traceability_final")
    assert condition.status == "FAIL"
    assert any(item.startswith("ART-000") for item in condition.evidence)


def test_the_audit_fails_on_it(project):
    import audit

    class Args:
        root = str(project.root)
        json = False

    clean, _ = audit.audit(Args())
    assert clean["sections"]["traceability"]["status"] == "PASS", "the control"

    add(project, type="idea")
    report, code = audit.audit(Args())

    section = report["sections"]["traceability"]
    assert section["status"] == "FAIL" and code == 1
    assert any(item["id"] == "ART-000" and item["status"] == "FAIL" for item in section["checks"])
