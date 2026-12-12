"""Every command prints the SpecUP version and exits 0 when it receives --version.

NON-FR-CORE-0012 states the rule. Before it, `audit.py --version` was refused as an unknown
argument, so a person had no way to ask which version of SpecUP a command came from, except to read
a verdict after a run. The flag is read when argparse reaches it, so a command that has required
arguments prints its version without them, and a command that writes a file does not write.

The commands are found by what they are: a script with a `__main__` guard. The list that follows
is the list of every command that exists, and a test fails when the two differ. A new command
must be added here, and must accept the flag, before the suite passes.

They do NOT test the text of the version beyond its place in the line: `test_bootstrap.py` tests
how it is read.
"""

from __future__ import annotations

import os
import pathlib
import re
import subprocess
import sys

import pytest
import yaml

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS = REPO_ROOT / "extensions" / "openup" / "scripts" / "python"

COMMANDS = [
    "approve_edge.py", "audit.py", "derive_edges.py", "evaluate_gate.py", "evaluation_tree.py",
    "impact.py",
    "init_openup.py", "record_override.py", "render_views.py", "select_work.py",
    "validate_approvals.py", "validate_change.py", "validate_context.py", "validate_docs.py", "validate_done.py",
    "validate_evidence.py", "validate_risk.py", "validate_trace.py", "validate_wbs.py",
    "validate_workflows.py",
]

VERSION = str(yaml.safe_load(
    (REPO_ROOT / "extensions" / "openup" / "extension.yml").read_text())["extension"]["version"])


def run(script: str, *argv: str, env: dict | None = None) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(SCRIPTS / script), *argv],
                          capture_output=True, text=True, env=env)


def line_for(script: str) -> str:
    return f"{script} (SpecUP {VERSION})\n"


def snapshot(root: pathlib.Path) -> dict[str, bytes]:
    """Every file under `root` and what it holds, apart from git's own files."""
    return {str(path.relative_to(root)): path.read_bytes() for path in sorted(root.rglob("*"))
            if path.is_file() and ".git" not in path.relative_to(root).parts}


# --------------------------------------------------------------------------
# The list of commands is the list that exists
# --------------------------------------------------------------------------


def test_the_commands_this_file_covers_are_the_commands_that_exist():
    found = sorted(path.name for path in SCRIPTS.glob("*.py")
                   if "__main__" in path.read_text())

    assert found == sorted(COMMANDS), (
        "a command was added or removed: update COMMANDS here, and the count of commands in the "
        "README and the manual")


# --------------------------------------------------------------------------
# The flag, on every command
# --------------------------------------------------------------------------


@pytest.mark.parametrize("script", COMMANDS)
def test_every_command_prints_its_name_and_the_version_and_exits_0(script):
    result = run(script, "--version")

    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout == line_for(script)
    assert result.stderr == ""


@pytest.mark.parametrize("script", COMMANDS)
def test_the_version_is_the_one_in_the_extension_manifest(script):
    stated = re.fullmatch(r"\S+ \(SpecUP (\S+)\)\n", run(script, "--version").stdout)

    assert stated and stated.group(1) == VERSION


@pytest.mark.parametrize("script", COMMANDS)
def test_the_flag_needs_no_project_and_no_other_argument(script, tmp_path):
    """The three commands with required arguments are in this list, and so is a missing root."""
    result = run(script, "--root", str(tmp_path / "no-such-directory"), "--version")

    assert result.returncode == 0 and result.stdout == line_for(script), (
        result.stdout + result.stderr)


@pytest.mark.parametrize("script", COMMANDS)
def test_the_flag_is_in_the_help_text(script):
    result = run(script, "--help")

    assert result.returncode == 0 and "--version" in result.stdout


# --------------------------------------------------------------------------
# It answers, and does nothing else
# --------------------------------------------------------------------------


def test_the_flag_answers_before_the_command_judges_its_other_arguments():
    """`NO-SUCH-GATE` would end this run at exit 2, and `--version` is read before it is used."""
    result = run("evaluate_gate.py", "--gate", "NO-SUCH-GATE", "--version")

    assert result.returncode == 0 and result.stdout == line_for("evaluate_gate.py")


@pytest.mark.parametrize("script, argv", [
    ("validate_wbs.py", ("--json",)),
    ("audit.py", ("--json",)),
    ("select_work.py", ()),
    ("evaluate_gate.py", ("--gate", "GATE-LIFECYCLE_OBJECTIVES")),
], ids=lambda value: value if isinstance(value, str) else "")
def test_the_flag_writes_no_verdict_file(project, tmp_path, script, argv):
    out = tmp_path / "verdict.json"
    before = snapshot(project.root)

    result = run(script, "--root", str(project.root), *argv, "--out", str(out), "--version")

    assert result.returncode == 0 and result.stdout == line_for(script)
    assert not out.exists(), "a version request is not a run, and it leaves no verdict"
    assert snapshot(project.root) == before


@pytest.mark.parametrize("script", ["derive_edges.py", "render_views.py"])
def test_the_flag_writes_nothing_when_write_is_also_given(project, script):
    """`--write` regenerates files. `--version` ends the run before that."""
    (project.root / ".specify" / "wbs" / "wbs.md").write_text("stale\n")
    (project.root / ".specify" / "traceability" / "derived.yaml").write_text("stale\n")
    before = snapshot(project.root)

    result = run(script, "--root", str(project.root), "--write", "--version")

    assert result.returncode == 0 and result.stdout == line_for(script)
    assert snapshot(project.root) == before


def test_the_scaffold_creates_nothing_when_asked_for_its_version(tmp_path):
    result = run("init_openup.py", "--root", str(tmp_path), "--program", "X", "--version")

    assert result.returncode == 0 and result.stdout == line_for("init_openup.py")
    assert list(tmp_path.iterdir()) == []


def test_the_override_command_records_nothing_when_asked_for_its_version(tmp_path):
    out = tmp_path / "override.json"

    result = run("record_override.py", "--gate", "GATE-X", "--verdict", "v.json",
                 "--run-id", "r", "--out", str(out), "--version")

    assert result.returncode == 0 and result.stdout == line_for("record_override.py")
    assert not out.exists()


# --------------------------------------------------------------------------
# It answers when PyYAML is missing
# --------------------------------------------------------------------------


@pytest.fixture
def without_pyyaml(tmp_path) -> dict:
    """An environment in which `import yaml` fails, as it does on a machine that lacks it."""
    blocked = tmp_path / "blocked"
    blocked.mkdir()
    (blocked / "yaml.py").write_text('raise ImportError("blocked for test")\n')
    return {**os.environ, "PYTHONPATH": str(blocked)}


@pytest.mark.parametrize("script", COMMANDS)
def test_every_command_answers_when_pyyaml_is_missing(script, without_pyyaml):
    """A person with a broken install asks which version it is, and has to get an answer."""
    result = run(script, "--version", env=without_pyyaml)

    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout == line_for(script)
    assert result.stderr == ""


def test_a_command_still_refuses_to_run_without_pyyaml(without_pyyaml, tmp_path):
    """The flag is the one thing that is answered. A run is still exit 2, as it always was."""
    result = run("audit.py", "--root", str(tmp_path), env=without_pyyaml)

    assert result.returncode == 2 and "PyYAML is required" in result.stderr
