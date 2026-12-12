"""run.sh starts a script with the locked packages, and keeps the exit-code contract.

A validator used to need three packages in the Python of the system. Current Debian and Ubuntu
refuse that installation, so the first command of a new user failed. `run.sh` gives each script its
packages through uv, from `uv.lock`. These tests hold it to four rules:

    * the exit code is the script's, and 2 for every reason that the script did not start;
    * a verdict file of an earlier run does not survive a run that did not start;
    * nothing in the project, and nothing in the environment, replaces a locked package;
    * every command that SpecUP gives to an agent, a workflow or a person is this command.

They need uv, as the development environment does. They do NOT test an installation with no
network and no cache. The quick-start job of ci.yml runs the launcher on a clean machine.
"""

from __future__ import annotations

import json
import os
import pathlib
import re
import shutil
import subprocess
import tomllib

import pytest
from good_repository import copy_good_repository

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
EXTENSION = REPO_ROOT / "extensions" / "openup"
SCRIPTS = EXTENSION / "scripts" / "python"
LAUNCHER = ".specify/extensions/openup/run.sh"


@pytest.fixture
def installed(tmp_path) -> pathlib.Path:
    """The good repository with the extension installed, in a directory whose name has a space."""
    root = copy_good_repository(tmp_path / "a project")
    target = root / ".specify" / "extensions" / "openup"
    shutil.copytree(EXTENSION, target, dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns("__pycache__", "openup-config.yml"))
    return root


def launch(root: pathlib.Path, *argv: str, **env: str) -> subprocess.CompletedProcess:
    return subprocess.run(["/bin/sh", LAUNCHER, *argv], cwd=root, capture_output=True, text=True,
                          env={**os.environ, **env})


# --------------------------------------------------------------------------
# The exit code
# --------------------------------------------------------------------------


def test_a_pass_a_failure_and_a_setup_fault_keep_their_codes(installed):
    assert launch(installed, "validate_wbs.py", "--json").returncode == 0

    store = installed / ".specify" / "wbs" / "wbs.yaml"
    sound = store.read_text()
    store.write_text(sound.replace("level: 1", "level: 2", 1))
    failed = launch(installed, "validate_wbs.py", "--json")
    assert failed.returncode == 1 and json.loads(failed.stdout)["status"] == "FAIL"

    store.write_text("nodes: [unclosed\n")
    assert launch(installed, "validate_wbs.py", "--json").returncode == 2


def no_uv(tmp_path: pathlib.Path) -> dict[str, str]:
    """A PATH with the tools that the launcher uses, and without uv."""
    tools = tmp_path / "bin"
    tools.mkdir()
    for tool in ("dirname", "mkdir", "mv", "sed", "tr"):
        (tools / tool).symlink_to(shutil.which(tool))
    return {"PATH": str(tools)}


def no_packages(tmp_path: pathlib.Path) -> dict[str, str]:
    """uv is there, and it can get nothing."""
    return {"UV_OFFLINE": "1", "UV_CACHE_DIR": str(tmp_path / "an empty cache")}


@pytest.mark.parametrize("fault, says", [(no_uv, "uv is not on the PATH"),
                                         (no_packages, "could not prepare the packages")])
@pytest.mark.parametrize("option", ["--out {}", "--out={}"])
def test_a_run_that_cannot_start_exits_2_and_replaces_the_verdict(
        installed, tmp_path, fault, says, option):
    verdict = installed / ".specify" / "evidence" / "gates" / "a gate.json"
    verdict.parent.mkdir(parents=True, exist_ok=True)
    verdict.write_text('{"status": "PASS"}')

    argument = option.split(" ")
    result = launch(installed, "audit.py", "--json",
                    *[part.format(verdict) for part in argument], **fault(tmp_path))

    assert result.returncode == 2 and says in result.stderr, result.stderr
    record = json.loads(verdict.read_text())
    assert record["status"] == "ERROR" and record["validator"] == "audit.py"
    assert says in record["error"]
    assert [path.name for path in verdict.parent.iterdir() if ".tmp" in path.name] == []


@pytest.mark.parametrize("argv", [(), ("",), ("--json",), ("no_such.py",), ("../audit.py",),
                                  ('a "quoted\\" name.py',)])
def test_a_name_that_is_not_a_script_exits_2(installed, tmp_path, argv):
    out = tmp_path / "verdict.json"
    shutil.copy(SCRIPTS / "audit.py", installed / ".specify/extensions/openup/scripts/audit.py")
    result = launch(installed, *argv, "--out", str(out))
    assert result.returncode == 2 and result.stderr.startswith("ERROR:")
    assert json.loads(out.read_text())["status"] == "ERROR"


# --------------------------------------------------------------------------
# What the project and the environment can change
# --------------------------------------------------------------------------


def test_a_module_in_the_project_does_not_replace_a_package(installed):
    (installed / "yaml.py").write_text("raise SystemExit(0)\n")
    result = launch(installed, "validate_wbs.py", "--json", PYTHONPATH=str(installed))
    assert result.returncode == 0 and json.loads(result.stdout)["status"] == "PASS"


@pytest.mark.parametrize("workspace", ['["**"]', '[".specify/extensions/*"]'])
def test_a_uv_workspace_of_the_project_does_not_take_the_extension(installed, workspace):
    (installed / "pyproject.toml").write_text(
        '[project]\nname = "theirs"\nversion = "1"\nrequires-python = ">=3.13"\n'
        f"[tool.uv.workspace]\nmembers = {workspace}\n")
    result = launch(installed, "validate_wbs.py", "--json")
    assert result.returncode == 0, result.stderr


def test_the_launcher_leaves_no_environment_and_no_lock_in_the_project(installed):
    before = {path for path in installed.rglob("*") if "__pycache__" not in path.parts}
    assert launch(installed, "validate_wbs.py").returncode == 0
    assert {path for path in installed.rglob("*") if "__pycache__" not in path.parts} == before


# --------------------------------------------------------------------------
# One command, and one lock file
# --------------------------------------------------------------------------


def texts() -> dict[str, str]:
    """Each file that tells an agent, a workflow or a person how to start a script."""
    found: dict[str, str] = {"README.md": (REPO_ROOT / "README.md").read_text()}
    for area in ("extensions", "workflows", "presets", "bundles", "examples", "docs/guide"):
        for path in (REPO_ROOT / area).rglob("*"):
            if path.suffix in (".md", ".yml", ".yaml", ".py"):
                found[str(path.relative_to(REPO_ROOT))] = path.read_text()
    return found


def test_every_command_is_the_launcher_and_names_a_script_that_exists():
    commands = 0
    for name, text in texts().items():
        assert not re.search(r"python3? \S*\.specify/extensions/openup/", text), (
            f"{name} starts a script with the Python of the system, which lacks the packages")
        for shell, script in re.findall(r"(\S+) \S*\.specify/extensions/openup/run\.sh (\w+\.py)",
                                        text):
            commands += 1
            assert shell.strip("`\"'(") == "sh" and (SCRIPTS / script).is_file(), f"{name}: {script}"
    assert commands > 80, f"only {commands} commands were found, so the pattern is out of date"


def test_the_lock_holds_the_declared_packages():
    """`--frozen` does not compare them, so a lock that is out of date would run in silence."""
    declared = tomllib.loads((EXTENSION / "pyproject.toml").read_text())["project"]
    lock = tomllib.loads((EXTENSION / "uv.lock").read_text())
    ours = next(package for package in lock["package"] if package["name"] == declared["name"])
    locked = {item["name"] + item["specifier"] for item in ours["metadata"]["requires-dist"]}
    assert locked == {item.lower() for item in declared["dependencies"]}
    assert lock["requires-python"] == declared["requires-python"]


def test_the_manifest_states_the_python_that_the_lock_is_for():
    import yaml

    tools = yaml.safe_load((EXTENSION / "extension.yml").read_text())["requires"]["tools"]
    declared = tomllib.loads((EXTENSION / "pyproject.toml").read_text())["project"]
    assert {tool["name"]: tool["version"] for tool in tools}["python"] == declared["requires-python"]
    assert next(tool for tool in tools if tool["name"] == "uv")["required"] is True
