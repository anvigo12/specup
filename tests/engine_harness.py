"""Helpers for the tests that run a workflow under the real Spec Kit engine.

The four shipped workflows contain agent steps, so none of them can run unattended. These
helpers build a stand-in workflow, `openup-mini`, from the gate block of a shipped workflow, so
the block under test is the shipped text and not a copy that can drift. The stand-in keeps the
three steps that enforce a gate, and ends with one shell step that proves the run went on:

    evaluate-gate       runs the gate and writes its verdict
    halt-if-unevaluable branches on exit code 2
    enforce-gate        branches on exit code 1
    advance-phase       `echo ADVANCED`, reached only when nothing stopped the run

Each scenario gets a fresh project: `specify init`, then the good fixture, then the extension
installed the way Spec Kit installs it, with the fixture's own configuration kept.

Nothing here skips on its own. The test module decides, with `ENGINE_AVAILABLE`, because a
skip has to be visible in the report of the module that owns the test.
"""

from __future__ import annotations

import functools
import importlib.util
import json
import os
import pathlib
import pty
import re
import select
import shutil
import subprocess
import sys
import time
from typing import Any, NamedTuple

import yaml
from good_repository import make_repository

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
GOOD_FIXTURE = REPO_ROOT / "tests" / "fixtures" / "good"
EXTENSION_SOURCE = REPO_ROOT / "extensions" / "openup"
SOURCE_WORKFLOW = REPO_ROOT / "workflows" / "openup-inception" / "workflow.yml"

ENGINE_AVAILABLE = importlib.util.find_spec("specify_cli") is not None

# The console script is a one-line wrapper around this function. Calling it through the
# interpreter that runs the tests means the engine under test is the one that is installed
# next to the tests, whatever `specify` happens to be on the PATH.
ENGINE_COMMAND = [sys.executable, "-c", "import sys; from specify_cli import main; sys.exit(main())"]

WORKFLOW_ID = "openup-mini"
GATE = "GATE-LIFECYCLE_ARCHITECTURE"
GATE_STEPS = ("evaluate-gate", "halt-if-unevaluable", "enforce-gate")
VERDICT_FILE = ".specify/evidence/gates/lifecycle-objectives.json"
CONFIG_FILE = ".specify/extensions/openup/openup-config.yml"

# A step the run reached, and what it did. `state.json` keeps these in the order they ran.
RUN_TIMEOUT = 300


class EngineRun(NamedTuple):
    process: subprocess.CompletedProcess
    run_id: str | None
    state: dict[str, Any]

    @property
    def status(self) -> str | None:
        return self.state.get("status")

    @property
    def steps(self) -> dict[str, dict[str, Any]]:
        return self.state.get("step_results", {})

    def exit_code(self, step_id: str) -> int | None:
        return self.steps.get(step_id, {}).get("output", {}).get("exit_code")

    def stdout(self, step_id: str) -> str:
        return self.steps.get(step_id, {}).get("output", {}).get("stdout", "")


@functools.cache
def uv_cache() -> str:
    """The directory where uv keeps packages on this machine. The launcher needs uv to be there."""
    return subprocess.run(["uv", "cache", "dir"], check=True, capture_output=True,
                          text=True).stdout.strip()


def engine_env(home: pathlib.Path) -> dict[str, str]:
    """An environment the engine can run in without reading the developer's own settings.

    The interpreter's directory comes first on the PATH, so the `python3` in a shell step is
    the one that has the validators' dependencies, and `HOME` points at an empty directory, so
    a catalogue the developer added does not change what a test sees. uv keeps its own cache:
    an empty one would make each test download the packages again.
    """
    home.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    env["UV_CACHE_DIR"] = uv_cache()
    env["PATH"] = str(pathlib.Path(sys.executable).parent) + os.pathsep + env.get("PATH", "")
    env["HOME"] = str(home)
    return env


def specify(project: pathlib.Path, *argv: str) -> subprocess.CompletedProcess:
    """Run one Spec Kit command in a project. Standard input is closed: nothing may prompt."""
    return subprocess.run(
        [*ENGINE_COMMAND, *argv], cwd=project, env=engine_env(project.parent / "home"),
        capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=RUN_TIMEOUT,
    )


def standin_workflow(destination: pathlib.Path) -> pathlib.Path:
    """Write `openup-mini` into a directory, built from the shipped Inception workflow."""
    source = yaml.safe_load(SOURCE_WORKFLOW.read_text())
    steps = [step for step in source["steps"] if step["id"] in GATE_STEPS]
    assert [step["id"] for step in steps] == list(GATE_STEPS), (
        "the shipped workflow no longer has the three gate steps the stand-in is built from"
    )
    # The fixture passes this gate and the Inception gate is not the one the fixture was
    # built for. Only the gate id changes. Every `run:` string is the shipped text.
    steps = yaml.safe_load(yaml.safe_dump(steps).replace("GATE-LIFECYCLE_OBJECTIVES", GATE))
    steps.append({"id": "advance-phase", "type": "shell", "run": "echo ADVANCED"})

    document = {
        "schema_version": source["schema_version"],
        "workflow": {**source["workflow"], "id": WORKFLOW_ID, "name": "OpenUP mini"},
        "requires": source["requires"],
        "steps": steps,
    }
    destination.mkdir(parents=True, exist_ok=True)
    (destination / "workflow.yml").write_text(yaml.safe_dump(document, sort_keys=False))
    return destination


def engine_project(base: pathlib.Path) -> pathlib.Path:
    """Build a project the engine can run `openup-mini` in, with the good fixture inside it."""
    project = base / "project"
    project.mkdir(parents=True)

    initialised = specify(project, "init", "--here", "--integration", "claude",
                          "--ignore-agent-tools")
    assert initialised.returncode == 0, initialised.stdout + initialised.stderr

    shutil.copytree(GOOD_FIXTURE, project, dirs_exist_ok=True)

    # The extension goes in whole, and the fixture's own configuration goes back over it,
    # because the fixture's thresholds and gates are what its good verdicts were computed with.
    config = (project / CONFIG_FILE).read_bytes()
    installed = project / ".specify" / "extensions" / "openup"
    shutil.rmtree(installed)
    shutil.copytree(EXTENSION_SOURCE, installed, ignore=shutil.ignore_patterns("__pycache__"))
    (project / CONFIG_FILE).write_bytes(config)

    added = specify(project, "workflow", "add", str(standin_workflow(base / "workflow")))
    assert added.returncode == 0, added.stdout + added.stderr

    # The gate reads evidence that names a commit of this project's history, so the project is a
    # repository, and its records name the commit before the one that holds them.
    return make_repository(project)


def add_overlay(project: pathlib.Path, edits: list[dict[str, Any]], overlay_id: str = "quiet-tidy",
                workflow_id: str = WORKFLOW_ID) -> pathlib.Path:
    """Add an overlay to an installed workflow with `specify workflow overlay add`.

    The command is Spec Kit's own, so what lands on disk is what a project would really have.
    Returns the path of the installed overlay file, relative to nothing: it is where Spec Kit put it.
    """
    source = project.parent / "overlay-source" / f"{overlay_id}.yml"
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_text(yaml.safe_dump({"id": overlay_id, "extends": workflow_id, "edits": edits},
                                     sort_keys=False))
    added = specify(project, "workflow", "overlay", "add", str(source))
    assert added.returncode == 0, added.stdout + added.stderr
    installed = project / ".specify" / "workflows" / "overlays" / workflow_id / f"{overlay_id}.yml"
    assert installed.is_file(), f"the overlay is not where the validator looks: {installed}"
    return installed


def read_state(project: pathlib.Path, run_id: str) -> dict[str, Any]:
    """The engine's own record of a run: its status, and the result of every step it reached."""
    state_file = project / ".specify" / "workflows" / "runs" / run_id / "state.json"
    return json.loads(state_file.read_text())


def run_workflow(project: pathlib.Path, workflow_id: str = WORKFLOW_ID) -> EngineRun:
    """Run a workflow to its end, or to the point where it pauses, and read its recorded state."""
    process = specify(project, "workflow", "run", workflow_id)
    found = re.search(r"Run ID:\s*(\S+)", process.stdout)
    run_id = found.group(1) if found else None
    return EngineRun(process, run_id, read_state(project, run_id) if run_id else {})


def resume_with_answer(project: pathlib.Path, run_id: str, answer: str,
                       timeout: float = RUN_TIMEOUT) -> EngineRun:
    """Resume a paused run and answer the gate it is paused at.

    The engine asks a person only on a terminal, so the command runs on a pseudo-terminal and
    the answer is typed into it. This is what a person at a keyboard does, and it is the only
    way to take the `override` branch of a gate under test.
    """
    master, slave = pty.openpty()
    process = subprocess.Popen(
        [*ENGINE_COMMAND, "workflow", "resume", run_id], cwd=project,
        env=engine_env(project.parent / "home"), stdin=slave, stdout=slave, stderr=slave,
        close_fds=True,
    )
    os.close(slave)
    output = bytearray()
    try:
        os.write(master, f"{answer}\n".encode())
        deadline = time.monotonic() + timeout
        while True:
            if time.monotonic() > deadline:
                process.kill()
                raise TimeoutError(f"resuming {run_id} did not finish in {timeout} seconds")
            ready, _, _ = select.select([master], [], [], 0.2)
            if ready:
                try:
                    chunk = os.read(master, 4096)
                except OSError:  # the child closed its end, which is how the run ends
                    break
                if not chunk:
                    break
                output += chunk
            elif process.poll() is not None:
                break
    finally:
        os.close(master)
        process.wait()
    completed = subprocess.CompletedProcess(process.args, process.returncode,
                                            output.decode(errors="replace"), "")
    return EngineRun(completed, run_id, read_state(project, run_id))


def edit_yaml(path: pathlib.Path, change) -> None:
    """Load a YAML file, apply `change` to the parsed document, and write it back."""
    document = yaml.safe_load(path.read_text())
    change(document)
    path.write_text(yaml.safe_dump(document, sort_keys=False))


def remove_every_high_risk_mitigation(project: pathlib.Path, threshold: float = 0.40) -> None:
    """Break the good fixture so that its gate fails for one reason a person can read."""
    def change(document: dict) -> None:
        for risk in document["risks"]:
            if risk["probability"] * risk["impact"] >= threshold:
                risk["mitigation"] = []

    edit_yaml(project / ".specify/risks/risk-register.yaml", change)
