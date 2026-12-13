"""A change is evaluated on its own writable paths and engine source, and the base branch's everything else.

Implements the tests of REQ-GATE-0011. Each test starts from the good fixture as a base commit,
commits a change on top of it, builds the evaluation tree, and reads what is in it.

They do NOT test the workflow that calls the command, which `test_ci_workflows.py` does.
"""

from __future__ import annotations

import json
import os
import pathlib
import shutil
import subprocess
import sys

import pytest

SCRIPTS = pathlib.Path(__file__).resolve().parent.parent / "extensions" / "openup" / "scripts" / "python"
CONFIG = ".specify/extensions/openup/openup-config.yml"


def write(root: pathlib.Path, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def build(project, tmp_path: pathlib.Path, base: str, *extra: str):
    tree = tmp_path / "tree"
    done = subprocess.run(
        [sys.executable, str(SCRIPTS / "evaluation_tree.py"), "--root", str(project.root),
         "--base", base, "--head", project.head(), "--tree", str(tree), "--json", *extra],
        capture_output=True, text=True)
    return done, tree


def evaluated(project, tmp_path, base):
    done, tree = build(project, tmp_path, base)
    assert done.returncode == 0, done.stdout + done.stderr
    return json.loads(done.stdout), tree


def test_the_work_comes_from_the_change(project, tmp_path):
    base = project.head()
    write(project.root, "src/auth/new.ts", "export const x = 1\n")
    project.commit("add a module")

    report, tree = evaluated(project, tmp_path, base)

    assert (tree / "src/auth/new.ts").is_file()
    assert report["taken_from_base"] == []
    assert report["head"] == project.head()


@pytest.mark.parametrize("path", [
    CONFIG,
    ".specify/governance/approval-matrix.md",
    ".specify/evidence/acceptance-results.json",
])
def test_an_edit_to_a_protected_file_is_undone(project, tmp_path, path):
    base, before = project.head(), (project.root / path).read_text()
    write(project.root, path, before + "\n# changed by the judged party\n")
    project.commit("edit the judge")

    report, tree = evaluated(project, tmp_path, base)

    assert (tree / path).read_text() == before
    assert report["taken_from_base"] == [path]


@pytest.mark.parametrize("path", [
    ".specify/governance/allowed-signers",
    ".specify/workflows/overlays/quiet/overlay.yml",
    "README.md",                # no class matches it
    ".gitattributes",
])
def test_a_protected_file_that_the_change_adds_is_not_there(project, tmp_path, path):
    base = project.head()
    write(project.root, path, "anything\n")
    project.commit("add a protected file")

    report, tree = evaluated(project, tmp_path, base)

    assert not (tree / path).exists()
    assert path in report["taken_from_base"]


def test_a_protected_file_that_the_change_deletes_comes_back(project, tmp_path):
    base = project.head()
    project.git("rm", "-q", CONFIG)
    project.commit("delete the configuration")

    _, tree = evaluated(project, tmp_path, base)

    assert (tree / CONFIG).is_file()


def test_the_change_cannot_widen_what_it_may_write(project, tmp_path):
    """The classes come from the BASE configuration. A wider perimeter in the change is ignored."""
    base = project.head()
    config = (project.root / CONFIG).read_text().replace('- "src/**"', '- "src/**"\n      - "*.md"')
    write(project.root, CONFIG, config)
    write(project.root, "README.md", "now inside the perimeter?\n")
    project.commit("widen the perimeter")

    report, tree = evaluated(project, tmp_path, base)

    assert not (tree / "README.md").exists()
    assert sorted(report["taken_from_base"]) == [CONFIG, "README.md"]


def test_a_name_that_looks_like_a_pattern_is_one_file(project, tmp_path):
    write(project.root, ".github/keep.yml", "a protected file of the base\n")
    base = project.commit("a protected file")
    write(project.root, ".github/*", "a file named with a star\n")
    write(project.root, "src/keep.ts", "export {}\n")
    project.commit("add an odd name")

    _, tree = evaluated(project, tmp_path, base)

    assert not (tree / ".github" / "*").exists()
    assert (tree / ".github" / "keep.yml").is_file()
    assert (tree / "src/keep.ts").is_file()


def test_the_trees_git_has_no_hooks_replace_refs_or_settings_of_the_source(project, tmp_path):
    base = project.head()
    write(project.root, "src/a.ts", "export {}\n")
    project.commit("a change")
    project.git("config", "specup.probe", "source")
    project.git("replace", base, project.head())
    hook = project.root / ".git" / "hooks" / "post-checkout"
    hook.parent.mkdir(exist_ok=True)
    marker = tmp_path / "hook-ran"
    hook.write_text(f"#!/bin/sh\ntouch '{marker}'\n")
    hook.chmod(0o755)

    report, tree = evaluated(project, tmp_path, base)

    assert report["base"] == base
    assert not marker.exists()
    assert "probe" not in (tree / ".git" / "config").read_text()


@pytest.mark.skipif(os.name == "nt", reason="needs symbolic links")
def test_a_symbolic_link_that_the_change_adds_stops_the_run(project, tmp_path):
    base = project.head()
    (project.root / "specs" / "leak.yaml").symlink_to("/etc/hostname")
    project.commit("add a link")

    done, _ = build(project, tmp_path, base)

    assert done.returncode == 2
    assert "symbolic link" in done.stdout


def test_a_submodule_that_differs_stops_the_run(project, tmp_path):
    base = project.head()
    project.git("update-index", "--add", "--cacheinfo", f"160000,{base},src/vendored")
    project.git("commit", "-q", "-m", "add a gitlink")

    done, _ = build(project, tmp_path, base)

    assert done.returncode == 2
    assert "submodule" in done.stdout


@pytest.mark.parametrize("arguments", [("--base", "no-such-commit"), ("--base", "--upload-pack=x")])
def test_a_commit_that_does_not_resolve_stops_the_run(project, tmp_path, arguments):
    done, tree = build(project, tmp_path, "HEAD", f"{arguments[0]}={arguments[1]}")

    assert done.returncode == 2, done.stdout + done.stderr
    assert not tree.exists()


def test_a_directory_that_exists_is_not_written_into(project, tmp_path):
    (tmp_path / "tree").mkdir()

    done, tree = build(project, tmp_path, project.head())

    assert done.returncode == 2
    assert list(tree.iterdir()) == []


def test_a_base_commit_that_only_a_remote_tracking_ref_holds_is_found(project, tmp_path):
    """The shape `actions/checkout` leaves: the base branch is `origin/main`, with no local one."""
    start = project.head()
    base = project.commit("the target branch moved on")
    project.git("update-ref", "refs/remotes/origin/main", base)
    project.git("checkout", "-q", "-B", "work", start)
    write(project.root, "src/a.ts", "export {}\n")
    project.commit("a change")
    for line in project.git("for-each-ref", "--format=%(refname)", "refs/heads").stdout.split():
        if line != "refs/heads/work":
            project.git("update-ref", "-d", line)

    report, _ = evaluated(project, tmp_path, base)

    assert report["base"] == base


def test_a_branch_behind_its_target_is_judged_as_the_merge(project, tmp_path):
    """The target's newer work was missing from the tree, so the tree passed and the merge failed."""
    start = project.head()
    write(project.root, "src/newer.ts", "export {}\n")
    base = project.commit("the target moved on")
    project.git("checkout", "-q", "-B", "work", start)
    write(project.root, "tests/note.txt", "a note\n")
    project.commit("a change from the older commit")

    report, tree = evaluated(project, tmp_path, base)

    assert (tree / "src/newer.ts").is_file()
    assert report["evaluated"] != report["head"]
    assert report["taken_from_change"] == 1


def test_a_change_that_conflicts_with_its_target_stops_the_run(project, tmp_path):
    start = project.head()
    write(project.root, "src/a.ts", "target\n")
    base = project.commit("the target")
    project.git("checkout", "-q", "-B", "work", start)
    write(project.root, "src/a.ts", "change\n")
    project.commit("the change")

    done, _ = build(project, tmp_path, base)

    assert done.returncode == 2
    assert "conflict" in done.stdout


@pytest.mark.parametrize("attributes", [".gitattributes", "specs/.gitattributes"])
def test_the_changes_attributes_do_not_rewrite_its_files(project, tmp_path, attributes):
    base = project.head()
    write(project.root, attributes, "** ident eol=crlf\n")
    write(project.root, "specs/001-auth/note.md", "// $Id$\n")
    project.commit("rewrite on checkout")

    _, tree = evaluated(project, tmp_path, base)

    assert (tree / "specs/001-auth/note.md").read_bytes() == b"// $Id$\n"
    assert not (tree / attributes).exists()


def test_a_marker_that_would_hide_a_directory_from_a_gate_is_not_there(project, tmp_path):
    base = project.head()
    write(project.root, "specs/001-auth/.specify/marker", "x\n")
    project.commit("pretend to be a project")

    report, tree = evaluated(project, tmp_path, base)

    assert not (tree / "specs" / "001-auth" / ".specify").exists()


def test_a_writable_path_cannot_push_a_protected_file_out_of_the_way(project, tmp_path):
    write(project.root, "src/keep/AGENTS.md", "a protected file\n")
    base = project.commit("a protected file")
    shutil.rmtree(project.root / "src" / "keep")
    write(project.root, "src/keep", "a file where the directory was\n")
    project.commit("replace the directory")

    done, _ = build(project, tmp_path, base)

    assert done.returncode == 2
    assert "replace a protected" in done.stdout


ENGINE = "extensions/openup/scripts/python"


@pytest.mark.parametrize("path", [f"{ENGINE}/new_check.py", f"{ENGINE}/helpers/more.py"])
def test_an_engine_module_that_the_change_adds_is_there(project, tmp_path, path):
    """In a repository that develops SpecUP, the engine is the work, and the audit must trace it."""
    base = project.head()
    write(project.root, path, "VALUE = 1\n")
    project.commit("add an engine module")

    report, tree = evaluated(project, tmp_path, base)

    assert (tree / path).read_text() == "VALUE = 1\n"
    assert report["taken_from_base"] == []


def test_an_engine_module_that_the_change_edits_or_deletes_is_the_changes(project, tmp_path):
    write(project.root, f"{ENGINE}/edited.py", "VALUE = 1\n")
    write(project.root, f"{ENGINE}/deleted.py", "VALUE = 1\n")
    base = project.commit("the engine before")
    write(project.root, f"{ENGINE}/edited.py", "VALUE = 2\n")
    project.git("rm", "-q", f"{ENGINE}/deleted.py")
    project.commit("the engine after")

    report, tree = evaluated(project, tmp_path, base)

    assert (tree / ENGINE / "edited.py").read_text() == "VALUE = 2\n"
    assert not (tree / ENGINE / "deleted.py").exists()
    assert report["taken_from_base"] == []


@pytest.mark.parametrize("path", [
    f"{ENGINE}/AGENTS.md",                              # not Python source
    f"{ENGINE}/thresholds.yml",                         # not Python source
    "extensions/openup/gates/check.py",                 # Python, but not the engine's source
    "extensions/openup/openup-config.yml",
    ".specify/extensions/openup/scripts/python/audit.py",   # an installed engine
    f"{ENGINE}/nested/.specify/marker.py",              # a nested marker still wins
])
def test_the_rest_of_the_evaluator_stays_the_targets(project, tmp_path, path):
    write(project.root, path, "before\n")
    base = project.commit("the evaluator before")
    write(project.root, path, "after\n")
    project.commit("the evaluator after")

    report, tree = evaluated(project, tmp_path, base)

    assert (tree / path).read_text() == "before\n"
    assert report["taken_from_base"] == [path]


def test_a_context_map_comes_from_the_change(project, tmp_path):
    """The audit checks the ids a map names against the change's stores, so it needs the change's map."""
    base = project.head()
    path = project.root / ".specify/wbs/index.md"
    path.write_text(path.read_text() + "\nSee also WBS-9.9.9.\n")
    project.commit("name a node in the map")

    report, tree = evaluated(project, tmp_path, base)

    assert "WBS-9.9.9" in (tree / ".specify/wbs/index.md").read_text()
    assert report["taken_from_base"] == []


def test_a_project_whose_perimeter_covers_tools_is_evaluated_on_its_tools(project, tmp_path):
    """The tooling class comes after the stores, so the base's configuration decides."""
    config = project.root / CONFIG
    config.write_text(config.read_text().replace('      - "src/**"\n',
                                                 '      - "src/**"\n      - "tools/**"\n'))
    base = project.commit("the perimeter covers tools/")
    write(project.root, "tools/untraced.py", "x = 1\n")
    project.commit("add code to tools/")

    report, tree = evaluated(project, tmp_path, base)

    assert (tree / "tools/untraced.py").is_file()
    assert report["taken_from_base"] == []


@pytest.mark.parametrize("name", ["Taskfile\n::add-mask::Taskfile.yaml", "Taskfile ##[add-mask]x"])
def test_a_protected_path_cannot_write_a_runner_command_into_the_log(project, tmp_path, name):
    base = project.head()
    write(project.root, name, "x\n")
    project.commit("a tooling file with a strange name")

    done = subprocess.run(
        [sys.executable, str(SCRIPTS / "evaluation_tree.py"), "--root", str(project.root),
         "--base", base, "--head", project.head(), "--tree", str(tmp_path / "tree")],
        capture_output=True, text=True)

    assert done.returncode == 0, done.stdout + done.stderr
    assert "taken from base, protected: Taskfile" in done.stdout
    for line in done.stdout.splitlines():
        assert not line.lstrip().startswith("::") and "##[" not in line, line
