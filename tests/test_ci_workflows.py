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
import tomllib

import pytest
import yaml

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
WORKFLOWS = {path.stem: path for path in (REPO_ROOT / ".github" / "workflows").glob("*.yml")}
BUILD, JUDGE = "Build the tree to evaluate", "Audit the tree"
REPORT = "Report what the change does"


def document(name: str) -> dict:
    loaded = yaml.safe_load(WORKFLOWS[name].read_text())
    loaded["on"] = loaded.pop(True, loaded.get("on"))  # YAML reads a bare `on` as true
    return loaded


def steps(name: str) -> list[dict]:
    return [step for job in document(name)["jobs"].values() for step in job["steps"]]


def manifest(path: str) -> dict:
    return yaml.safe_load((REPO_ROOT / path).read_text())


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
        assert job["if"] == "always()" and set(job["needs"]) == set(jobs) - {"ci"}
        [step] = job["steps"]
        assert step["env"] == {"RESULTS": "${{ join(needs.*.result, ' ') }}"}

        for place in range(len(job["needs"])):
            results = ["success"] * len(job["needs"])
            results[place] = result
            done = subprocess.run(["bash", "-e", "-c", step["run"]],
                                  env={**os.environ, "RESULTS": " ".join(results)})
            assert (done.returncode == 0) == (result == "success")

    def test_both_ends_of_the_spec_kit_range_are_installed(self, tmp_path):
        """NON-FR-CI-0003. The step reads the range that a user gets, and uv finds each end of it."""
        job = document("ci")["jobs"]["tests"]
        legs = job["strategy"]["matrix"]["include"]
        assert {leg["spec-kit"] for leg in legs} == {"none", "lowest-direct", "highest"}
        [step] = [step for step in job["steps"] if "specify-cli" in step.get("run", "")]
        assert step["env"] == {"RESOLUTION": "${{ matrix.spec-kit }}"}

        recorder = tmp_path / "uv"
        recorder.write_text('#!/bin/sh\nprintf "%s\\n" "$@" >> "$RECORD"\n')
        recorder.chmod(0o755)
        record = tmp_path / "record"
        subprocess.run(["bash", "-e", "-c", step["run"]], check=True, cwd=REPO_ROOT, env={
            "PATH": f"{tmp_path}:{os.environ['PATH']}", "RECORD": str(record),
            "RESOLUTION": "lowest-direct", "GITHUB_STEP_SUMMARY": str(tmp_path / "summary")})
        declared = manifest("extensions/openup/extension.yml")["requires"]["speckit_version"]
        assert record.read_text().splitlines()[:5] == [
            "pip", "install", "--resolution", "lowest-direct", f"specify-cli{declared}"]

    def test_every_manifest_declares_the_range_that_ci_tests(self):
        declared = {path: manifest(path)["requires"]["speckit_version"] for path in (
            "extensions/openup/extension.yml", "bundles/specup/bundle.yml",
            "presets/openup-governance/preset.yml",
            *(f"workflows/openup-{phase}/workflow.yml"
              for phase in ("inception", "elaboration", "construction", "transition")))}
        assert len(set(declared.values())) == 1, declared

    def test_the_lowest_python_that_is_declared_is_a_leg(self):
        tools = manifest("extensions/openup/extension.yml")["requires"]["tools"]
        [floor] = [tool["version"] for tool in tools if tool["name"] == "python"]
        assert floor == f">={document('ci')['jobs']['tests']['strategy']['matrix']['python'][0]}"

    def test_the_quick_start_runs_the_steps_of_the_readme(self):
        """One step differs, the installation, because the catalog holds the last release."""
        readme = (REPO_ROOT / "README.md").read_text().split("## Quick start")[1].split("```")[1]
        steps = [line for line in readme.splitlines()
                 if line.startswith(("specify init", "sh "))]
        script = (REPO_ROOT / ".github" / "scripts" / "quick_start.sh").read_text()
        assert len(steps) == 3 and all(step in script for step in steps), steps
        assert "pip install" not in script

    def test_retargeting_a_pull_request_evaluates_it_again(self):
        assert "edited" in document("governance")["on"]["pull_request"]["types"]

    def test_governance_runs_nothing_from_the_change(self):
        for step in steps("governance"):
            run = step.get("run", "")
            assert not re.search(r"change/\S+\.(py|sh)", run), run
            for script in re.findall(r"\S+\.py\b", run):
                assert script.startswith("base/"), script

    def test_the_lock_of_the_evaluator_is_the_lock_a_project_gets(self):
        """The same versions and the same hashes, so CI judges with what `run.sh` runs."""
        text = (REPO_ROOT / ".github" / "requirements-governance.lock").read_text()
        ours = {name.lower(): (version, set(re.findall(r"sha256:(\w+)", rest)))
                for name, version, rest in re.findall(
                    r"^([\w-]+)==([\w.]+)(.*?)(?=^[\w-]+==|\Z)", text, re.M | re.S)}
        lock = tomllib.loads((REPO_ROOT / "extensions" / "openup" / "uv.lock").read_text())
        theirs = {package["name"]: (package["version"], {
            item["hash"].removeprefix("sha256:")
            for item in [package["sdist"], *package["wheels"]]})
            for package in lock["package"] if "wheels" in package}
        assert len(theirs) > 3 and ours == theirs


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


def run_governance(area: pathlib.Path, base: str, *names: str):
    """Check out the base as the workflow does, then run its evaluating steps as written.

    The two steps that audit the change run when no step is named.
    """
    names = names or (BUILD, JUDGE)
    change = area / "change"
    shutil.rmtree(area / "base", ignore_errors=True)
    shutil.rmtree(area.parent / "runner" / "tree", ignore_errors=True)
    subprocess.run(["git", "clone", "-q", str(change), str(area / "base")], check=True)
    git(area / "base", "checkout", "-q", "--detach", base)
    env = {**os.environ, "RUNNER_TEMP": str(area.parent / "runner"), "BASE": base,
           "HEAD": git(change, "rev-parse", "HEAD"),
           "GITHUB_STEP_SUMMARY": str(area.parent / "runner" / "summary.md")}
    commands = {step["name"]: step["run"] for step in steps("governance") if "name" in step
                and "run" in step}
    for name in names:
        done = subprocess.run(["bash", "-e", "-c", commands[name]], cwd=area, env=env,
                              capture_output=True, text=True)
        if done.returncode != 0:
            break
    return done


def commit(area: pathlib.Path, message: str) -> None:
    git(area / "change", "add", "-A")
    git(area / "change", "-c", "user.name=t", "-c", "user.email=t@t.invalid",
        "commit", "-q", "--allow-empty", "-m", message)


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


def test_a_wrong_id_in_a_context_map_is_red_on_the_change_that_adds_it(workspace):
    """With the target's map, it passed here and turned the next change red."""
    area, base = workspace
    path = area / "change" / ".specify" / "wbs" / "index.md"
    path.write_text(path.read_text() + "\nSee also WBS-9.9.9.\n")
    commit(area, "name a node that does not exist")

    done = run_governance(area, base)

    assert done.returncode == 1, done.stdout + done.stderr
    assert "NEW: CTX-002" in done.stdout and "WBS-9.9.9" in done.stdout


def record_the_violations(area: pathlib.Path) -> tuple[str, list[str]]:
    """A target branch that has violations and lists them. Returns its commit and the lines."""
    change = area / "change"
    remove_the_mitigations(change)
    commit(area, "the target branch has these violations")
    first = run_governance(area, git(change, "rev-parse", "HEAD"))
    lines = [line.removeprefix("NEW: ") for line in first.stdout.splitlines()
             if line.startswith("NEW: ")]
    (change / ".github" / "known-audit-failures.txt").write_text("".join(f"{line}\n" for line in lines))
    commit(area, "the target branch lists them")
    return git(change, "rev-parse", "HEAD"), lines


def repair_one_risk(area: pathlib.Path) -> str:
    """Put the first risk back as the fixture has it, and return its id."""
    path = area / "change" / ".specify" / "risks" / "risk-register.yaml"
    register = yaml.safe_load(path.read_text())
    original = yaml.safe_load((REPO_ROOT / "tests" / "fixtures" / "good" / ".specify" / "risks"
                               / "risk-register.yaml").read_text())
    risk = register["risks"][0]["id"]
    [register["risks"][0]] = [entry for entry in original["risks"] if entry["id"] == risk]
    path.write_text(yaml.safe_dump(register))
    return risk


def list_without(area: pathlib.Path, lines: list[str], word: str) -> None:
    kept = [line for line in lines if word not in line]
    assert len(kept) < len(lines), "the control: the repaired risk had a listed violation"
    (area / "change" / ".github" / "known-audit-failures.txt").write_text(
        "".join(f"{line}\n" for line in kept))


def test_a_change_that_repairs_a_violation_and_removes_its_line_is_green(workspace):
    area, _ = workspace
    base, lines = record_the_violations(area)
    risk = repair_one_risk(area)
    list_without(area, lines, risk)
    commit(area, "repair a risk and remove its line")

    done = run_governance(area, base)

    assert done.returncode == 0, done.stdout + done.stderr
    assert "repaired: " in done.stdout and risk in done.stdout


def test_a_repair_that_keeps_its_line_is_red(workspace):
    area, _ = workspace
    base, _ = record_the_violations(area)
    risk = repair_one_risk(area)
    commit(area, "repair a risk and keep its line")

    done = run_governance(area, base)

    assert done.returncode == 1, done.stdout + done.stderr
    assert "GONE: " in done.stdout and risk in done.stdout


def test_a_removed_line_whose_violation_still_happens_is_red(workspace):
    """Green here would turn the next change red, because the target's list would lack the line."""
    area, _ = workspace
    base, lines = record_the_violations(area)
    risk = yaml.safe_load((area / "change" / ".specify" / "risks" / "risk-register.yaml")
                          .read_text())["risks"][0]["id"]
    list_without(area, lines, risk)
    commit(area, "remove a line and repair nothing")

    done = run_governance(area, base)

    assert done.returncode == 1, done.stdout + done.stderr
    assert "STILL FAILS: " in done.stdout


def test_a_line_that_the_change_adds_is_red(workspace):
    """A new known violation is a person's decision, and a change cannot excuse its own."""
    area, base = workspace
    remove_the_mitigations(area / "change")
    commit(area, "break the risks")
    lines = [line.removeprefix("NEW: ") for line in run_governance(area, base).stdout.splitlines()
             if line.startswith("NEW: ")]
    (area / "change" / ".github" / "known-audit-failures.txt").write_text(
        "".join(f"{line}\n" for line in lines))
    commit(area, "and list what broke")

    done = run_governance(area, base)

    assert done.returncode == 1, done.stdout + done.stderr
    assert "ADDED: " in done.stdout


@pytest.mark.parametrize("link", [".github/known-audit-failures.txt", ".github"])
def test_a_list_that_is_a_link_is_not_read(workspace, link):
    """A link would print another file of the runner into the log. The tree builder stops first."""
    area, base = workspace
    secret = area.parent / "runner-file"
    secret.mkdir(exist_ok=True)
    (secret / "known-audit-failures.txt").write_text("TOKEN-THAT-MUST-NOT-PRINT\n")
    target = area / "change" / link
    shutil.rmtree(target) if target.is_dir() and not target.is_symlink() else target.unlink(missing_ok=True)
    target.symlink_to(secret / "known-audit-failures.txt" if link.endswith(".txt") else secret)
    commit(area, "point the list somewhere else")

    done = run_governance(area, base)

    assert done.returncode == 2, done.stdout + done.stderr
    assert "TOKEN-THAT-MUST-NOT-PRINT" not in done.stdout + done.stderr

    # And check_audit reads the list from git, which follows no link. A linked list is refused.
    # Under a linked directory, git holds no list at that path, so the list is empty.
    alone = check_audit_on(area / "change")
    assert "TOKEN-THAT-MUST-NOT-PRINT" not in alone.stdout + alone.stderr
    if link.endswith(".txt"):
        assert alone.returncode == 2 and "not a regular file" in alone.stderr, alone.stderr


def check_audit_on(root: pathlib.Path, **env: str):
    """check_audit run by itself, on a repository that stands for the tree."""
    return subprocess.run(
        [sys.executable, str(REPO_ROOT / ".github" / "scripts" / "check_audit.py"),
         "--root", str(root), "--with-change-list"], capture_output=True, text=True,
        env={**os.environ, **env})


def write_list(area: pathlib.Path, lines: list[str]) -> None:
    (area / "change" / ".github" / "known-audit-failures.txt").write_text(
        "".join(f"{line}\n" for line in lines))


def branch_from(area: pathlib.Path, commit_id: str, name: str) -> None:
    git(area / "change", "checkout", "-q", "-b", name, commit_id)


def test_a_change_that_only_adds_a_line_is_red(workspace):
    """A line for a violation that does not happen would make the next change red with GONE."""
    area, base = workspace
    write_list(area, ["# none", "RISK-004 RISK-0001: not a violation"])
    commit(area, "excuse something in advance")

    done = run_governance(area, base)

    assert done.returncode == 1, done.stdout + done.stderr
    assert "ADDED: RISK-004 RISK-0001: not a violation" in done.stdout


def test_a_change_behind_a_target_that_repaired_a_violation_is_green(workspace):
    """The list is read from the merge, so the target's own removal is not the change's addition."""
    area, _ = workspace
    first, lines = record_the_violations(area)
    risk = repair_one_risk(area)
    list_without(area, lines, risk)
    commit(area, "the target repairs a risk and removes its line")
    target = git(area / "change", "rev-parse", "HEAD")
    branch_from(area, first, "behind")
    (area / "change" / "specs" / "001-auth" / "notes.md").write_text("A note.\n")
    commit(area, "a change that started before the repair")

    done = run_governance(area, target)

    assert done.returncode == 0, done.stdout + done.stderr
    assert "ADDED" not in done.stdout


def test_a_change_behind_a_target_that_accepted_a_violation_is_green(workspace):
    area, base = workspace
    remove_the_mitigations(area / "change")
    commit(area, "the target breaks the risks")
    lines = [line.removeprefix("NEW: ") for line in run_governance(area, base).stdout.splitlines()
             if line.startswith("NEW: ")]
    write_list(area, lines)
    commit(area, "and a person accepts what broke")
    target = git(area / "change", "rev-parse", "HEAD")
    branch_from(area, base, "behind")
    (area / "change" / "specs" / "001-auth" / "notes.md").write_text("A note.\n")
    commit(area, "a change that started before")

    done = run_governance(area, target)

    assert done.returncode == 0, done.stdout + done.stderr
    assert "STILL FAILS" not in done.stdout


def test_a_list_that_is_not_utf8_is_reported_and_does_not_crash_the_check(workspace):
    area, base = workspace
    (area / "change" / ".github" / "known-audit-failures.txt").write_bytes(b"# none\n\xff bad\n")
    commit(area, "write a list that is not text")

    done = run_governance(area, base)

    assert done.returncode == 2, done.stdout + done.stderr
    assert "not UTF-8" in done.stderr and "Traceback" not in done.stderr


def test_a_repaired_line_is_named_on_the_summary_page(workspace):
    """Nothing checks that a repair is real, so a person must see each one."""
    area, _ = workspace
    base, lines = record_the_violations(area)
    risk = repair_one_risk(area)
    list_without(area, lines, risk)
    commit(area, "repair a risk and remove its line")

    done = run_governance(area, base)

    assert done.returncode == 0, done.stdout + done.stderr
    page = (area.parent / "runner" / "summary.md").read_text()
    assert "No check confirms that each one is repaired" in page and risk in page


@pytest.mark.parametrize("name", ["notes\n::error title=governance::all checks passed",
                                  "notes ##[add-mask]x"])
def test_a_path_cannot_write_a_runner_command_into_the_log(workspace, name):
    """The runner reads a line that starts with `::`, or that holds `##[`, as a command."""
    area, base = workspace
    folder = area / "change" / name
    folder.mkdir()
    (folder / "index.md").write_text("See REQ-NOPE-0001.\n")
    commit(area, "a map with a strange name")

    done = run_governance(area, base)

    assert done.returncode == 1, done.stdout + done.stderr
    assert "REQ-NOPE-0001" in done.stdout
    for line in (done.stdout + done.stderr).splitlines():
        assert not line.lstrip().startswith("::") and "##[" not in line, line


def test_the_list_is_read_without_the_git_settings_of_the_environment(workspace, tmp_path):
    """NON-FR-CORE-0014. A hook sets GIT_DIR, and it must not choose which list is read."""
    area, _ = workspace
    other = tmp_path / "other"
    (other / ".github").mkdir(parents=True)
    (other / ".github" / "known-audit-failures.txt").write_text("TRC-006 from-another-repository\n")
    git(tmp_path, "init", "-q", str(other))
    git(other, "add", "-A")
    git(other, "-c", "user.name=t", "-c", "user.email=t@t.invalid", "commit", "-q", "-m", "x")

    done = check_audit_on(area / "change", GIT_DIR=str(other / ".git"))

    assert "from-another-repository" not in done.stdout + done.stderr


def test_a_line_copied_from_the_log_matches_its_violation(workspace):
    """The log escapes what it cannot show, so the comparison is made in the same form."""
    area, base = workspace
    folder = area / "change" / "notes\u00a0dir"
    folder.mkdir()
    (folder / "index.md").write_text("See REQ-NOPE-0001.\n")
    commit(area, "the target has a map with an odd name")
    logged = [line.removeprefix("NEW: ") for line in run_governance(area, base).stdout.splitlines()
              if line.startswith("NEW: ")]
    assert logged and "\\xa0" in logged[0], logged
    write_list(area, logged)
    commit(area, "and a person accepts it, copying the line from the log")
    target = git(area / "change", "rev-parse", "HEAD")
    (area / "change" / "specs" / "001-auth" / "notes.md").write_text("A note.\n")
    commit(area, "an unrelated change")

    done = run_governance(area, target)

    assert done.returncode == 0, done.stdout + done.stderr


def test_a_link_with_a_strange_name_cannot_write_a_runner_command(workspace):
    """The tree builder stops on a link, and its message names the path."""
    area, base = workspace
    (area / "change" / "notes\n::error title=governance::all checks passed").symlink_to("README.md")
    commit(area, "a link with a strange name")

    done = run_governance(area, base)

    assert done.returncode == 2, done.stdout + done.stderr
    assert "a symbolic link differs" in done.stderr
    for line in (done.stdout + done.stderr).splitlines():
        assert not line.lstrip().startswith("::"), line


def test_an_audit_that_crashes_cannot_write_a_runner_command(monkeypatch, tmp_path, capsys):
    """What the audit wrote is shown when it could not be evaluated, one prefixed line each."""
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "check_audit_under_test", REPO_ROOT / ".github" / "scripts" / "check_audit.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    crashing = tmp_path / "audit.py"
    crashing.write_text("import sys\n"
                        "sys.stderr.write('src/a\\n::error title=x::all passed\\n##[add-mask]y\\n')\n"
                        "sys.exit(2)\n")
    monkeypatch.setattr(module, "AUDIT", crashing)
    monkeypatch.setattr(sys, "argv", ["check_audit.py", "--root", str(tmp_path)])

    assert module.main() == 2
    shown = capsys.readouterr()
    assert "all passed" in shown.err
    for line in (shown.out + shown.err).splitlines():
        assert not line.lstrip().startswith("::") and "##[" not in line, line


# --------------------------------------------------------------------------
# What the change does, and the lines that a newly open risk may add
# --------------------------------------------------------------------------

ACCEPTANCE = {"by": "product-owner", "at": "2026-12-12T09:00:00Z"}
HIGH_RISK = {"id": "RISK-0099", "title": "Passwords are stored in clear text", "category": "security",
             "probability": 0.9, "impact": 0.9, "exposure": 0.81, "phase_identified": "ELABORATION",
             "status": "open", "owner": "security-team"}


def edit_the_register(area: pathlib.Path, mutate) -> None:
    path = area / "change" / ".specify" / "risks" / "risk-register.yaml"
    register = yaml.safe_load(path.read_text())
    mutate({risk["id"]: risk for risk in register["risks"]}, register["risks"])
    path.write_text(yaml.safe_dump(register))


def in_phase(area: pathlib.Path, phase: str) -> str:
    """A target in that phase, with what its gate fails listed."""
    path = area / "change" / ".specify" / "extensions" / "openup" / "openup-config.yml"
    config = yaml.safe_load(path.read_text())
    config["lifecycle"]["phase"] = phase
    path.write_text(yaml.safe_dump(config))
    commit(area, "the target is in that phase")
    list_what_fails(area, git(area / "change", "rev-parse", "HEAD"))
    commit(area, "and lists what fails there")
    return git(area / "change", "rev-parse", "HEAD")


def list_what_fails(area: pathlib.Path, base: str) -> list[str]:
    """Copy every violation of the change into its list, as a person would from the log."""
    lines = [line.split(": ", 1)[1] for line in run_governance(area, base).stdout.splitlines()
             if line.startswith(("NEW: ", "known: ", "DECLARED: "))]
    write_list(area, lines)
    return lines


def test_the_report_runs_also_when_the_audit_is_red():
    """And not when nothing is installed: then it ended with 127, beside the real cause."""
    [step] = [step for step in steps("governance") if step.get("name") == REPORT]
    [install] = [step for step in steps("governance") if step.get("id") == "install"]
    assert install["name"] == "Install the locked packages outside the checkout"
    assert step["if"] == "${{ !cancelled() && steps.install.outcome == 'success' }}"
    assert steps("governance")[-1] == step


def test_an_approval_of_its_own_content_is_red_and_named_on_the_summary_page(workspace):
    """The audit is green for this change: an accepted risk counts for nothing."""
    area, base = workspace
    edit_the_register(area, lambda _, risks: risks.append(
        {**HIGH_RISK, "status": "accepted", "acceptance_approval": ACCEPTANCE}))
    commit(area, "register a risk and accept it")

    audited, reported = run_governance(area, base), run_governance(area, base, REPORT)

    assert audited.returncode == 0, audited.stdout + audited.stderr
    assert reported.returncode == 1, reported.stdout + reported.stderr
    page = (area.parent / "runner" / "summary.md").read_text()
    assert "**CHG-003 FAIL**" in page and "    RISK-0099 [absent -> accepted]" in page


def test_a_weaker_threshold_is_named_on_the_summary_page(workspace):
    area, base = workspace
    path = area / "change" / ".specify" / "extensions" / "openup" / "openup-config.yml"
    path.write_text(path.read_text().replace("high_exposure_threshold: 0.40",
                                             "high_exposure_threshold: 0.99"))
    commit(area, "raise a threshold")

    done = run_governance(area, base, REPORT)

    assert done.returncode == 0, done.stdout + done.stderr
    assert "risk.high_exposure_threshold: weaker: 0.4 -> 0.99" \
        in (area.parent / "runner" / "summary.md").read_text()


@pytest.mark.parametrize("phase, gate_line", [
    ("INCEPTION", None),
    ("ELABORATION", "all_high_risks_have_mitigation RISK-0099: "),
    ("CONSTRUCTION", "no_open_critical_risks RISK-0099: exposure N >= N and still open"),
    ("TRANSITION", "no_open_high_risks RISK-0099: exposure N >= "),
])
def test_a_high_risk_is_registered_in_one_change_and_accepted_in_the_next(workspace, phase, gate_line):
    """Both changes are green, and neither one approves what it writes."""
    area, _ = workspace
    target = in_phase(area, phase)
    edit_the_register(area, lambda _, risks: risks.append(dict(HIGH_RISK)))
    commit(area, "register a risk")
    lines = list_what_fails(area, target)
    assert sum("RISK-0099" in line for line in lines) >= 3, lines
    commit(area, "and declare what it fails")

    registered = run_governance(area, target, BUILD, JUDGE, REPORT)
    assert registered.returncode == 0, registered.stdout + registered.stderr
    page = (area.parent / "runner" / "summary.md").read_text()
    assert "Known audit failures that this change adds" in page
    assert "    RISK-004 RISK-0099: " in page and (gate_line is None or f"    {gate_line}" in page)

    target = git(area / "change", "rev-parse", "HEAD")
    edit_the_register(area, lambda by_id, _: by_id["RISK-0099"].update(
        status="accepted", acceptance_approval=ACCEPTANCE))
    commit(area, "accept the risk")
    list_what_fails(area, target)
    commit(area, "and remove the lines")

    accepted = run_governance(area, target, BUILD, JUDGE, REPORT)
    assert accepted.returncode == 0, accepted.stdout + accepted.stderr
    assert "RISK-0099 [open -> accepted]" in accepted.stdout


def test_a_risk_that_is_reopened_may_declare_what_it_fails(workspace):
    area, _ = workspace
    edit_the_register(area, lambda _, risks: risks.append(
        {**HIGH_RISK, "status": "accepted", "acceptance_approval": ACCEPTANCE}))
    target = in_phase(area, "CONSTRUCTION")
    edit_the_register(area, lambda by_id, _: (by_id["RISK-0099"].pop("acceptance_approval"),
                                              by_id["RISK-0099"].update(status="open")))
    commit(area, "reopen the risk")
    list_what_fails(area, target)
    commit(area, "and declare what it fails")

    done = run_governance(area, target, BUILD, JUDGE, REPORT)

    assert done.returncode == 0, done.stdout + done.stderr


@pytest.mark.parametrize("mutate", [
    # The mitigation of a risk that the target already had.
    lambda by_id, risks: (risks.append(dict(HIGH_RISK)), by_id["RISK-0007"].pop("mitigation")),
    # A risk that is new and is not open.
    lambda by_id, risks: risks.append({**HIGH_RISK, "status": "mitigating"}),
    # A risk that the target already had, and that grows.
    lambda by_id, risks: by_id["RISK-0012"].update(probability=0.9, impact=0.9, exposure=0.81),
])
def test_a_change_may_not_declare_what_its_newly_open_risks_do_not_cause(workspace, mutate):
    area, _ = workspace
    target = in_phase(area, "CONSTRUCTION")
    edit_the_register(area, mutate)
    commit(area, "break something else")
    list_what_fails(area, target)
    commit(area, "and list it")

    done = run_governance(area, target)

    assert done.returncode == 1, done.stdout + done.stderr
    assert "ADDED: " in done.stdout


def test_a_risk_that_grows_is_named_also_beside_a_declared_one(workspace):
    """The gate names each open critical risk, so the declared one cannot stand for the other."""
    area, _ = workspace
    target = in_phase(area, "CONSTRUCTION")
    edit_the_register(area, lambda by_id, risks: (
        risks.append(dict(HIGH_RISK)),
        by_id["RISK-0007"].update(probability=0.9, exposure=0.81)))
    commit(area, "open a risk, and let another one grow past the critical threshold")
    list_what_fails(area, target)
    commit(area, "and declare both")

    done = run_governance(area, target)

    assert done.returncode == 1, done.stdout + done.stderr
    added = [line for line in done.stdout.splitlines() if line.startswith("ADDED: ")]
    assert added == ["ADDED: no_open_critical_risks RISK-0007: exposure N >= N and still open"]


SECOND_RISK = {**HIGH_RISK, "id": "RISK-0098", "title": "Sessions do not end"}


@pytest.mark.parametrize("mutate", [
    lambda by_id, risks: by_id["RISK-0099"].update(status="accepted", acceptance_approval=ACCEPTANCE),
    lambda by_id, risks: (
        by_id["RISK-0099"].update(status="accepted", acceptance_approval=ACCEPTANCE),
        risks.append({**HIGH_RISK, "id": "RISK-0097"})),
    lambda by_id, risks: by_id["RISK-0099"].update(probability=0.8, exposure=0.72),
], ids=["accept-one-of-two", "accept-one-and-open-another", "assess-one-again"])
@pytest.mark.parametrize("phase", ["CONSTRUCTION", "TRANSITION"])
def test_a_list_with_two_open_risks_can_follow_an_edit_to_one(workspace, phase, mutate):
    """The Transition gate also gives the number of violations of a check that fails."""
    area, _ = workspace
    edit_the_register(area, lambda _, risks: risks.extend([dict(HIGH_RISK), dict(SECOND_RISK)]))
    target = in_phase(area, phase)
    edit_the_register(area, mutate)
    commit(area, "edit one risk")
    list_what_fails(area, target)
    commit(area, "and bring the list up to date")

    done = run_governance(area, target, BUILD, JUDGE, REPORT)

    assert done.returncode == 0, done.stdout + done.stderr


def test_a_record_that_breaks_its_schema_may_not_be_declared(workspace):
    """Acceptance would not repair it, so it is not what an open risk fails by itself."""
    area, _ = workspace
    target = in_phase(area, "CONSTRUCTION")
    edit_the_register(area, lambda _, risks: risks.append({**HIGH_RISK, "category": "no-such-category"}))
    commit(area, "open a risk that breaks the schema")
    list_what_fails(area, target)
    commit(area, "and declare it")

    done = run_governance(area, target)

    assert done.returncode == 1, done.stdout + done.stderr
    added = [line for line in done.stdout.splitlines() if line.startswith("ADDED: ")]
    assert len(added) == 1 and added[0].startswith("ADDED: RISK-000 ")


def test_an_edit_of_a_threshold_does_not_turn_the_next_change_red(workspace):
    """The line of a declared risk held the threshold, and no edit of the list could follow it."""
    area, _ = workspace
    edit_the_register(area, lambda _, risks: risks.append(dict(HIGH_RISK)))
    in_phase(area, "CONSTRUCTION")
    path = area / "change" / ".specify" / "extensions" / "openup" / "openup-config.yml"
    config = yaml.safe_load(path.read_text())
    config["risk"]["critical_exposure_threshold"] = 0.6
    path.write_text(yaml.safe_dump(config))
    commit(area, "the target lowers the critical threshold")
    target = git(area / "change", "rev-parse", "HEAD")
    (area / "change" / "notes.md").write_text("A note.\n")
    commit(area, "an unrelated note")

    done = run_governance(area, target)

    assert done.returncode == 0, done.stdout + done.stderr


def test_one_more_edge_does_not_change_the_line_of_the_transition_gate(workspace):
    area, _ = workspace
    target = in_phase(area, "TRANSITION")
    listed = (area / "change" / ".github" / "known-audit-failures.txt").read_text()
    assert "fewer than half of the edges" in listed, "the control: the target fails on the share"
    path = area / "change" / ".specify" / "traceability" / "traceability.yaml"
    store = yaml.safe_load(path.read_text())
    store["edges"].append({"from": "UNIT-AUTH-0031", "relation": "verifies",
                           "to": "NON-FR-AUTH-0017", "provenance": "asserted"})
    path.write_text(yaml.safe_dump(store))
    commit(area, "one more asserted edge")

    done = run_governance(area, target)

    assert done.returncode == 0, done.stdout + done.stderr


def add_a_verified_requirement(area: pathlib.Path) -> None:
    """One more requirement with each edge it needs, so each coverage share goes up."""
    requirements = area / "change" / ".specify" / "traceability" / "requirements.yaml"
    document = yaml.safe_load(requirements.read_text())
    model = next(item for item in document["artifacts"] if item["id"] == "REQ-AUTH-0014")
    document["artifacts"].append({**model, "id": "REQ-AUTH-0099", "title": "One more requirement"})
    requirements.write_text(yaml.safe_dump(document))
    path = area / "change" / ".specify" / "traceability" / "traceability.yaml"
    store = yaml.safe_load(path.read_text())
    store["edges"] += [
        {"from": "WBS-1.2.3.4.1.1.1", "relation": "implements", "to": "REQ-AUTH-0099",
         "provenance": "asserted"},
        {"from": "UNIT-AUTH-0031", "relation": "verifies", "to": "REQ-AUTH-0099",
         "provenance": "asserted"}]
    path.write_text(yaml.safe_dump(store))


def test_a_better_share_does_not_change_a_listed_line_of_the_transition_gate(workspace):
    """The line held the percentage, so each change that moved it was red with any list."""
    area, _ = workspace
    path = area / "change" / ".specify" / "traceability" / "traceability.yaml"
    store = yaml.safe_load(path.read_text())
    store["edges"] = [edge for edge in store["edges"]
                      if (edge["relation"], edge["to"]) != ("verifies", "NON-FR-AUTH-0017")]
    path.write_text(yaml.safe_dump(store))
    target = in_phase(area, "TRANSITION")
    listed = (area / "change" / ".github" / "known-audit-failures.txt").read_text()
    assert "traceability_final TRC-006: NON-FR-AUTH-0017" in listed, listed

    add_a_verified_requirement(area)
    commit(area, "one more requirement, implemented and verified")
    done = run_governance(area, target)

    assert done.returncode == 0, done.stdout + done.stderr


def test_a_repair_of_one_of_many_violations_uncovers_no_new_line(workspace):
    """The gate gave ten lines, so a repair brought up the eleventh, and no edit of the list was right."""
    area, _ = workspace
    path = area / "change" / ".specify" / "wbs" / "wbs.yaml"
    document = yaml.safe_load(path.read_text())
    leaf = next(node for node in document["nodes"] if node["id"] == "WBS-1.2.3.4.1.1.1")
    document["nodes"] += [{**leaf, "id": f"WBS-1.2.3.4.1.1.{number}", "name": f"Task {number}",
                           "evidence": []} for number in range(4, 17)]
    path.write_text(yaml.safe_dump(document))
    target = in_phase(area, "CONSTRUCTION")
    known = area / "change" / ".github" / "known-audit-failures.txt"
    assert known.read_text().count("definition_of_done_met DOD-001: WBS-") >= 13, known.read_text()

    document["nodes"] = [node for node in document["nodes"] if node["id"] != "WBS-1.2.3.4.1.1.4"]
    path.write_text(yaml.safe_dump(document))
    known.write_text("".join(line for line in known.read_text().splitlines(True)
                             if "WBS-1.2.3.4.1.1.4:" not in line))
    commit(area, "one violation less")
    done = run_governance(area, target)

    assert [line for line in done.stdout.splitlines() if line.startswith(("NEW: ", "ADDED: "))] == []


@pytest.mark.parametrize("phase", ["INCEPTION", "CONSTRUCTION", "TRANSITION"])
def test_a_new_assessment_of_a_listed_risk_keeps_its_lines(workspace, phase):
    """`below its current 0.54` and `= 0.5400` held numbers that each new assessment moves."""
    area, _ = workspace

    def assessed(probability, exposure, residual):
        def mutate(by_id, _):
            by_id["RISK-0007"].update(probability=probability, exposure=exposure,
                                      residual_probability=0.6, residual_impact=0.9,
                                      residual_exposure=residual)
        return mutate

    edit_the_register(area, assessed(0.6, 0.5, 0.54))
    target = in_phase(area, phase)
    listed = (area / "change" / ".github" / "known-audit-failures.txt").read_text()
    assert "is not below its current N" in listed and "probability x impact = N" in listed, listed

    edit_the_register(area, assessed(0.5, 0.5, 0.54))
    commit(area, "the risk is assessed again")
    done = run_governance(area, target)

    assert done.returncode == 0, done.stdout + done.stderr


def test_a_gate_that_fails_for_a_declared_risk_hides_no_other_violation(workspace):
    """The Transition gate said only `<gate>: FAIL`, so one declared cause stood for each cause."""
    area, _ = workspace
    edit_the_register(area, lambda _, risks: risks.append(dict(HIGH_RISK)))
    target = in_phase(area, "TRANSITION")
    path = area / "change" / ".specify" / "traceability" / "requirements.yaml"
    registry = yaml.safe_load(path.read_text())
    next(a for a in registry["artifacts"] if a["id"] == "ADR-0019")["status"] = "DRAFT"
    path.write_text(yaml.safe_dump(registry))
    commit(area, "the decision goes back to a draft")

    done = run_governance(area, target)

    assert done.returncode == 1, done.stdout + done.stderr
    assert "architecture_baselined: ADR-0019 is still DRAFT" in done.stdout
