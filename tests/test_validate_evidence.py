"""A gate rejects evidence that names no commit, and evidence that is not current (REQ-GATE-0007, REQ-GATE-0008).

Measured in PR-03 of `.claude/plans/production-readiness.md`: with `acceptance-results.json` set
to `{"total": 1}`, the Construction gate exited 0, and the other two records passed on
`{"status": "passed"}`. A record had no schema, no commit and no producer, so a record from any
other commit scored the same.

`validate_evidence.py` reads each record against `evidence.schema.json` (EVD-000) and compares
the commit it names with HEAD and with the perimeter (EVD-001). The three gate conditions that
score a record go through it. These tests cover the shape, the commit, the exit code when git
cannot answer, and what each condition still decides for itself.

The shared `project` is a git repository. Its records name the commit before HEAD, and the one
change between the two is outside the perimeter, so the records are current. Each test that
needs a stale record changes the perimeter and commits.

They do NOT test that a record is true. Nothing can, and `AGENTS.md` says so. They do NOT test
EVD-002, which has no approved wording and is not built.
"""

from __future__ import annotations

import json
import os
import pathlib
import shutil
import subprocess
import sys

import pytest
import validate_evidence
from conftest import run_git
from openup_model import GitUnavailable, load_graph

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS = REPO_ROOT / "extensions" / "openup" / "scripts" / "python"

ACCEPTANCE, REVIEW, VALIDATION = ("acceptance-results.json", "security-review.json",
                                  "security-validation.json")
NAMES = (ACCEPTANCE, REVIEW, VALIDATION)

# The gate that scores each record, and the condition that does.
CONDITION = {
    ACCEPTANCE: ("GATE-INITIAL_OPERATIONAL_CAPABILITY", "acceptance_scenarios_passing"),
    REVIEW: ("GATE-LIFECYCLE_ARCHITECTURE", "security_review_complete"),
    VALIDATION: ("GATE-PRODUCT_RELEASE", "security_validation_passed"),
}


def read(project, name: str) -> validate_evidence.Record:
    graph, _ = load_graph(str(project.root))
    return validate_evidence.read_record(graph, name)


def check(verdict, check_id: str):
    return next(item for item in verdict.checks if item.id == check_id)


def stamp(project, name: str, commit: str) -> None:
    project.edit_evidence(name, lambda document: document["subject"].update(git_commit=commit))


def perimeter_file(project) -> str:
    graph, _ = load_graph(str(project.root))
    return graph.perimeter_files()[0]


def change_the_perimeter(project, message: str = "change the perimeter") -> str:
    """Edit one file inside the perimeter and commit it. Return the path."""
    target = perimeter_file(project)
    path = project.root / target
    path.write_text(path.read_text() + "\nchanged\n")
    project.commit(message)
    return target


def run_script(root: pathlib.Path, script: str, *argv: str, env: dict | None = None):
    return subprocess.run([sys.executable, str(SCRIPTS / script), "--root", str(root), *argv],
                          capture_output=True, text=True, env=env)


# --------------------------------------------------------------------------
# The good fixture, and the plan's own example
# --------------------------------------------------------------------------


def test_the_good_fixture_has_three_conforming_current_records(project):
    verdict = project.run("validate_evidence")

    assert verdict.status == "PASS", [c.id for c in verdict.checks if c.status == "FAIL"]
    assert verdict.metrics == {"present": sorted(NAMES), "absent": []}


def test_the_record_in_the_plan_no_longer_passes_the_construction_gate(project):
    """`{"total": 1}` made the Construction gate exit 0. It has no envelope and no `passed`."""
    project.write_evidence(ACCEPTANCE, {"total": 1})

    verdict = project.gate(CONDITION[ACCEPTANCE][0])

    condition = check(verdict, "acceptance_scenarios_passing")
    assert condition.status == "FAIL"
    assert "does not conform" in condition.message
    assert any("producer" in item for item in condition.evidence)


# --------------------------------------------------------------------------
# EVD-000: a record that names no commit, or has no shape
# --------------------------------------------------------------------------


@pytest.mark.parametrize("key", ["schema_version", "producer", "subject", "generated_at"])
@pytest.mark.parametrize("name", NAMES)
def test_a_record_without_an_envelope_key_does_not_conform(project, name, key):
    project.edit_evidence(name, lambda document: document.pop(key))

    record = read(project, name)

    assert any(key in problem for problem in record.conformity), record.conformity
    assert record.freshness == [], "a record with no shape is not asked about its commit"


@pytest.mark.parametrize("commit", [
    "abc1234", "A" * 40, "g" * 40, "a" * 39, "a" * 41, f"{'a' * 39} ", 1234, None, ["a" * 40],
], ids=["abbreviation", "uppercase", "not hex", "39 digits", "41 digits", "a space", "number",
        "null", "list"])
def test_a_record_must_name_a_full_commit(project, commit):
    project.edit_evidence(ACCEPTANCE, lambda document: document["subject"].update(git_commit=commit))

    assert read(project, ACCEPTANCE).conformity


def test_a_record_with_no_commit_at_all_does_not_conform(project):
    project.edit_evidence(ACCEPTANCE, lambda document: document["subject"].clear())

    assert any("git_commit" in problem for problem in read(project, ACCEPTANCE).conformity)


@pytest.mark.parametrize("change", [
    lambda d: d.update(schema_version="2.0"),
    lambda d: d.update(generated_at="yesterday"),
    lambda d: d.update(generated_at="2026-12-09 10:00:00"),
    lambda d: d.update(producer=""),
    lambda d: d.update(producer=7),
    lambda d: d["subject"].update(extra="x"),
], ids=["version", "word", "no zone", "empty producer", "number producer", "extra subject key"])
def test_each_part_of_the_envelope_is_checked(project, change):
    project.edit_evidence(REVIEW, change)

    assert read(project, REVIEW).conformity


@pytest.mark.parametrize("name, change", [
    (ACCEPTANCE, lambda d: d.pop("failed")),
    (ACCEPTANCE, lambda d: d.pop("passed")),
    (ACCEPTANCE, lambda d: d.pop("total")),
    (ACCEPTANCE, lambda d: d.update(total="2")),
    (ACCEPTANCE, lambda d: d.update(failed=-1)),
    (ACCEPTANCE, lambda d: d.update(failed=1.5)),
    (ACCEPTANCE, lambda d: d.update(failures="one")),
    (REVIEW, lambda d: d.pop("status")),
    (REVIEW, lambda d: d.update(status="")),
    (REVIEW, lambda d: d.update(status=1)),
    (VALIDATION, lambda d: d.pop("status")),
    (VALIDATION, lambda d: d.pop("critical_findings")),
    (VALIDATION, lambda d: d.update(critical_findings="0")),
    (VALIDATION, lambda d: d.update(critical_findings=-1)),
], ids=lambda value: value if isinstance(value, str) else "")
def test_the_body_of_each_record_is_checked(project, name, change):
    """A missing count read as zero is how a record with no count used to pass."""
    project.edit_evidence(name, change)

    assert read(project, name).conformity


@pytest.mark.parametrize("text", ["", "{", "not json", "[]", "7", '"text"', "null"])
def test_a_file_that_is_not_a_json_object_does_not_conform(project, text):
    (project.root / ".specify" / "evidence" / ACCEPTANCE).write_text(text)

    record = read(project, ACCEPTANCE)

    assert record.present and record.conformity and record.document is None


def test_a_producer_may_add_fields_of_its_own(project):
    """The schema checks what a gate reads. It does not forbid a producer from saying more."""
    project.edit_evidence(ACCEPTANCE, lambda document: document.update(runner="ci", seed=7))

    assert read(project, ACCEPTANCE).problems == []


def test_a_record_that_does_not_conform_is_rejected_before_git_is_asked(project):
    """With no repository at all, the answer is still a failed record and not exit 2.

    Every record is broken, because git is asked about any record that conforms.
    """
    shutil.rmtree(project.root / ".git")
    for name in NAMES:
        project.write_evidence(name, {"total": 1})

    result = run_script(project.root, "validate_evidence.py", "--json")

    assert result.returncode == 1, result.stdout + result.stderr
    assert check_in(result, "EVD-000")["status"] == "FAIL"


def check_in(result: subprocess.CompletedProcess, check_id: str) -> dict:
    return next(item for item in json.loads(result.stdout)["checks"] if item["id"] == check_id)


# --------------------------------------------------------------------------
# EVD-001: a record that is not current for the perimeter
# --------------------------------------------------------------------------


def test_a_record_that_names_head_is_current(project):
    change_the_perimeter(project)
    stamp(project, ACCEPTANCE, project.head())

    assert read(project, ACCEPTANCE).problems == []


def test_a_change_outside_the_perimeter_does_not_make_a_record_stale(project):
    path = project.root / ".specify" / "wbs" / "wbs.yaml"
    path.write_text(path.read_text() + "\n# a note\n")
    project.commit("change a governance file")

    assert read(project, ACCEPTANCE).freshness == []


def test_a_change_inside_the_perimeter_makes_a_record_stale_and_names_the_file(project):
    target = change_the_perimeter(project)

    record = read(project, ACCEPTANCE)

    assert record.conformity == []
    assert len(record.freshness) == 1
    assert target in record.freshness[0] and "changed since" in record.freshness[0]


def test_a_deleted_perimeter_file_makes_a_record_stale(project):
    target = perimeter_file(project)
    project.git("rm", "-q", target)
    project.commit("delete a file in the perimeter")

    assert target in read(project, ACCEPTANCE).freshness[0]


def test_a_renamed_perimeter_file_makes_a_record_stale(project):
    """Both names are listed, so a move into or out of the perimeter is seen either way."""
    target = perimeter_file(project)
    moved = str(pathlib.PurePosixPath(target).with_name("moved_" + pathlib.PurePosixPath(target).name))
    project.git("mv", target, moved)
    project.commit("rename a file in the perimeter")

    assert read(project, ACCEPTANCE).freshness


def test_a_record_for_a_commit_on_another_branch_is_judged_by_the_perimeter(project):
    """The rule compares trees. It does not ask whether the commit is an ancestor."""
    project.git("checkout", "-q", "-b", "other")
    change_the_perimeter(project, "on another branch")
    other = project.head()
    project.git("checkout", "-q", "main")
    stamp(project, ACCEPTANCE, other)

    assert read(project, ACCEPTANCE).freshness


def test_a_commit_that_is_not_in_the_repository_is_not_current(project):
    stamp(project, ACCEPTANCE, "1234567890abcdef1234567890abcdef12345678")

    record = read(project, ACCEPTANCE)

    assert record.conformity == []
    assert "not a commit in this repository" in record.freshness[0]


def test_the_placeholder_commit_in_the_fixture_is_not_current(project):
    stamp(project, ACCEPTANCE, "0" * 40)

    assert read(project, ACCEPTANCE).freshness


def test_the_check_reads_committed_files_and_not_the_working_tree(project):
    """A change not yet committed is reported in the envelope of the verdict, and not here."""
    target = perimeter_file(project)
    path = project.root / target
    path.write_text(path.read_text() + "\nuncommitted\n")

    assert read(project, ACCEPTANCE).problems == []


def test_a_stale_record_is_one_failure_per_record(project):
    change_the_perimeter(project)

    verdict = project.run("validate_evidence")

    assert verdict.status == "FAIL"
    assert check(verdict, "EVD-000").status == "PASS"
    assert check(verdict, "EVD-001").status == "FAIL"
    assert len(check(verdict, "EVD-001").evidence) == 3


# --------------------------------------------------------------------------
# When git cannot answer, the run does not evaluate: exit 2
# --------------------------------------------------------------------------


def test_a_project_that_is_not_a_repository_exits_2_when_a_record_names_a_commit(project, tmp_path):
    shutil.rmtree(project.root / ".git")
    out = tmp_path / "verdict.json"

    result = run_script(project.root, "validate_evidence.py", "--json", "--out", str(out))

    assert result.returncode == 2, result.stdout + result.stderr
    payload = json.loads(result.stdout)
    assert payload["status"] == "ERROR" and "not a git repository" in payload["error"]
    assert json.loads(out.read_text()) == payload


def test_a_missing_git_exits_2(project, tmp_path):
    nowhere = tmp_path / "no-git"
    nowhere.mkdir()
    environment = {**os.environ, "PATH": str(nowhere)}

    result = run_script(project.root, "validate_evidence.py", "--json", env=environment)

    assert result.returncode == 2, result.stdout + result.stderr
    assert "git is not on PATH" in json.loads(result.stdout)["error"]


def test_a_repository_with_no_commit_exits_2(project):
    shutil.rmtree(project.root / ".git")
    project.git("init", "-q")

    result = run_script(project.root, "validate_evidence.py", "--json")

    assert result.returncode == 2, result.stdout + result.stderr
    assert "no commit" in json.loads(result.stdout)["error"]


def test_a_gate_that_needs_git_and_cannot_have_it_exits_2_and_not_1(project):
    """Failing the condition would call a missing binary a failed gate, and offer an override."""
    shutil.rmtree(project.root / ".git")

    result = run_script(project.root, "evaluate_gate.py", "--gate", CONDITION[REVIEW][0], "--json")

    assert result.returncode == 2, result.stdout + result.stderr
    assert json.loads(result.stdout)["status"] == "ERROR"


def test_in_process_the_condition_raises_so_that_nothing_swallows_it(project):
    shutil.rmtree(project.root / ".git")

    with pytest.raises(GitUnavailable):
        project.gate(CONDITION[REVIEW][0])


def test_git_is_not_asked_when_there_is_no_record_to_check(project):
    """No repository and no record: the condition fails for the missing record, as it did."""
    shutil.rmtree(project.root / ".git")
    for name in NAMES:
        (project.root / ".specify" / "evidence" / name).unlink()

    assert run_script(project.root, "validate_evidence.py", "--json").returncode == 0
    result = run_script(project.root, "evaluate_gate.py", "--gate", CONDITION[REVIEW][0], "--json")
    assert result.returncode == 1, result.stdout + result.stderr
    assert check_in(result, "security_review_complete")["status"] == "FAIL"


# --------------------------------------------------------------------------
# The three conditions: what each still decides for itself
# --------------------------------------------------------------------------


@pytest.mark.parametrize("name", NAMES)
def test_each_condition_passes_on_the_good_fixture(project, name):
    gate, condition = CONDITION[name]

    assert check(project.gate(gate), condition).status == "PASS"


@pytest.mark.parametrize("name", NAMES)
def test_a_missing_record_still_fails_its_condition(project, name):
    gate, condition = CONDITION[name]
    (project.root / ".specify" / "evidence" / name).unlink()

    result = check(project.gate(gate), condition)

    assert result.status == "FAIL" and result.message.startswith("no ")


@pytest.mark.parametrize("name", NAMES)
def test_a_record_that_does_not_conform_fails_its_condition_at_once(project, name):
    gate, condition = CONDITION[name]
    project.edit_evidence(name, lambda document: document.pop("subject"))

    result = check(project.gate(gate), condition)

    assert result.status == "FAIL" and "does not conform to evidence.schema.json" in result.message
    assert any("subject" in item for item in result.evidence)


@pytest.mark.parametrize("name", NAMES)
def test_a_stale_record_fails_its_condition_at_once(project, name):
    gate, condition = CONDITION[name]
    change_the_perimeter(project)

    result = check(project.gate(gate), condition)

    assert result.status == "FAIL" and "not current for the perimeter" in result.message


@pytest.mark.parametrize("name, change, fragment", [
    (ACCEPTANCE, lambda d: d.update(passed=1, failed=1, failures=["a scenario"]), "failing"),
    (ACCEPTANCE, lambda d: d.update(total=0, passed=0, failed=0, failures=[]), "0/0"),
    (REVIEW, lambda d: d.update(status="failed"), "failed"),
    (VALIDATION, lambda d: d.update(status="failed"), "failed"),
    (VALIDATION, lambda d: d.update(critical_findings=3), "3 critical"),
])
def test_a_current_record_is_still_read_for_what_it_says(project, name, change, fragment):
    """The new checks decide whether a record may be scored. They do not decide the score."""
    gate, condition = CONDITION[name]
    project.edit_evidence(name, change)

    result = check(project.gate(gate), condition)

    assert result.status == "FAIL"
    assert fragment in result.message or any(fragment in item for item in result.evidence)


# --------------------------------------------------------------------------
# The command
# --------------------------------------------------------------------------


def test_the_command_exits_0_on_the_good_fixture_and_writes_its_verdict(project, tmp_path):
    out = tmp_path / "verdict.json"

    result = run_script(project.root, "validate_evidence.py", "--json", "--out", str(out))

    assert result.returncode == 0, result.stdout + result.stderr
    assert json.loads(out.read_text()) == json.loads(result.stdout)
    assert [item["id"] for item in json.loads(result.stdout)["checks"]] == ["EVD-000", "EVD-001"]


def test_the_command_exits_1_for_a_record_that_does_not_conform(project):
    project.write_evidence(REVIEW, {"status": "passed"})

    result = run_script(project.root, "validate_evidence.py", "--json")

    assert result.returncode == 1
    assert check_in(result, "EVD-000")["status"] == "FAIL"


def test_a_project_with_no_record_passes_the_command(project):
    for name in NAMES:
        (project.root / ".specify" / "evidence" / name).unlink()

    verdict = project.run("validate_evidence")

    assert verdict.status == "PASS"
    assert verdict.metrics == {"present": [], "absent": sorted(NAMES)}


# --------------------------------------------------------------------------
# What git is told must not change what git answers about a commit
# --------------------------------------------------------------------------


def test_a_replace_ref_does_not_make_stale_evidence_current(project):
    """`git replace` made the commit the records name read as HEAD, and the gate passed."""
    tested = project.head()
    for name in NAMES:
        stamp(project, name, tested)
    change_the_perimeter(project)
    assert read(project, ACCEPTANCE).freshness != [], "the control: stale before the ref"
    project.git("replace", tested, project.head())

    assert read(project, ACCEPTANCE).freshness != []


def test_a_submodule_marked_ignored_still_makes_evidence_stale(project, tmp_path):
    """`ignore = all` in .gitmodules hid a submodule change from the freshness diff."""
    library = project.root / "src" / "lib"
    library.mkdir(parents=True)
    (library / "lib.py").write_text("one\n")
    for args in (("init", "-q"), ("add", "-A"), ("commit", "-q", "-m", "one")):
        run_git(library, *args)
    project.git("add", "src/lib")
    (project.root / ".gitmodules").write_text(
        '[submodule "src/lib"]\n\tpath = src/lib\n\turl = ./src/lib\n\tignore = all\n')
    tested = project.commit("add a library")
    for name in NAMES:
        stamp(project, name, tested)
    (library / "lib.py").write_text("two\n")
    for args in (("add", "-A"), ("commit", "-q", "-m", "two")):
        run_git(library, *args)
    # `git add` skips an ignored submodule, so the new pointer is recorded directly.
    head = run_git(library, "rev-parse", "HEAD").stdout.strip()
    project.git("update-index", "--cacheinfo", f"160000,{head},src/lib")
    project.git("commit", "-q", "-m", "move the library")

    assert read(project, ACCEPTANCE).freshness != []
