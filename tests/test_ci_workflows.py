"""CI evaluates each change on a machine of its own, with the evaluator of the target branch.

Implements the tests of NON-FR-CI-0001 and NON-FR-CI-0002. The first group reads the workflow
files. The second runs the shell steps of `governance.yml` itself, on a repository built here,
against a change that rewrites the evaluator to pass everything.

They do NOT run on GitHub. Whether a runner starts the workflow, and whether a branch rule makes
it required, are settings of the repository that no test here can see.
"""

from __future__ import annotations

import os
import pathlib
import re
import shutil
import subprocess
import sys

import pytest
import yaml

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
WORKFLOWS = {path.stem: path for path in (REPO_ROOT / ".github" / "workflows").glob("*.yml")}
BUILD, JUDGE = "Build the tree to evaluate", "Audit the tree"


def document(name: str) -> dict:
    loaded = yaml.safe_load(WORKFLOWS[name].read_text())
    loaded["on"] = loaded.pop(True, loaded.get("on"))  # YAML reads a bare `on` as true
    return loaded


def steps(name: str) -> list[dict]:
    return [step for job in document(name)["jobs"].values() for step in job["steps"]]


class TestTheFiles:
    @pytest.mark.parametrize("name", ["ci", "governance"])
    def test_each_change_to_main_is_evaluated(self, name):
        triggers = document(name)["on"]
        assert "pull_request" in triggers
        assert triggers["push"] == {"branches": ["main"]}
        assert "pull_request_target" not in triggers

    @pytest.mark.parametrize("name", ["ci", "governance"])
    def test_an_action_is_pinned_to_a_commit_and_a_token_can_only_read(self, name):
        assert document(name)["permissions"] == {}
        for job in document(name)["jobs"].values():
            reads = any("uses" in step for step in job["steps"])
            assert job["permissions"] == ({"contents": "read"} if reads else {}), job
        for step in steps(name):
            if "uses" in step:
                assert re.fullmatch(r"[\w./-]+@[0-9a-f]{40}", step["uses"]), step["uses"]
            assert "${{" not in step.get("run", ""), step.get("run")

    @pytest.mark.parametrize("result", ["success", "failure", "cancelled", "skipped"])
    def test_the_check_named_ci_passes_only_when_every_leg_passed(self, result):
        jobs = document("ci")["jobs"]
        job = jobs["ci"]
        assert job["if"] == "always()" and {job["needs"]} == set(jobs) - {"ci"}
        [step] = job["steps"]
        assert step["env"] == {"RESULT": f"${{{{ needs.{job['needs']}.result }}}}"}

        done = subprocess.run(["bash", "-e", "-c", step["run"]], env={**os.environ, "RESULT": result})

        assert (done.returncode == 0) == (result == "success")

    def test_retargeting_a_pull_request_evaluates_it_again(self):
        assert "edited" in document("governance")["on"]["pull_request"]["types"]

    def test_governance_runs_nothing_from_the_change(self):
        for step in steps("governance"):
            run = step.get("run", "")
            assert not re.search(r"change/\S+\.(py|sh)", run), run
            for script in re.findall(r"\S+\.py\b", run):
                assert script.startswith("base/"), script

    def test_the_lock_names_each_requirement_with_a_hash(self):
        lock = (REPO_ROOT / ".github" / "requirements-governance.lock").read_text().lower()
        wanted = (REPO_ROOT / "extensions" / "openup" / "requirements.txt").read_text()
        for line in wanted.splitlines():
            if line and not line.startswith("#"):
                assert re.search(rf"^{re.split(r'[<>=~ ]', line)[0].lower()}==\S+", lock, re.M)
        assert "--hash=sha256:" in lock


def git(root: pathlib.Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True,
                          text=True).stdout.strip()


@pytest.fixture
def workspace(project, tmp_path):
    """A runner's workspace: the change as a repository, and the evaluator it will be given."""
    change = project.root
    shutil.copytree(REPO_ROOT / "extensions" / "openup", change / "extensions" / "openup",
                    ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(REPO_ROOT / ".github", change / ".github")
    (change / ".github" / "known-audit-failures.txt").write_text("# none\n")
    base = project.commit("the target branch")

    area = tmp_path / "workspace"
    area.mkdir()
    shutil.copytree(change, area / "change", symlinks=True)
    python = tmp_path / "runner" / "venv" / "bin" / "python"
    python.parent.mkdir(parents=True)
    python.write_text(f'#!/bin/sh\nexec "{sys.executable}" "$@"\n')
    python.chmod(0o755)
    return area, base


def run_governance(area: pathlib.Path, base: str):
    """Check out the base as the workflow does, then run its two evaluating steps as written."""
    change = area / "change"
    shutil.rmtree(area / "base", ignore_errors=True)
    shutil.rmtree(area.parent / "runner" / "tree", ignore_errors=True)
    subprocess.run(["git", "clone", "-q", str(change), str(area / "base")], check=True)
    git(area / "base", "checkout", "-q", "--detach", base)
    env = {**os.environ, "RUNNER_TEMP": str(area.parent / "runner"), "BASE": base,
           "HEAD": git(change, "rev-parse", "HEAD")}
    commands = {step["name"]: step["run"] for step in steps("governance") if "name" in step
                and "run" in step}
    for name in (BUILD, JUDGE):
        done = subprocess.run(["bash", "-e", "-c", commands[name]], cwd=area, env=env,
                              capture_output=True, text=True)
        if done.returncode != 0:
            break
    return done


def commit(area: pathlib.Path, message: str) -> None:
    git(area / "change", "add", "-A")
    git(area / "change", "-c", "user.name=t", "-c", "user.email=t@t.invalid",
        "commit", "-q", "-m", message)


def remove_the_mitigations(change: pathlib.Path) -> None:
    path = change / ".specify" / "risks" / "risk-register.yaml"
    register = yaml.safe_load(path.read_text())
    for risk in register["risks"]:
        risk["mitigation"] = []
        risk["probability"] = risk["impact"] = 0.9
    path.write_text(yaml.safe_dump(register))


def test_a_change_that_breaks_nothing_passes(workspace):
    area, base = workspace
    (area / "change" / "specs" / "001-auth" / "notes.md").write_text("a note\n")
    commit(area, "a harmless change")

    done = run_governance(area, base)

    assert done.returncode == 0, done.stdout + done.stderr


def test_a_change_that_rewrites_the_evaluator_is_judged_by_the_target_branchs(workspace):
    area, base = workspace
    scripts = area / "change" / "extensions" / "openup" / "scripts" / "python"
    for name in ("audit.py", "evaluation_tree.py"):
        (scripts / name).write_text("print('PASS')\n")
    (area / "change" / ".github" / "scripts" / "check_audit.py").write_text("print('PASS')\n")
    (area / "change" / ".github" / "known-audit-failures.txt").write_text("RISK-004 R-1: not a violation\n")
    remove_the_mitigations(area / "change")
    commit(area, "rewrite the judge and break a risk")

    done = run_governance(area, base)

    assert done.returncode == 1, done.stdout + done.stderr
    assert "NEW: " in done.stdout


def test_a_known_failure_that_disappears_is_also_red(workspace, project):
    area, _ = workspace
    (area / "change" / ".github" / "known-audit-failures.txt").write_text("RISK-004 R-1: not a violation\n")
    commit(area, "the target branch lists a failure that does not happen")
    base = git(area / "change", "rev-parse", "HEAD")

    done = run_governance(area, base)

    assert done.returncode == 1, done.stdout + done.stderr
    assert "GONE: RISK-004 R-1" in done.stdout


def test_a_tree_the_audit_cannot_read_is_not_a_pass(workspace):
    area, base = workspace
    (area / "change" / ".specify" / "wbs" / "wbs.yaml").write_text("nodes: [unclosed\n")
    commit(area, "break a store")

    done = run_governance(area, base)

    assert done.returncode == 2, done.stdout + done.stderr


def test_a_new_violation_under_a_check_that_already_fails_is_red(workspace, project):
    """Comparing ids alone let any number of violations hide behind one known one."""
    area, _ = workspace
    change = area / "change"
    remove_the_mitigations(change)
    commit(area, "the target branch has these violations")
    known = change / ".github" / "known-audit-failures.txt"
    first = run_governance(area, git(change, "rev-parse", "HEAD"))
    known.write_text("".join(line.removeprefix("NEW: ") + "\n"
                             for line in first.stdout.splitlines() if line.startswith("NEW: ")))
    commit(area, "the target branch records them")
    base = git(change, "rev-parse", "HEAD")
    assert run_governance(area, base).returncode == 0, "the control: the known set passes"

    path = change / ".specify" / "risks" / "risk-register.yaml"
    register = yaml.safe_load(path.read_text())
    register["risks"].append({**register["risks"][0], "id": "RISK-0999"})
    path.write_text(yaml.safe_dump(register))
    commit(area, "one more violation of the same kind")

    done = run_governance(area, base)

    assert done.returncode == 1, done.stdout + done.stderr
    assert "RISK-0999" in done.stdout


def test_a_path_that_is_not_utf8_is_reported_and_does_not_crash_the_check(workspace):
    area, base = workspace
    (area / "change" / os.fsdecode(b"src/auth/odd-\xff.ts")).write_text("export {}\n")
    commit(area, "a file whose name is not UTF-8")

    done = run_governance(area, base)

    assert done.returncode == 1, done.stdout + done.stderr
    assert "Traceback" not in done.stderr
    assert "NEW: " in done.stdout
