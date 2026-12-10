"""No setting of one user or one machine changes what git tells the evaluator (NON-FR-CORE-0014).

Two machines that evaluate one tree must get one answer. Git reads settings from the system, from
the user's files and from the environment, and each can change that answer. Each test sets one such
thing and asks a question whose answer it used to change.

They do NOT cover `.git/config`, the settings of the repository itself. A clean clone has none that
somebody added, which is how the evaluation of a change gets one.
"""

from __future__ import annotations

import pathlib
import sys

SCRIPTS = pathlib.Path(__file__).resolve().parent.parent / "extensions" / "openup" / "scripts" / "python"
sys.path.insert(0, str(SCRIPTS))

import openup_model  # noqa: E402


def setting(root: pathlib.Path, key: str) -> str:
    return openup_model.git(root, "config", "--get", key, needed_for="a test").stdout.strip()


def test_the_users_global_settings_are_not_read(project, tmp_path, monkeypatch):
    config = tmp_path / "gitconfig"
    config.write_text("[specup]\n\tprobe = global\n")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))
    assert setting(project.root, "specup.probe") == ""


def test_the_settings_under_home_are_not_read(project, tmp_path, monkeypatch):
    (tmp_path / ".gitconfig").write_text("[specup]\n\tprobe = home\n")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("GIT_CONFIG_GLOBAL", raising=False)
    assert setting(project.root, "specup.probe") == ""


def test_the_system_settings_are_not_read(project, tmp_path, monkeypatch):
    config = tmp_path / "system"
    config.write_text("[specup]\n\tprobe = system\n")
    monkeypatch.setenv("GIT_CONFIG_SYSTEM", str(config))
    monkeypatch.delenv("GIT_CONFIG_NOSYSTEM", raising=False)
    assert setting(project.root, "specup.probe") == ""


def test_settings_in_the_environment_are_not_read(project, monkeypatch):
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", "specup.probe")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", "environment")
    assert setting(project.root, "specup.probe") == ""


def test_a_safe_directory_that_the_caller_passes_is_kept(project, monkeypatch):
    # A continuous-integration container often needs it, and it changes no answer.
    monkeypatch.setenv("GIT_CONFIG_COUNT", "2")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", "specup.probe")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", "environment")
    monkeypatch.setenv("GIT_CONFIG_KEY_1", "safe.directory")
    monkeypatch.setenv("GIT_CONFIG_VALUE_1", str(project.root))
    assert setting(project.root, "safe.directory") == str(project.root)
    assert setting(project.root, "specup.probe") == ""


def test_a_git_directory_in_the_environment_does_not_move_the_question(project, tmp_path,
                                                                       monkeypatch):
    # A git hook runs with GIT_DIR set.
    head = project.head()
    monkeypatch.setenv("GIT_DIR", str(tmp_path / "nowhere"))
    found = openup_model.git(project.root, "rev-parse", "HEAD", needed_for="a test")
    assert found.stdout.strip() == head


def test_the_users_ignore_file_does_not_make_a_dirty_tree_look_clean(project, tmp_path,
                                                                     monkeypatch):
    # git reads $XDG_CONFIG_HOME/git/ignore with no setting at all.
    (tmp_path / "git").mkdir()
    (tmp_path / "git" / "ignore").write_text("hidden.yml\n")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    before = openup_model.git_state(project.root)[1]
    (project.root / "hidden.yml").write_text("x: 1\n")
    assert (before, openup_model.git_state(project.root)[1]) == (False, True)
