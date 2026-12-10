"""The perimeter is listed by git when the root is a repository (NON-FR-CORE-0013).

Walking every file under a root that held a virtual environment took many seconds. These tests
fix what the faster listing must keep: it judges the files the walk judged. No ignore rule and no
machine-local git setting takes a file out, a new file counts before it is committed, a deleted
file does not count, and a root that is not a repository is walked.

They do NOT time anything. The plan's budget is set from a measurement on the CI runner, and a
timing test on a laptop would be the number tuned to pass.
"""

from __future__ import annotations

import os
import pathlib
import shutil
import sys

SCRIPTS = pathlib.Path(__file__).resolve().parent.parent / "extensions" / "openup" / "scripts" / "python"
sys.path.insert(0, str(SCRIPTS))

import openup_model  # noqa: E402
import pytest  # noqa: E402
from conftest import run_git  # noqa: E402


def perimeter(root: pathlib.Path) -> list[str]:
    graph, _ = openup_model.load_graph(str(root))
    return graph.perimeter_files()


def write(root: pathlib.Path, rel: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("x = 1\n")


def test_a_file_that_is_not_committed_yet_is_in_the_perimeter(project):
    write(project.root, "src/new_module.py")
    assert "src/new_module.py" in perimeter(project.root)


def test_a_file_that_gitignore_names_is_in_the_perimeter(project):
    (project.root / ".gitignore").write_text("src/generated/\n")
    write(project.root, "src/generated/out.py")
    assert "src/generated/out.py" in perimeter(project.root)


def test_a_gitignore_that_ignores_itself_cannot_narrow_the_perimeter(project):
    # It is never committed and `git status` does not show it.
    write(project.root, "src/hidden/payload.py")
    (project.root / "src" / "hidden" / ".gitignore").write_text("*\n")
    assert "src/hidden/payload.py" in perimeter(project.root)


def test_the_case_setting_of_one_machine_cannot_narrow_the_perimeter(project):
    write(project.root, "src/a.py")
    project.git("add", "-A")
    project.commit("add a")
    project.git("config", "core.ignorecase", "true")
    write(project.root, "src/A.py")
    assert "src/A.py" in perimeter(project.root)


def test_a_carriage_return_in_a_file_name_does_not_drop_the_file(project):
    write(project.root, "src/a\rb.py")
    project.git("add", "-A")
    project.commit("add a name with a carriage return")
    assert "src/a\rb.py" in perimeter(project.root)


def test_a_tracked_file_that_was_deleted_is_not_in_the_perimeter(project):
    write(project.root, "src/gone.py")
    project.git("add", "-A")
    project.commit("add gone")
    (project.root / "src" / "gone.py").unlink()
    assert "src/gone.py" not in perimeter(project.root)


def test_a_root_that_is_not_a_repository_is_walked(project, tmp_path):
    plain = tmp_path / "plain"
    shutil.copytree(project.root, plain, ignore=shutil.ignore_patterns(".git"))
    write(plain, "src/walked.py")
    # A parent repository must not be mistaken for the root's own.
    assert "src/walked.py" in perimeter(plain)


def walked_directories(monkeypatch) -> list[pathlib.Path]:
    """Record each directory the walk is asked to read."""
    walked: list[pathlib.Path] = []
    original = openup_model.Graph._walk

    def recording(self, base):
        walked.append(base)
        return original(self, base)

    monkeypatch.setattr(openup_model.Graph, "_walk", recording)
    return walked


def test_the_top_of_a_repository_is_listed_by_git_and_not_walked(project, monkeypatch):
    write(project.root, "src/a.py")
    walked = walked_directories(monkeypatch)
    assert "src/a.py" in perimeter(project.root)
    assert walked == []


def test_a_subdirectory_of_a_repository_is_walked(project, monkeypatch):
    inner = project.root / "inner"
    shutil.copytree(project.root, inner, ignore=shutil.ignore_patterns(".git", "inner"))
    write(inner, "src/inner_only.py")
    walked = walked_directories(monkeypatch)
    assert "src/inner_only.py" in perimeter(inner)
    assert walked == [inner.resolve()]


def test_the_local_exclude_file_cannot_narrow_the_perimeter(project):
    # NON-FR-CORE-0004: this file is never committed, so it must not change what is judged.
    exclude = project.root / ".git" / "info" / "exclude"
    exclude.parent.mkdir(exist_ok=True)
    exclude.write_text("src/hidden.py\n")
    write(project.root, "src/hidden.py")
    assert "src/hidden.py" in perimeter(project.root)


def test_the_global_ignore_file_cannot_narrow_the_perimeter(project, tmp_path, monkeypatch):
    ignore = tmp_path / "global-ignore"
    ignore.write_text("src/hidden.py\n")
    config = tmp_path / "gitconfig"
    config.write_text(f"[core]\n\texcludesfile = {ignore}\n")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))
    write(project.root, "src/hidden.py")
    assert "src/hidden.py" in perimeter(project.root)


def test_the_files_of_a_nested_repository_are_in_the_perimeter(project):
    # git lists a nested repository, and a submodule, as one directory entry.
    write(project.root, "src/nested/inner.py")
    run_git(project.root / "src" / "nested", "init", "-q")
    listed = perimeter(project.root)
    assert "src/nested/inner.py" in listed
    assert not [rel for rel in listed if "/.git/" in rel]


def test_the_files_of_a_submodule_are_in_the_perimeter(project):
    write(project.root, "src/vendored/inner.py")
    nested = project.root / "src" / "vendored"
    run_git(nested, "init", "-q")
    run_git(nested, "add", "-A")
    run_git(nested, "commit", "-q", "-m", "inner")
    # Adding a directory that is a repository records a gitlink, which is what a submodule is.
    project.git("add", "src/vendored")
    assert project.git("ls-files", "-s", "src/vendored").stdout.startswith("160000")
    assert "src/vendored/inner.py" in perimeter(project.root)


@pytest.mark.skipif(sys.platform != "linux", reason="needs a file system that holds any bytes")
def test_a_file_name_that_is_not_utf8_is_listed(project):
    (project.root / "src").mkdir(exist_ok=True)
    pathlib.Path(os.fsdecode(os.fsencode(project.root / "src") + b"/bad\xff.py")).write_text("x\n")
    assert os.fsdecode(b"src/bad\xff.py") in perimeter(project.root)
