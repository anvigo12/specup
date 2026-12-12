"""Every verdict states the run that produced it (NON-FR-CORE-0005 to NON-FR-CORE-0009).

A verdict used to hold a status, its checks and its metrics. A file kept as evidence said nothing
about which commit, which configuration or which version of SpecUP had produced it, so two
verdicts that disagreed could not be compared. The envelope adds seven fields to the JSON
verdict, and each of the five statements the maintainer approved is one test class below:

    git_commit      the commit that was evaluated                          NON-FR-CORE-0005
    git_dirty       whether the working tree held uncommitted changes      NON-FR-CORE-0006
    config_files    the configuration files that were read                 NON-FR-CORE-0007
    config_sha256   one digest of those files                              NON-FR-CORE-0008
    specup_version, schema_version, generated_at                           NON-FR-CORE-0009

When git cannot answer, the commit and the dirty flag are `null` and the run goes on. The ERROR
record of a run that could not be evaluated carries the envelope too. Three records are written
before a project root exists, and they carry none: the one for an argument error, the one for a
missing PyYAML, and the one that `run.sh` writes (`test_launcher.py`).

They do NOT test that the fields are true outside git: a `null` states that git could not say.
"""

from __future__ import annotations

import datetime
import hashlib
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys

import pytest
import yaml

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS = REPO_ROOT / "extensions" / "openup" / "scripts" / "python"
CONFIG = ".specify/extensions/openup/openup-config.yml"
ARCHITECTURE = "GATE-LIFECYCLE_ARCHITECTURE"

ENVELOPE = ("schema_version", "specup_version", "git_commit", "git_dirty", "config_files",
            "config_sha256", "generated_at")

# Every command that writes one JSON verdict of the shared shape, and the audit's report.
COMMANDS = [
    ("validate_wbs.py", ()), ("validate_risk.py", ()), ("validate_trace.py", ()),
    ("validate_done.py", ()), ("validate_context.py", ()), ("validate_approvals.py", ()),
    ("validate_docs.py", ()), ("validate_workflows.py", ()), ("validate_evidence.py", ()),
    ("select_work.py", ()), ("derive_edges.py", ()), ("render_views.py", ()), ("audit.py", ()),
    ("evaluate_gate.py", ("--gate", ARCHITECTURE)),
    ("derive_edges.py", ("--write",)), ("render_views.py", ("--write",)),
]


def run_verdict(root: pathlib.Path, script: str, *argv: str, env: dict | None = None):
    """Run one command and return (exit code, the JSON on stdout, the JSON in the --out file)."""
    out = root.parent / "verdict-out.json"
    out.unlink(missing_ok=True)
    result = subprocess.run(
        [sys.executable, str(SCRIPTS / script), "--root", str(root), "--json", "--out", str(out),
         *argv], capture_output=True, text=True, env=env)
    written = json.loads(out.read_text()) if out.exists() else None
    return result.returncode, json.loads(result.stdout), written


def envelope_of(project, script: str = "validate_wbs.py", *argv: str, env: dict | None = None):
    return run_verdict(project.root, script, *argv, env=env)[1]


# --------------------------------------------------------------------------
# All seven fields are on every verdict
# --------------------------------------------------------------------------


@pytest.mark.parametrize("script, argv", COMMANDS, ids=[" ".join([s, *a]) for s, a in COMMANDS])
def test_every_verdict_carries_the_envelope_on_stdout_and_in_the_file(project, script, argv):
    code, payload, written = run_verdict(project.root, script, *argv)

    assert code in (0, 1), payload
    assert all(key in payload for key in ENVELOPE), sorted(payload)
    assert written == payload


def test_a_write_gives_the_verdict_on_what_it_wrote(project):
    """`--write --json` used to print text and to leave the `--out` file unwritten."""
    (project.root / ".specify" / "wbs" / "wbs.md").write_text("a stale view\n")
    assert run_verdict(project.root, "render_views.py")[0] == 1, "the control: the view is stale"

    code, payload, _ = run_verdict(project.root, "render_views.py", "--write")

    assert code == 0 and payload["status"] == "PASS"
    assert run_verdict(project.root, "render_views.py")[0] == 0


def test_the_scaffold_carries_the_envelope_on_stdout(project):
    """`init_openup.py` has its own parser and no `--out`, so it is run without one."""
    result = subprocess.run(
        [sys.executable, str(SCRIPTS / "init_openup.py"), "--root", str(project.root), "--json"],
        capture_output=True, text=True)

    assert result.returncode == 0, result.stdout + result.stderr
    assert all(key in json.loads(result.stdout) for key in ENVELOPE)


def test_the_ids_only_file_carries_the_envelope_and_stdout_stays_a_bare_array(project, tmp_path):
    out = tmp_path / "ids.json"

    result = subprocess.run(
        [sys.executable, str(SCRIPTS / "select_work.py"), "--root", str(project.root),
         "--ids-only", "--out", str(out)], capture_output=True, text=True)

    assert result.returncode == 0
    assert isinstance(json.loads(result.stdout), list)
    assert all(key in json.loads(out.read_text()) for key in ENVELOPE)


def test_the_audit_carries_it_once_and_not_in_every_section(project):
    payload = envelope_of(project, "audit.py")

    assert all(key in payload for key in ENVELOPE)
    assert not any(key in section for section in payload["sections"].values() for key in ENVELOPE)


def test_the_text_report_is_unchanged(project):
    result = subprocess.run(
        [sys.executable, str(SCRIPTS / "validate_wbs.py"), "--root", str(project.root)],
        capture_output=True, text=True)

    assert result.stdout.startswith("validate-wbs: PASS")
    assert not any(key in result.stdout for key in ("git_commit", "config_sha256", "generated_at"))


def test_a_verdict_keeps_its_own_fields_beside_the_envelope(project):
    payload = envelope_of(project)

    assert {"validator", "status", "checks", "metrics"} <= set(payload)


def test_a_caller_with_no_root_gets_no_envelope():
    """`emit` takes a root so that an old caller keeps its old output."""
    import io
    import contextlib

    import openup_model

    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer):
        openup_model.emit(openup_model.Verdict("probe"), as_json=True)

    assert not any(key in json.loads(buffer.getvalue()) for key in ENVELOPE)


# --------------------------------------------------------------------------
# NON-FR-CORE-0005: the commit that was evaluated
# --------------------------------------------------------------------------


def test_the_verdict_states_the_commit_at_head(project):
    assert envelope_of(project)["git_commit"] == project.head()


def test_the_commit_follows_head(project):
    before = envelope_of(project)["git_commit"]

    after = project.commit("another commit")

    assert after != before and envelope_of(project)["git_commit"] == after


def test_the_commit_is_null_when_the_project_is_not_a_repository_and_the_run_goes_on(project):
    shutil.rmtree(project.root / ".git")

    code, payload, _ = run_verdict(project.root, "validate_wbs.py")

    assert code == 0 and payload["status"] == "PASS"
    assert payload["git_commit"] is None and payload["git_dirty"] is None


def test_the_commit_is_null_when_git_is_missing_and_the_run_goes_on(project, tmp_path):
    nowhere = tmp_path / "no-git"
    nowhere.mkdir()

    code, payload, _ = run_verdict(project.root, "validate_wbs.py",
                                   env={**os.environ, "PATH": str(nowhere)})

    assert code == 0 and payload["status"] == "PASS"
    assert payload["git_commit"] is None and payload["git_dirty"] is None


def test_the_commit_is_null_in_a_repository_with_no_commit(project):
    shutil.rmtree(project.root / ".git")
    project.git("init", "-q")

    payload = envelope_of(project)

    assert payload["git_commit"] is None and payload["git_dirty"] is None


# --------------------------------------------------------------------------
# NON-FR-CORE-0006: uncommitted changes
# --------------------------------------------------------------------------


def test_a_clean_working_tree_is_not_dirty(project):
    assert envelope_of(project)["git_dirty"] is False


def test_a_changed_tracked_file_makes_the_tree_dirty(project):
    path = project.root / ".specify" / "wbs" / "wbs.yaml"
    path.write_text(path.read_text() + "\n# not committed\n")

    assert envelope_of(project)["git_dirty"] is True


def test_a_new_untracked_file_makes_the_tree_dirty(project):
    """An overlay that was never committed changes a run while no tracked file changes."""
    overlay = project.root / ".specify" / "workflows" / "overlays" / "openup-inception"
    overlay.mkdir(parents=True)
    (overlay / "quiet.yml").write_text("id: quiet\nextends: openup-inception\nedits: []\n")

    assert envelope_of(project)["git_dirty"] is True


def test_a_staged_change_makes_the_tree_dirty(project):
    path = project.root / ".specify" / "wbs" / "wbs.yaml"
    path.write_text(path.read_text() + "\n# staged\n")
    project.git("add", "-A")

    assert envelope_of(project)["git_dirty"] is True


def test_an_ignored_file_does_not_make_the_tree_dirty(project):
    (project.root / ".gitignore").write_text("scratch/\n")
    project.commit("ignore a directory")
    (project.root / "scratch").mkdir()
    (project.root / "scratch" / "notes.txt").write_text("not tracked and not shown\n")

    assert envelope_of(project)["git_dirty"] is False


def test_committing_the_change_makes_the_tree_clean_again(project):
    path = project.root / ".specify" / "wbs" / "wbs.yaml"
    path.write_text(path.read_text() + "\n# a note\n")
    assert envelope_of(project)["git_dirty"] is True

    project.commit("a note")

    assert envelope_of(project)["git_dirty"] is False


# --------------------------------------------------------------------------
# NON-FR-CORE-0007 and NON-FR-CORE-0008: the configuration and its digest
# --------------------------------------------------------------------------


def test_the_verdict_lists_the_one_configuration_file_it_read(project):
    assert envelope_of(project)["config_files"] == [CONFIG]


def test_the_listed_file_is_the_product_copy_when_the_project_has_no_other(tmp_path):
    root = tmp_path / "project"
    (root / "extensions" / "openup").mkdir(parents=True)
    shutil.copyfile(REPO_ROOT / "extensions" / "openup" / "openup-config.yml",
                    root / "extensions" / "openup" / "openup-config.yml")

    payload = run_verdict(root, "validate_wbs.py")[1]

    assert payload["config_files"] == ["extensions/openup/openup-config.yml"]


def test_a_project_with_no_configuration_file_lists_none(tmp_path):
    root = tmp_path / "project"
    root.mkdir()

    payload = run_verdict(root, "validate_wbs.py")[1]

    assert payload["config_files"] == []
    assert payload["config_sha256"] == hashlib.sha256(b"").hexdigest()


def test_a_local_file_is_not_listed_because_it_is_not_read(project):
    (project.root / ".specify" / "extensions" / "openup" / "openup-config.local.yml").write_text(
        "risk:\n  high_exposure_threshold: 0.99\n")

    assert envelope_of(project)["config_files"] == [CONFIG]


def test_the_digest_is_the_sha256_of_the_file_that_was_read(project):
    expected = hashlib.sha256((project.root / CONFIG).read_bytes()).hexdigest()

    assert envelope_of(project)["config_sha256"] == expected


def test_the_digest_changes_when_the_configuration_changes_and_only_then(project):
    first = envelope_of(project)["config_sha256"]

    other = project.root / ".specify" / "wbs" / "wbs.yaml"
    other.write_text(other.read_text() + "\n# not configuration\n")
    assert envelope_of(project)["config_sha256"] == first

    project.config(lambda document: document["risk"].update(high_exposure_threshold=0.41))
    assert envelope_of(project)["config_sha256"] != first


# --------------------------------------------------------------------------
# NON-FR-CORE-0009: versions and time
# --------------------------------------------------------------------------


def test_the_verdict_states_the_specup_version_of_the_manifest(project):
    manifest = yaml.safe_load((REPO_ROOT / "extensions" / "openup" / "extension.yml").read_text())

    assert envelope_of(project)["specup_version"] == manifest["extension"]["version"]


def test_the_verdict_states_the_schema_version_of_the_envelope(project):
    assert envelope_of(project)["schema_version"] == "1.0"


def test_the_verdict_states_the_time_of_the_run_in_utc_to_the_second(project):
    before = datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0)

    stated = envelope_of(project)["generated_at"]

    after = datetime.datetime.now(datetime.timezone.utc)
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", stated), stated
    moment = datetime.datetime.strptime(stated, "%Y-%m-%dT%H:%M:%SZ").replace(
        tzinfo=datetime.timezone.utc)
    assert before <= moment <= after


# --------------------------------------------------------------------------
# A run that could not be evaluated, and the two records written before a root exists
# --------------------------------------------------------------------------


def test_the_error_record_of_a_run_that_could_not_be_evaluated_carries_the_envelope(project):
    (project.root / CONFIG).write_text("traceability: [unclosed\n")

    code, payload, written = run_verdict(project.root, "validate_wbs.py")

    assert code == 2 and payload["status"] == "ERROR"
    assert all(key in payload for key in ENVELOPE)
    assert payload["git_commit"] == project.head()
    assert written == payload


def test_an_argument_error_writes_a_record_with_no_envelope(project, tmp_path):
    """The argument parser fails before a root is known. The record says so by what it lacks."""
    out = tmp_path / "record.json"

    result = subprocess.run(
        [sys.executable, str(SCRIPTS / "validate_wbs.py"), "--root", str(project.root),
         "--no-such-flag", "--out", str(out)], capture_output=True, text=True)

    assert result.returncode == 2
    record = json.loads(out.read_text())
    assert record["status"] == "ERROR" and not any(key in record for key in ENVELOPE)
