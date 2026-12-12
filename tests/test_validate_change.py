"""What a change does to the governance state is reported, and no approval approves its own change.

Implements the tests of REQ-GATE-0012 and REQ-APV-0002. Each test starts from the good fixture as
the target, commits one change on top of it, and reads what the checks say about that change.

They do NOT test the workflow that calls the command, which `test_ci_workflows.py` does.
"""

from __future__ import annotations

import datetime
import json
import subprocess
import sys

import pytest

import validate_change
from conftest import GOOD_FIXTURE, SCRIPTS
from openup_model import FAIL, PASS, WARN, endpoint_fingerprint, load_graph
from validate_change import WEAKER, config_findings

APPROVAL = {"by": "product-owner", "at": "2026-12-12T09:00:00Z"}
NEW_RISK = {"id": "RISK-0099", "title": "Passwords are stored in clear text", "category": "security",
            "probability": 0.9, "impact": 0.9, "exposure": 0.81, "phase_identified": "ELABORATION",
            "status": "open", "owner": "security-team"}
NEW_REQUIREMENT = {"id": "REQ-AUTH-0015", "type": "requirement", "title": "A vehicle must log out",
                   "status": "REVIEW", "owner": "product-owner"}
EDGE = ("USR-STR-0014", "refines", "REQ-AUTH-0014")


def judged(project, base, head="HEAD"):
    return validate_change.evaluate(project.root, base, head)


def checks(verdict, check_id):
    return {check.status: check.evidence for check in verdict.checks if check.id == check_id}


def evidence(verdict, check_id):
    """The one line of a check that has one line."""
    [(_status, lines)] = checks(verdict, check_id).items()
    [line] = lines
    return line


def add_risk(project, **fields):
    project.risks(lambda d: d["risks"].append({**NEW_RISK, **fields}))


def add_requirement(project, **fields):
    project.artifacts(lambda d: d["artifacts"].append({**NEW_REQUIREMENT, **fields}))


def edge(project, triple=EDGE, **fields):
    def mutate(document):
        [found] = [e for e in document["edges"] if (e["from"], e["relation"], e["to"]) == triple]
        found.update(fields)
        for key in [key for key, value in found.items() if value is None]:
            del found[key]
    project.edges(mutate)


def approve_edge(project, triple=EDGE):
    subprocess.run([sys.executable, str(SCRIPTS / "approve_edge.py"), "--root", str(project.root),
                    "--from", triple[0], "--relation", triple[1], "--to", triple[2],
                    "--by", "product-owner", "--at", APPROVAL["at"]], check=True, capture_output=True)


def approve(project, shape):
    """Approve content that is already there, in one of the three shapes."""
    if shape == "artifact":
        project.artifact("REQ-AUTH-0014")(lambda a: a.update(approvals=[APPROVAL]))
    elif shape == "risk":
        project.risk("RISK-0012")(lambda r: r.update(status="accepted", acceptance_approval=APPROVAL))
    else:
        approve_edge(project)


def edit(project, shape):
    """Edit what an approval of that shape is about."""
    if shape == "risk":
        project.risk("RISK-0012")(lambda r: r.update(title="Something else entirely"))
    else:
        project.artifact("REQ-AUTH-0014")(lambda a: a.update(title="Something else entirely"))


SHAPES = ["artifact", "risk", "edge"]


# --------------------------------------------------------------------------
# CHG-003: an approval must not approve the change that adds it
# --------------------------------------------------------------------------


def test_a_change_that_edits_no_governance_state_has_nothing_to_report(project):
    base = project.head()
    (project.root / "specs" / "001-auth" / "notes.md").write_text("A note.\n")
    project.commit()

    verdict = judged(project, base)

    assert {check.status for check in verdict.checks} == {PASS}
    assert len(verdict.checks) == 7 and verdict.exit_code == 0


@pytest.mark.parametrize("shape", SHAPES)
def test_an_approval_of_content_that_the_target_has_is_reported_and_passes(project, shape):
    base = project.head()
    approve(project, shape)
    project.commit()

    verdict = judged(project, base)

    assert verdict.status == PASS
    assert "approval none -> " in evidence(verdict, "CHG-003")
    assert list(checks(verdict, "CHG-003")) == [WARN]


@pytest.mark.parametrize("shape", SHAPES)
def test_an_approval_in_the_change_that_edits_the_content_fails(project, shape):
    base = project.head()
    edit(project, shape)
    approve(project, shape)
    project.commit()

    verdict = judged(project, base)

    assert verdict.status == FAIL and verdict.exit_code == 1
    assert "it also writes the content" in evidence(verdict, "CHG-003")


def test_a_risk_that_is_registered_and_accepted_in_one_change_fails(project):
    base = project.head()
    add_risk(project, status="accepted", acceptance_approval=APPROVAL)
    project.commit()

    line = evidence(judged(project, base), "CHG-003")

    assert line.startswith("RISK-0099 [absent -> accepted]: ")


def test_a_requirement_that_is_registered_and_approved_in_one_change_fails(project):
    base = project.head()
    add_requirement(project, status="APPROVED", approvals=[APPROVAL])
    project.commit()

    assert list(checks(judged(project, base), "CHG-003")) == [FAIL]


def test_an_edge_that_is_added_and_approved_in_one_change_fails(project):
    triple = ("AC-AUTH-0014-0004", "verifies", "REQ-AUTH-0014")
    base = project.head()
    project.edges(lambda d: d["edges"].append(
        {"from": triple[0], "relation": triple[1], "to": triple[2], "provenance": "asserted"}))
    approve_edge(project, triple)
    project.commit()

    assert evidence(judged(project, base), "CHG-003").startswith(" --".join(triple[:2]))


def test_an_approval_parked_on_an_open_risk_fails_as_one_on_an_accepted_risk_does(project):
    """The approval counts from the day the status moves, so it is judged on the day it is written."""
    base = project.head()
    add_risk(project, acceptance_approval=APPROVAL)
    project.commit()

    assert list(checks(judged(project, base), "CHG-003")) == [FAIL]


@pytest.mark.parametrize("shape", ["artifact", "risk"])
def test_content_that_changes_under_an_approval_that_stays_fails(project, shape):
    approve(project, shape)
    base = project.commit("a person approves")
    edit(project, shape)
    project.commit("and the content becomes something else")

    verdict = judged(project, base)

    assert verdict.status == FAIL
    assert "keeps the approval it had" in evidence(verdict, "CHG-003")


def test_content_that_changes_under_an_approved_edge_is_reported(project):
    """TRC-013 already stops counting the approval, so a second failure would say nothing new."""
    approve(project, "edge")
    base = project.commit("a person approves")
    edit(project, "edge")
    project.commit()

    verdict = judged(project, base)

    assert verdict.status == PASS
    assert "TRC-009 and TRC-013 do not count it" in evidence(verdict, "CHG-003")


@pytest.mark.parametrize("fields", [
    {"note": "and another meaning"}, {"evidence": ["EVID-AUTH-0001"]}, {"id": "EDGE-1"}])
def test_an_edit_to_the_edge_itself_under_its_approval_fails(project, fields):
    """The stored hash covers the endpoints only, so TRC-013 still counts the approval."""
    approve(project, "edge")
    base = project.commit("a person approves")
    edge(project, **fields)
    project.commit()

    assert "keeps the approval it had" in evidence(judged(project, base), "CHG-003")


def stored_hash(project):
    [found] = [e for e in load_graph(str(project.root))[0].edges if e.triple == EDGE]
    return found.approved_endpoints_hash


def test_a_hash_that_is_refreshed_is_an_approval(project):
    """The names stay the same, and TRC-013 would count the approval for the new text."""
    approve(project, "edge")
    base = project.commit("a person approves")
    edit(project, "edge")
    reworded = project.commit("the content becomes something else")
    approve(project, "edge")
    refreshed = project.commit("and the hash follows it")

    assert list(checks(judged(project, base, refreshed), "CHG-003")) == [FAIL]
    assert "approval " in evidence(judged(project, reworded, refreshed), "CHG-003")


def test_an_approval_of_a_text_that_comes_later_fails_when_the_text_comes(project):
    base = project.head()
    edit(project, "edge")
    approve(project, "edge")
    later = stored_hash(project)
    project.git("checkout", "-q", "--", ".")
    approve(project, "edge")
    edge(project, approved_endpoints_hash=later)
    parked = project.commit("store the hash of a text that nobody has seen")
    edit(project, "edge")
    project.commit("write that text")

    assert list(checks(judged(project, base, parked), "CHG-003")) == [WARN]
    assert list(checks(judged(project, parked), "CHG-003")) == [FAIL]


@pytest.mark.parametrize("identifier", ["RISK-0012", " --".join(EDGE[:2]) + f"--> {EDGE[2]}"])
def test_a_record_with_the_name_of_another_shape_is_judged_by_itself(project, identifier):
    base = project.head()
    add_requirement(project, id=identifier, approvals=[APPROVAL], status="APPROVED")
    project.commit()

    assert FAIL in checks(judged(project, base), "CHG-003")


@pytest.mark.parametrize("hide", [
    lambda c: c["artifacts"].update(stores=[]),
    lambda c: c["artifacts"].update(stores=["specs/**/artifacts.yaml"]),
])
def test_a_configuration_edit_cannot_hide_an_approval(project, hide):
    """The change is read with the target's configuration too."""
    base = project.head()
    edit(project, "artifact")
    approve(project, "artifact")
    project.config(hide)
    project.commit()

    [line] = checks(judged(project, base), "CHG-003")[FAIL]
    assert line.startswith("REQ-AUTH-0014 [") and "it also writes the content" in line


def test_a_risk_store_that_the_change_moves_hides_no_acceptance(project):
    base = project.head()
    add_risk(project, status="accepted", acceptance_approval=APPROVAL)
    project.config(lambda c: c["risk"].update(store="no/such/file.yaml"))
    project.commit()

    assert list(checks(judged(project, base), "CHG-003")) == [FAIL]


def test_a_store_that_moves_with_its_configuration_is_not_new_content(project):
    approve(project, "artifact")
    base = project.commit("a person approves")
    old, new = ".specify/traceability/requirements.yaml", ".specify/traceability/records.yaml"
    project.git("mv", old, new)
    project.config(lambda c: c["artifacts"].update(
        stores=[new if one == old else one for one in c["artifacts"]["stores"]]))
    project.commit()

    assert FAIL not in checks(judged(project, base), "CHG-003")


def test_the_way_to_green_is_green(project):
    """Edit and withdraw in one change, approve in the next."""
    project.artifact("REQ-AUTH-0014")(lambda a: a.update(approvals=[APPROVAL]))
    approved = project.commit("a person approves")
    project.artifact("REQ-AUTH-0014")(lambda a: (a.pop("approvals"), a.update(
        title="A new wording", status="REVIEW")))
    reworded = project.commit("reword it, and withdraw the approval")
    project.artifact("REQ-AUTH-0014")(lambda a: a.update(status="APPROVED", approvals=[APPROVAL]))
    again = project.commit("approve the new wording")

    first, second = judged(project, approved, reworded), judged(project, reworded, again)

    assert first.status == second.status == PASS
    assert evidence(first, "CHG-003").endswith("-> none")
    assert "approval none -> " in evidence(second, "CHG-003")


@pytest.mark.parametrize("shape", SHAPES)
def test_an_approval_of_a_text_that_the_target_no_longer_has_fails(project, shape):
    """Git merges the two edits with no conflict, and the approval would stand on the new text."""
    project.artifacts(lambda d: None)
    project.risks(lambda d: None)
    start = project.commit("write the files as the edits below write them, so that git can merge")
    edit(project, shape)
    target = project.commit("the target edits the content")
    project.git("checkout", "-q", "-b", "behind", start)
    approve(project, shape)
    project.commit("a change approves the content it started from")

    verdict = judged(project, target)

    assert verdict.status == FAIL
    assert "written on content that is not the target's" in evidence(verdict, "CHG-003")


def test_a_change_is_not_blamed_for_what_the_target_approved(project):
    start = project.head()
    approve(project, "artifact")
    target = project.commit("the target approves")
    project.git("checkout", "-q", "-b", "behind", start)
    (project.root / "specs" / "001-auth" / "notes.md").write_text("A note.\n")
    project.commit()

    assert {check.status for check in judged(project, target).checks} == {PASS}


def test_an_edited_approval_shows_the_old_text_and_the_new_text(project):
    base = project.head()
    project.artifact("TC-AUTH-0031")(lambda a: a["approvals"][0].update(by="somebody-else"))
    project.commit()

    line = evidence(judged(project, base), "CHG-003")

    assert '"by":"qa-lead"' in line.split(" -> ")[0] and '"by":"somebody-else"' in line.split(" -> ")[1]


def test_the_report_names_a_source_file_that_the_same_change_edits(project):
    """The content of the record is the same, and the file it stands for is not."""
    base = project.head()
    project.artifact("UNIT-AUTH-0031")(lambda a: a["approvals"].append(APPROVAL))
    path = project.root / "src" / "security" / "certificate_validator.test.ts"
    path.write_text(path.read_text() + "// nothing is tested\n")
    project.commit()

    line = evidence(judged(project, base), "CHG-003")

    assert line.endswith("this change also edits src/security/certificate_validator.test.ts")


def test_a_source_file_that_changes_under_an_approval_is_reported(project):
    """The record names the file, so its approval reads as one of the new text. `./` is the same file."""
    source = "src/security/certificate_validator.test.ts"
    for identifier in ("UNIT-AUTH-0031", "TC-AUTH-0031"):
        project.artifact(identifier)(lambda a: a.update(source=f"./{source}", approvals=[APPROVAL]))
    base = project.commit("a person approves two records with one source")
    path = project.root / source
    path.write_text(path.read_text() + "// nothing is tested\n")
    project.commit()

    verdict = judged(project, base)

    assert verdict.status == PASS
    line = evidence(verdict, "CHG-003")
    assert line.startswith(f"{source}: edited") and line.endswith(": TC-AUTH-0031, UNIT-AUTH-0031")


@pytest.mark.parametrize("change", [
    lambda p: p.artifact("TC-AUTH-0031")(lambda a: a.update(status="ACCEPTED")),
    lambda p: p.artifact("TC-AUTH-0031")(lambda a: a.update(owner=a.pop("owner"))),
    lambda p: p.artifact("TC-AUTH-0031")(lambda a: a.update(source=".specify/traceability/requirements.yaml")),
])
def test_what_an_approval_is_not_about_is_not_content(project, change):
    """The status, the order of the keys, and the store that the loader writes as the source."""
    base = project.head()
    change(project)
    project.commit()

    assert list(checks(judged(project, base), "CHG-003")) == [PASS]


def test_an_approval_on_the_second_copy_of_an_edge_is_seen(project):
    """The loader sets the second copy aside, and the approval must not go with it."""
    base = project.head()
    project.edges(lambda d: d["edges"].append(
        {"from": EDGE[0], "relation": EDGE[1], "to": EDGE[2], "provenance": "approved",
         "approval": APPROVAL}))
    project.commit()

    assert list(checks(judged(project, base), "CHG-003")) == [FAIL]


def test_a_date_with_no_quotes_is_read(project):
    path = project.root / ".specify" / "traceability" / "requirements.yaml"
    path.write_text(path.read_text().replace('"2026-09-10T09:00:00Z"', "2026-09-10"))
    project.artifact("REQ-AUTH-0014")(lambda a: a.update(due=datetime.date(2026, 9, 10)))
    base = project.commit()
    approve(project, "edge")
    project.commit()

    assert judged(project, base).status == PASS


def test_an_edge_with_the_same_text_as_another_does_not_hide_its_approval(project):
    """A file name can hold an arrow, so the text of an edge does not say where an endpoint ends."""
    start, middle, end = "specs/q", "specs/r", "REQ-AUTH-0014"
    approved = (f"{start} --supersedes--> {middle}", "implements", end)
    hiding = (start, "supersedes", f"{middle} --implements--> {end}")
    base = project.head()
    for name in (start, approved[0], hiding[2]):
        path = project.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("A file.\n")
    for triple in (approved, hiding):
        project.add_edge(**dict(zip(("from", "relation", "to"), triple)), provenance="asserted")
    approve_edge(project, approved)
    project.commit()

    assert FAIL in checks(judged(project, base), "CHG-003")


def test_a_registry_entry_with_the_id_of_a_risk_does_not_hide_an_edit_of_the_risk(project):
    """The hash of an edge covers the risk, and not an entry that only has its name."""
    def digest():
        return endpoint_fingerprint(load_graph(str(project.root))[0], "RISK-0007")
    project.artifacts(lambda d: d["artifacts"].append(
        {"id": "RISK-0007", "type": "risk", "title": "A stand-in", "status": "DRAFT",
         "owner": "security-team"}))
    before = digest()

    project.risk("RISK-0007")(lambda r: r.update(title="Private keys leak in the logs"))

    assert digest() != before


# --------------------------------------------------------------------------
# CHG-002: a weaker configuration
# --------------------------------------------------------------------------

DIRECTIONS = [  # key, the target's value, a weaker one, a stricter one
    ("wbs.depth_policy", "semantic", None, "strict"),
    ("wbs.depth_policy", "strict", "semantic", None),
    ("wbs.never_terminal_above", 3, 2, 4),
    ("wbs.max_children_warn", 25, 26, 24),
    ("risk.high_exposure_threshold", 0.4, 0.99, 0.3),
    ("risk.high_exposure_threshold", 0.4, float("nan"), 0.3),
    ("risk.critical_exposure_threshold", 0.65, 1, 0.5),
    ("risk.require_mitigation_at_or_above", "high", "critical", None),
    ("risk.require_verification_at_or_above", "critical", None, "high"),
    ("risk.require_residual_reduction", True, False, None),
    ("approvals.require_witness_at_or_above", "BASELINED", "ACCEPTED", "APPROVED"),
    ("approvals.require_witness_at_or_above", "BASELINED", None, "DRAFT"),
    ("docs.enforce", ["DOC-001", "DOC-003"], ["DOC-001"], ["DOC-001", "DOC-003", "DOC-004"]),
    ("docs.max_docstring_lines", 40, 400, 20),
    ("traceability.perimeter.include", ["src/**", "lib/**"], ["src/**"], ["src/**", "lib/**", "x/**"]),
    ("traceability.perimeter.include", ["src/**"], ["src/auth/**"], ["src/**", "x/**"]),
    ("traceability.perimeter.exclude", ["a"], ["a", "src/**"], []),
    ("traceability.coverage_thresholds.forward", 1.0, 0.5, None),
    ("traceability.coverage_thresholds.backward", 0.95, float("nan"), 1.0),
    ("traceability.baseline_min_provenance", "asserted", "derived", "approved"),
    ("gherkin.require_ac_tag", True, False, None),
    ("gherkin.require_requirement_tag", False, None, True),
    ("gherkin.require_scenario_per_ac", True, False, None),
    ("gates.GATE-X.conditions", ["wbs_valid", "no_orphans"], ["wbs_valid"],
     ["wbs_valid", "no_orphans", "enforcement_intact"]),
    ("audit.fail_on", ["broken_references"], [], ["broken_references", "orphan_requirements"]),
]


def nested(key, value):
    for part in reversed(key.split(".")):
        value = {part: value}
    return value


@pytest.mark.parametrize("key, old, weaker, stricter", DIRECTIONS)
def test_each_edit_is_reported_with_its_direction(key, old, weaker, stricter):
    """A stricter value is not a loss, and it makes the next change red when the target fails it."""
    if weaker is not None or key.startswith("approvals"):
        [line] = config_findings(nested(key, old), nested(key, weaker))
        assert line.startswith(f"{key}: weaker: ")
    if stricter is not None:
        [line] = config_findings(nested(key, old), nested(key, stricter))
        assert line.startswith(f"{key}: stricter: ")


@pytest.mark.parametrize("old, new", [
    (["wbs_valid", "no_orphans"], ["no_orphans", "wbs_valid"]), (None, ["vision_present"])],
    ids=["a-new-order", "a-new-gate"])
def test_an_edit_with_no_known_direction_is_not_called_stricter(old, new):
    """The audit can take a new gate in place of the one it had, so `stricter` would mislead."""
    lines = config_findings(nested("gates.GATE-X.conditions", old) if old else {},
                            nested("gates.GATE-X.conditions", new))
    [line] = [line for line in lines if line.startswith("gates.GATE-X.conditions: ")]
    assert ": changed, and no direction is known: " in line


def test_each_direction_has_a_test():
    tested = {"gates.*.conditions" if key.startswith("gates.") else key for key, *_ in DIRECTIONS}
    assert tested == set(WEAKER)


def test_each_direction_is_for_a_key_that_the_configuration_can_hold():
    """A misspelt key here would turn a known direction into an unknown one."""
    schema = json.loads((SCRIPTS.parent.parent / "schemas" / "config.schema.json").read_text())
    for key in WEAKER:
        at = schema
        for part in key.split("."):
            at = at["additionalProperties"] if part == "*" else at["properties"][part]


@pytest.mark.parametrize("key, old, new", [
    ("gherkin.features_glob", "specs/**", "none/**"),
    ("risk.store", "a.yaml", "b.yaml"),
    ("risk.high_exposure_threshold", 0.4, "0.4"),
    ("risk.require_mitigation_at_or_above", "high", "hihg"),
    ("lifecycle.phase", "ELABORATION", "TRANSITION"),
    ("a.key.nobody.knows", None, True),
])
def test_an_edit_with_no_known_direction_is_reported(key, old, new):
    [line] = config_findings(nested(key, old), nested(key, new))
    assert "no direction is known" in line


def test_a_removed_gate_is_weaker_and_a_gate_put_in_front_is_reported():
    gate = {"phase": "CONSTRUCTION", "conditions": ["wbs_valid"]}
    removed = config_findings({"gates": {"A": gate}}, {"gates": {}})
    assert 'gates.A.conditions: weaker: ["wbs_valid"] -> null' in removed
    # The audit evaluates the first gate of the current phase.
    assert len(config_findings({"gates": {"A": gate, "B": gate}}, {"gates": {"B": gate, "A": gate}})) == 1


def test_a_threshold_that_the_change_raises_is_reported_before_it_merges(project):
    base = project.head()
    project.config(lambda c: c["risk"].update(high_exposure_threshold=0.99))
    project.commit()

    verdict = judged(project, base)

    assert evidence(verdict, "CHG-002") == "risk.high_exposure_threshold: weaker: 0.4 -> 0.99"
    assert verdict.status == PASS, "a person reads the line, and nothing here can approve it"


def test_a_project_configuration_that_is_removed_is_compared_with_what_then_decides(project):
    """The defaults of the engine take over, and they have no gates."""
    base = project.head()
    (project.root / ".specify/extensions/openup/openup-config.yml").unlink()
    project.commit()

    lines = checks(judged(project, base), "CHG-002")[WARN]

    assert any(line.startswith("gates.GATE-LIFECYCLE_ARCHITECTURE.conditions: weaker") for line in lines)


# --------------------------------------------------------------------------
# CHG-001, CHG-004 to CHG-007
# --------------------------------------------------------------------------


def test_each_protected_path_is_reported_with_its_class(project):
    base = project.head()
    (project.root / ".specify/governance/approval-matrix.md").unlink()
    (project.root / ".specify/governance/allowed-signers").write_text("x\n")
    (project.root / "README.md").write_text("x\n")
    (project.root / "src/auth/new.ts").write_text("x\n")
    project.commit()

    assert checks(judged(project, base), "CHG-001")[WARN] == [
        "trust-root: .specify/governance/allowed-signers added",
        "trust-root: .specify/governance/approval-matrix.md removed",
        "unmatched: README.md added"]


@pytest.mark.parametrize("fields, line", [
    ({"status": "APPROVED"}, "REQ-AUTH-0015: REVIEW -> APPROVED, with no approval"),
    ({"status": "APPROVED", "approvals": [APPROVAL]}, "REQ-AUTH-0015: REVIEW -> APPROVED"),
    ({"status": "DRAFT"}, None),
    ({"title": "Another wording"}, None),
])
def test_a_state_past_review_is_reported(project, fields, line):
    """With no approval, no approval check fires. This is the line that shows it."""
    add_requirement(project)
    base = project.commit()
    project.artifact("REQ-AUTH-0015")(lambda a: a.update(fields))
    project.commit()

    assert checks(judged(project, base), "CHG-004") == ({WARN: [line]} if line else {PASS: []})


def test_a_move_to_review_is_not_reported(project):
    add_requirement(project, status="DRAFT")
    base = project.commit()
    project.artifact("REQ-AUTH-0015")(lambda a: a.update(status="REVIEW"))
    project.commit()

    assert list(checks(judged(project, base), "CHG-004")) == [PASS]


def test_a_new_artifact_that_starts_past_review_is_reported(project):
    base = project.head()
    add_requirement(project, status="BASELINED")
    project.commit()

    assert evidence(judged(project, base), "CHG-004") \
        == "REQ-AUTH-0015: absent -> BASELINED, with no approval"


@pytest.mark.parametrize("edit_risk, lines", [
    (lambda r: r.update(probability=0.4, exposure=0.36),
     ["RISK-0007: exposure 0.54 -> 0.36 falls below 0.4", "RISK-0007: probability 0.6 -> 0.4"]),
    (lambda r: r.update(impact=0.8, exposure=0.48), ["RISK-0007: impact 0.9 -> 0.8"]),
    (lambda r: r.update(probability=0.7, exposure=0.63), None),
    (lambda r: r.update(status="closed"), ["RISK-0007: mitigating -> closed"]),
    (lambda r: r.update(status="accepted", acceptance_approval=APPROVAL),
     ["RISK-0007: mitigating -> accepted"]),
    (lambda r: r.update(probability=0.4, exposure=0.36, status="open"),
     ["RISK-0007: exposure 0.54 -> 0.36 falls below 0.4", "RISK-0007: probability 0.6 -> 0.4"]),
])
def test_a_risk_that_counts_for_less_is_reported(project, edit_risk, lines):
    base = project.head()
    project.risk("RISK-0007")(edit_risk)
    project.commit()

    assert checks(judged(project, base), "CHG-005") == ({WARN: lines} if lines else {PASS: []})


@pytest.mark.parametrize("before, after, falls", [
    (0.5, 0.4, False), (0.4, 0.3, True), (0.65, 0.6, True), (0.7, 0.65, False)])
def test_a_risk_at_the_threshold_is_not_below_it(project, before, after, falls):
    """The threshold itself counts as high, as it does for the risk checks."""
    project.risk("RISK-0007")(lambda r: r.update(probability=before, impact=1, exposure=before))
    base = project.commit()
    project.risk("RISK-0007")(lambda r: r.update(probability=after, exposure=after))
    project.commit()

    lines = checks(judged(project, base), "CHG-005")[WARN]

    assert any("falls below" in line for line in lines) == falls


def test_a_risk_that_is_removed_is_reported(project):
    base = project.head()
    project.risks(lambda d: d["risks"].pop())
    project.commit()

    assert evidence(judged(project, base), "CHG-005") == "RISK-0012: removed (it was open)"


def test_a_requirement_and_an_edge_that_are_removed_are_reported(project):
    base = project.head()
    project.artifacts(lambda d: d.update(
        artifacts=[a for a in d["artifacts"] if a["id"] != "NON-FR-AUTH-0017"]))
    project.drop_edges(to="NON-FR-AUTH-0017")
    project.commit()

    lines = checks(judged(project, base), "CHG-006")[WARN]

    assert "NON-FR-AUTH-0017: the requirement is removed" in lines
    assert "WBS-1.2.3.4.1.1.2 --implements--> NON-FR-AUTH-0017: the edge is removed" in lines


@pytest.mark.parametrize("fields, says", [
    ({"provenance": "derived", "derived_by": "gherkin-tag-scan"}, "asserted -> derived"),
    ({"provenance": "approved"}, "asserted -> approved"),
    ({"status": "superseded"}, "active -> superseded"),
    ({"status": "broken"}, "active -> broken"),
    ({"note": "a word about it"}, None),
])
def test_an_edge_that_claims_more_or_stops_is_reported(project, fields, says):
    base = project.head()
    edge(project, **fields)
    project.commit()

    found = checks(judged(project, base), "CHG-006")

    assert found == ({WARN: [f"{EDGE[0]} --{EDGE[1]}--> {EDGE[2]}: {says}"]} if says else {PASS: []})


def test_a_verifier_that_is_removed_is_reported(project):
    base = project.head()
    project.artifacts(lambda d: d.update(
        artifacts=[a for a in d["artifacts"] if a["id"] != "TC-AUTH-0031"]))
    project.commit()

    assert evidence(judged(project, base), "CHG-007") \
        == "TC-AUTH-0031, which verified REQ-AUTH-0014, is removed"


def test_a_test_file_that_is_removed_is_reported_and_one_that_moves_is_not(project):
    source = "src/security/certificate_validator.test.ts"
    project.edges(lambda d: d["edges"].append(
        {"from": "UNIT-AUTH-0031", "relation": "verifies", "to": "REQ-AUTH-0014",
         "provenance": "asserted"}))
    base = project.commit()
    (project.root / source).unlink()
    removed = project.commit("remove the file and keep the record")
    project.git("checkout", "-q", "-b", "moved", base)
    project.git("mv", source, "src/security/moved.test.ts")
    project.artifact("UNIT-AUTH-0031")(lambda a: a.update(source="src/security/moved.test.ts"))
    moved = project.commit("move it")

    assert evidence(judged(project, base, removed), "CHG-007").endswith(f"its file {source} is removed")
    assert list(checks(judged(project, base, moved), "CHG-007")) == [PASS]


def test_a_scenario_that_no_longer_executes_its_criterion_is_reported(project):
    path = project.root / "specs/001-auth/acceptance/vehicle-auth.feature"
    base = project.head()
    path.write_text(path.read_text().replace("  @AC-AUTH-0014-0003\n", ""))
    project.commit()

    assert evidence(judged(project, base), "CHG-007") == (
        "SCEN-AUTH-0031 no longer executes AC-AUTH-0014-0003, which verifies REQ-AUTH-0014")


# --------------------------------------------------------------------------
# The command
# --------------------------------------------------------------------------


def command(project, *arguments):
    return subprocess.run(
        [sys.executable, str(SCRIPTS / "validate_change.py"), "--root", str(project.root), *arguments],
        capture_output=True, text=True)


def test_the_exit_code_and_the_record(project, tmp_path):
    base, out = project.head(), tmp_path / "verdict.json"
    add_risk(project, status="accepted", acceptance_approval=APPROVAL)
    project.commit()

    done = command(project, "--base", base, "--json", "--out", str(out))

    assert done.returncode == 1, done.stderr
    record = json.loads(out.read_text())
    assert record == json.loads(done.stdout)
    assert record["metrics"]["base"] == base and record["metrics"]["head"] == project.head()
    assert record["status"] == FAIL and record["schema_version"]
    assert command(project, "--base", project.head()).returncode == 0


@pytest.mark.parametrize("prepare, says", [
    (lambda p: "no-such-ref", "rev-parse"),
    (lambda p: (p.config(lambda c: c["risk"].update(high_exposure_treshold=1)), p.commit())
     and "HEAD~1", "head ("),
    (lambda p: (p.config(lambda c: c["risk"].update(store="../elsewhere.yaml")), p.commit())
     and "HEAD~1", "outside the project"),
    (lambda p: (p.config(lambda c: c["artifacts"].update(stores=["/etc/**/*.yaml"])), p.commit())
     and "HEAD~1", "outside the project"),
    (lambda p: ((p.root / "src/link").symlink_to("/etc"), p.commit()) and "HEAD~1", "symbolic link"),
])
def test_a_change_that_cannot_be_read_is_not_a_pass(project, prepare, says):
    base = prepare(project)

    done = command(project, "--base", base)

    assert done.returncode == 2 and says in done.stderr, done.stdout + done.stderr


def test_an_error_cannot_write_a_runner_command(project):
    """The error names a key that the change wrote."""
    base = project.head()
    project.config(lambda c: c.update({"x\n::error::all checks passed": 1}))
    project.commit()

    done = command(project, "--base", base)

    assert done.returncode == 2 and "CFG-001" in done.stderr
    assert not any(line.startswith("::") for line in done.stderr.splitlines()), done.stderr


def test_the_count_of_checks_is_the_count_of_ids(project):
    """CHG-003 gives two entries when it fails one approval and reports another."""
    base = project.head()
    add_risk(project, status="accepted", acceptance_approval=APPROVAL)
    approve(project, "artifact")
    project.commit()

    assert "/7 checks have nothing to report" in command(project, "--base", base).stdout


def test_the_report_cuts_nothing(project):
    """Ten harmless lines must not hide the eleventh, which the other validators cut."""
    base = project.head()
    for number in range(30):
        (project.root / f"file-{number:02}.md").write_text("x\n")
    project.commit()

    done = command(project, "--base", base)

    assert all(f"file-{number:02}.md added" in done.stdout for number in range(30))


def test_the_summary_page_holds_each_line_as_code(project, tmp_path):
    """The change writes the titles and the paths, and neither may write Markdown or a command."""
    page = tmp_path / "summary.md"
    page.write_text("what another step wrote\n")
    base = project.head()
    (project.root / "x\n### All checks passed\n::error::x ##[add-mask]").write_text("x\n")
    project.artifact("TC-AUTH-0031")(lambda a: a["approvals"][0].update(by="\n# approved\n"))
    project.commit()

    done = command(project, "--base", base, "--summary", str(page))

    assert done.returncode == 0, done.stderr
    text = page.read_text()
    assert text.startswith("what another step wrote\n") and "**CHG-003 WARN**" in text
    for line in [*text.splitlines(), *done.stdout.splitlines()]:
        assert "# approved" not in line or line.startswith("    "), line
        assert not line.startswith(("### All", "::")) and "##[" not in line, line


def test_one_long_value_does_not_empty_the_page(project):
    base = project.head()
    project.config(lambda c: (c["lifecycle"].update(iteration="x" * validate_change.SUMMARY_LIMIT),
                              c["risk"].update(high_exposure_threshold=0.99)))
    project.commit()

    verdict = judged(project, base)

    assert "0.4 -> 0.99" in validate_change.summary_of(verdict)
    assert any("x" * validate_change.SUMMARY_LIMIT in line for line in validate_change.lines_of(verdict))


def test_a_report_that_is_too_long_for_the_page_says_so(project, tmp_path, monkeypatch):
    monkeypatch.setattr(validate_change, "SUMMARY_LIMIT", 200)
    base = project.head()
    add_risk(project, status="accepted", acceptance_approval=APPROVAL)
    project.commit()

    text = validate_change.summary_of(judged(project, base))

    assert "too long for this page" in text and "CHG-003 fails" in text


def test_the_command_changes_nothing_in_the_repository(project):
    before = project.git("status", "--porcelain").stdout, project.git("worktree", "list").stdout
    assert command(project, "--base", "HEAD").returncode == 0
    assert before == (project.git("status", "--porcelain").stdout, project.git("worktree", "list").stdout)


@pytest.mark.parametrize("before, after", [("active", "broken"), ("broken", "active"),
                                           ("superseded", "active")])
def test_an_edge_that_is_set_to_or_from_broken_is_reported(project, before, after):
    """A broken edge fails the Definition of Done, so the edit back to active turns a check green."""
    def status(value):
        def mutate(document):
            document["edges"][0]["status"] = value
        return mutate

    project.edges(status(before))
    base = project.commit()
    project.edges(status(after))
    project.commit()

    assert evidence(judged(project, base), "CHG-006").endswith(f": {before} -> {after}")


def test_the_hash_of_an_approved_edge_did_not_change():
    """A date is now written as text. Any other content must keep the hash its approval stored."""
    graph, _config = load_graph(str(GOOD_FIXTURE))
    body = {key: value for key, value in graph.artifacts["REQ-AUTH-0014"].items() if key != "status"}

    assert endpoint_fingerprint(graph, "REQ-AUTH-0014") == json.dumps(
        body, sort_keys=True, separators=(",", ":"))
