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
    for tool in ("cat", "dirname", "mkdir", "mv", "rm", "sed", "tr"):
        (tools / tool).symlink_to(shutil.which(tool))
    return {"PATH": str(tools)}


def no_packages(tmp_path: pathlib.Path) -> dict[str, str]:
    """uv is there, and it can get nothing."""
    return {"UV_OFFLINE": "1", "UV_CACHE_DIR": str(tmp_path / "an empty cache")}


def no_cache(tmp_path: pathlib.Path) -> dict[str, str]:
    """The user told uv to keep nothing, so the packages are gone when the script starts."""
    settings = tmp_path / "settings" / "uv"
    settings.mkdir(parents=True)
    (settings / "uv.toml").write_text("no-cache = true\n")
    return {"XDG_CONFIG_HOME": str(settings.parent)}


def another_uv(tmp_path: pathlib.Path, version: str) -> dict[str, str]:
    """A uv that gives another version, and is the real one for all other arguments."""
    tools = tmp_path / "another"
    tools.mkdir()
    (tools / "uv").write_text(f'#!/bin/sh\n[ "$*" = --version ] && echo "uv {version} (abc 2025-01-01)"'
                              f' && exit\nexec "{shutil.which("uv")}" "$@"\n')
    (tools / "uv").chmod(0o755)
    return {"PATH": f"{tools}{os.pathsep}{os.environ['PATH']}"}


def old_uv(tmp_path: pathlib.Path) -> dict[str, str]:
    return another_uv(tmp_path, "0.5.24")


@pytest.mark.parametrize("fault, says", [(no_uv, "uv is not on the PATH"),
                                         (no_packages, "could not prepare the packages"),
                                         (no_cache, "could not prepare the packages"),
                                         (old_uv, "needs uv 0.5.25 or later")])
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


@pytest.mark.parametrize("version, starts", [
    ("0.4.30", False), ("0.5.0", False), ("0.5.9", False), ("0.5.19", False), ("0.5.25", True),
    ("0.5.31", True), ("0.6.0", True), ("0.10.12", True), ("0.50.1", True), ("1.0.0", True),
    ("0.5.24+3", False), ("0.5.9+12", False), ("0.5.25+1", True)])
def test_the_launcher_knows_which_uv_keeps_the_code_of_a_killed_script(
        installed, tmp_path, version, starts):
    result = launch(installed, "validate_wbs.py", **another_uv(tmp_path, version))
    assert result.returncode == (0 if starts else 2), result.stderr


def test_the_manifests_and_the_documents_give_the_uv_that_the_launcher_needs():
    launcher = (EXTENSION / "run.sh").read_text()
    floor = re.search(r"needs uv (\S+) or later", launcher)[1]
    release_notes = REPO_ROOT / "docs" / "runbooks" / "release-notes-0.1.3.md"
    stated = {name: set(re.findall(r"\buv(?:`\]\(\S+\))?\s*(?:>=|≥)\s*(\d[\d.]*\d)", text))
              for name, text in {**texts(), "notes": release_notes.read_text()}.items()}
    assert {value for values in stated.values() for value in values} == {floor}
    assert {"bundles/specup/bundle.yml", "docs/guide/new-project.md",
            "docs/guide/using-specup.md"} <= {name for name, values in stated.items() if values}


@pytest.mark.parametrize("name", ["SIGKILL", "SIGTERM"])
def test_a_script_that_a_signal_ends_gives_no_verdict_code(installed, name):
    script = installed / ".specify/extensions/openup/scripts/python/killed.py"
    script.write_text(f"import os, signal\n\nif __name__ == \"__main__\":\n"
                      f"    os.kill(os.getpid(), signal.{name})\n")
    assert launch(installed, "killed.py").returncode not in (0, 1)


@pytest.mark.parametrize("variable", ["UV_NO_SYNC", "UV_NO_PROJECT", "UV_LOCKED"])
def test_a_uv_variable_of_the_user_does_not_stop_the_launcher(installed, variable):
    result = launch(installed, "validate_wbs.py", "--json", **{variable: "1"})
    assert result.returncode == 0 and json.loads(result.stdout)["status"] == "PASS", result.stderr


def test_a_script_that_does_not_finish_leaves_no_old_verdict(installed):
    verdict = installed / "verdict.json"
    verdict.write_text('{"status": "PASS"}')
    script = installed / ".specify/extensions/openup/scripts/python/killed.py"
    script.write_text('import os, signal\n\nif __name__ == "__main__":\n'
                      '    os.kill(os.getpid(), signal.SIGKILL)\n')
    assert launch(installed, "killed.py", "--out", str(verdict)).returncode not in (0, 1)
    assert json.loads(verdict.read_text())["status"] == "ERROR"


def test_a_package_that_the_cache_loses_before_the_start_leaves_no_old_verdict(installed, tmp_path):
    """uv exits 1 then, as a gate that failed. The record makes record_override.py refuse it."""
    tools = tmp_path / "losing"
    tools.mkdir()
    (tools / "uv").write_text(
        '#!/bin/sh\ncase "$*" in *scripts/python/*) echo "Failed to download pyyaml" >&2; exit 1 ;; esac\n'
        f'exec "{shutil.which("uv")}" "$@"\n')
    (tools / "uv").chmod(0o755)
    verdict = installed / "verdict.json"
    verdict.write_text('{"status": "PASS"}')

    result = launch(installed, "validate_wbs.py", "--out", str(verdict),
                    PATH=f"{tools}{os.pathsep}{os.environ['PATH']}")

    assert result.returncode == 1 and json.loads(verdict.read_text())["status"] == "ERROR"


def test_a_container_that_turns_the_uv_cache_off_can_run_a_script(installed):
    result = launch(installed, "validate_wbs.py", "--json", UV_NO_CACHE="1")
    assert result.returncode == 0 and json.loads(result.stdout)["status"] == "PASS", result.stderr


def test_a_refusal_writes_out_where_a_script_would(installed, tmp_path):
    """A link stays a link, a name can start with a dash, and a directory is not a file."""
    stale = '{"status": "PASS"}'
    real, link, dash = (installed / name for name in ("real.json", "link.json", "-x.json"))
    real.write_text(stale)
    link.symlink_to(real.name)
    dash.write_text(stale)
    (installed / "directory").mkdir()
    environment = no_uv(tmp_path)

    for out in ("link.json", "-x.json"):
        assert launch(installed, "audit.py", f"--out={out}", **environment).returncode == 2
    assert link.is_symlink()
    assert [json.loads(path.read_text())["status"] for path in (real, dash)] == ["ERROR", "ERROR"]

    refused = launch(installed, "audit.py", "--out", "directory", **environment)
    assert refused.returncode == 2 and "could not write the verdict" in refused.stderr
    assert list((installed / "directory").iterdir()) == []


@pytest.mark.parametrize("argv", [(), ("",), ("--json",), ("no_such.py",), ("../audit.py",),
                                  ("openup_model.py",), ("AGENTS.md",),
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


def test_no_python_variable_of_the_user_reaches_a_step_of_the_launcher(installed):
    (installed / "sitecustomize.py").write_text("print('not from the lock')\n")
    result = launch(installed, "validate_wbs.py", "--json", PYTHONPATH=str(installed))
    assert json.loads(result.stdout)["status"] == "PASS"
    assert launch(installed, "validate_wbs.py", PYTHONHOME="/no/such/python").returncode == 0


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
    found: dict[str, str] = {name: (REPO_ROOT / name).read_text()
                             for name in ("README.md", "AGENTS.md", "Taskfile.yaml",
                                          ".github/scripts/quick_start.sh")}
    for area in ("extensions", "workflows", "presets", "bundles", "examples", "docs/guide",
                 ".specify"):
        for path in (REPO_ROOT / area).rglob("*"):
            if path.suffix in (".md", ".yml", ".yaml", ".py"):
                found[str(path.relative_to(REPO_ROOT))] = path.read_text()
    return found


def test_every_command_is_the_launcher_and_names_a_script_that_exists():
    commands = 0
    for name, text in texts().items():
        assert not re.search(r"python3? \S*extensions/openup/scripts/", text), (
            f"{name} starts a script with the Python of the system, which lacks the packages")
        named = {script for script in re.findall(r"\bpython3? (?:\S*/)?(\w+\.py)\b", text)
                 if (SCRIPTS / script).is_file()}
        assert not named, f"{name} starts {named} with the Python of the system"
        assert not re.search(r"uv run (?!--frozen )\S*install\.py", text), (
            f"{name} lets a uv.toml or a uv variable replace the lock of install.py")
        for shell, script in re.findall(r"(\S+) (?:\S*/)?extensions/openup/run\.sh (\w+\.py)", text):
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


def test_the_installer_has_a_lock_for_the_packages_that_it_declares():
    """With no lock, the `uv.toml` of the project where a person starts it selects the package."""
    installer = REPO_ROOT / "bundles" / "specup" / "install.py"
    block = re.search(r"^# /// script\n(.*?)^# ///$", installer.read_text(), re.M | re.S)[1]
    declared = tomllib.loads(re.sub(r"^# ?", "", block, flags=re.M))
    lock = tomllib.loads(installer.with_name("install.py.lock").read_text())
    locked = {item["name"] + item["specifier"] for item in lock["manifest"]["requirements"]}
    assert locked == {item.lower() for item in declared["dependencies"]}
    assert lock["requires-python"] == declared["requires-python"]


def test_the_manifest_states_the_python_that_the_lock_is_for():
    import yaml

    tools = yaml.safe_load((EXTENSION / "extension.yml").read_text())["requires"]["tools"]
    declared = tomllib.loads((EXTENSION / "pyproject.toml").read_text())["project"]
    assert {tool["name"]: tool["version"] for tool in tools}["python"] == declared["requires-python"]
    uv = next(tool for tool in tools if tool["name"] == "uv")
    floor = re.search(r"needs uv (\S+) or later", (EXTENSION / "run.sh").read_text())[1]
    assert uv["required"] is True and uv["version"] == f">={floor}"
