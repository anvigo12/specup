"""A file is written whole or not at all, and the version is read without PyYAML.

NON-FR-CORE-0011 says that a command that writes a file must never leave that file partly
written, even when an interrupt stops the command. NON-FR-CORE-0012 says that every command prints
the SpecUP version and exits 0 when it receives --version. `bootstrap.py` holds the two pieces that
must work on a machine that has no PyYAML, and this file tests them on their own. The commands
that use them are in `test_atomic_commands.py` and `test_version_flag.py`.

Failures are injected at each step of the write, and the real thing is done twice with real
signals: a process that is stopped with an interrupt, and a process that is killed outright. Both
leave the old file. Only the second leaves a temporary file, and the test says so.

They do NOT test that a kill cannot leave a temporary file. Nothing in a process can catch that.
"""

from __future__ import annotations

import argparse
import os
import pathlib
import signal
import stat
import subprocess
import sys
import textwrap

import bootstrap
import pytest
import yaml

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS = REPO_ROOT / "extensions" / "openup" / "scripts" / "python"
POSIX = pytest.mark.skipif(sys.platform == "win32", reason="POSIX modes and signals")


def leftovers(directory: pathlib.Path) -> list[str]:
    """Every temporary file that a write left behind in `directory`."""
    return sorted(path.name for path in directory.iterdir() if path.name.endswith(".tmp"))


def raise_interrupt(*_arguments, **_keywords):
    raise KeyboardInterrupt


# --------------------------------------------------------------------------
# What a successful write does
# --------------------------------------------------------------------------


def test_a_new_file_is_created_with_its_parents_and_the_exact_text(tmp_path):
    target = tmp_path / "a" / "b" / "record.json"

    bootstrap.atomic_write_text(target, '{"ok": true}\n')

    assert target.read_text() == '{"ok": true}\n'
    assert leftovers(target.parent) == []


def test_an_existing_file_is_replaced_whole(tmp_path):
    target = tmp_path / "record.json"
    target.write_text("old, and longer than the new text\n")

    bootstrap.atomic_write_text(target, "new\n")

    assert target.read_text() == "new\n"
    assert leftovers(tmp_path) == []


def test_the_text_may_be_empty(tmp_path):
    target = tmp_path / "empty.txt"
    target.write_text("old\n")

    bootstrap.atomic_write_text(target, "")

    assert target.read_text() == ""


@POSIX
def test_a_new_file_gets_the_mode_that_an_ordinary_write_gives_it(tmp_path):
    ordinary = tmp_path / "ordinary.txt"
    ordinary.write_text("x")
    atomic = tmp_path / "atomic.txt"

    bootstrap.atomic_write_text(atomic, "x")

    assert stat.S_IMODE(atomic.stat().st_mode) == stat.S_IMODE(ordinary.stat().st_mode), (
        "a temporary file is created private, and that mode must not reach the new file")


@POSIX
def test_an_existing_file_keeps_the_mode_it_had(tmp_path):
    target = tmp_path / "shared.txt"
    target.write_text("old")
    target.chmod(0o640)

    bootstrap.atomic_write_text(target, "new")

    assert stat.S_IMODE(target.stat().st_mode) == 0o640


@POSIX
def test_a_symbolic_link_keeps_pointing_at_the_file_that_is_replaced(tmp_path):
    real = tmp_path / "real.txt"
    real.write_text("old")
    link = tmp_path / "link.txt"
    link.symlink_to(real)

    bootstrap.atomic_write_text(link, "new")

    assert link.is_symlink() and link.resolve() == real.resolve()
    assert real.read_text() == "new"
    assert leftovers(tmp_path) == []


@POSIX
@pytest.mark.skipif(not hasattr(os, "geteuid") or os.geteuid() == 0, reason="root can write it")
def test_a_read_only_file_still_refuses_to_be_written(tmp_path):
    target = tmp_path / "locked.txt"
    target.write_text("kept")
    target.chmod(0o444)

    with pytest.raises(PermissionError, match="read-only"):
        bootstrap.atomic_write_text(target, "new")

    assert target.read_text() == "kept" and leftovers(tmp_path) == []


@POSIX
@pytest.mark.skipif(not pathlib.Path("/dev/null").exists(), reason="needs /dev/null")
def test_a_device_is_written_to_and_never_replaced():
    """Renaming a file over `/dev/stdout` would replace a device node. It is written instead."""
    bootstrap.atomic_write_text("/dev/null", "discarded")

    assert stat.S_ISCHR(os.stat("/dev/null").st_mode)


def test_a_directory_is_refused_as_an_ordinary_write_refuses_it(tmp_path):
    with pytest.raises(IsADirectoryError):
        bootstrap.atomic_write_text(tmp_path, "text")


# --------------------------------------------------------------------------
# A failure at any step leaves the old file, or no file, and no temporary file
# --------------------------------------------------------------------------

# The surrogate cannot be encoded, so the write itself fails, after the temporary file exists.
FAILURES = {
    "in the write": ("\ud800 not text", lambda monkeypatch: None, UnicodeEncodeError),
    "in the flush to disk": ("new\n", lambda monkeypatch: monkeypatch.setattr(
        os, "fsync", raise_interrupt), KeyboardInterrupt),
    "at the replacement": ("new\n", lambda monkeypatch: monkeypatch.setattr(
        os, "replace", raise_interrupt), KeyboardInterrupt),
}


@pytest.mark.parametrize("where", FAILURES)
def test_a_failure_leaves_the_old_file_whole(tmp_path, monkeypatch, where):
    text, inject, error = FAILURES[where]
    target = tmp_path / "record.json"
    target.write_text("old\n")
    inject(monkeypatch)

    with pytest.raises(error):
        bootstrap.atomic_write_text(target, text)

    assert target.read_text() == "old\n"
    assert leftovers(tmp_path) == []


@pytest.mark.parametrize("where", FAILURES)
def test_a_failure_leaves_a_new_file_absent(tmp_path, monkeypatch, where):
    text, inject, error = FAILURES[where]
    target = tmp_path / "record.json"
    inject(monkeypatch)

    with pytest.raises(error):
        bootstrap.atomic_write_text(target, text)

    assert not target.exists(), "half of a new file is the thing the requirement forbids"
    assert leftovers(tmp_path) == []


def test_a_write_succeeds_after_one_that_failed(tmp_path, monkeypatch):
    target = tmp_path / "record.json"
    with monkeypatch.context() as patched:
        patched.setattr(os, "replace", raise_interrupt)
        with pytest.raises(KeyboardInterrupt):
            bootstrap.atomic_write_text(target, "first\n")

    bootstrap.atomic_write_text(target, "second\n")

    assert target.read_text() == "second\n"


# --------------------------------------------------------------------------
# Real signals, in a real process
# --------------------------------------------------------------------------

# The child writes, and stops at the flush to disk, which is after the temporary file holds
# everything and before it replaces the target. That is the widest window an interrupt can
# find, and it does not depend on how fast the disk is. The default handler is put back so
# that a parent that ignores SIGINT, as a job run in the background does, cannot hide the test.
CHILD = textwrap.dedent("""
    import os, signal, sys, time
    signal.signal(signal.SIGINT, signal.default_int_handler)
    sys.path.insert(0, {scripts!r})
    import bootstrap

    def stall(descriptor):
        print("flushing", flush=True)
        time.sleep(60)

    os.fsync = stall
    bootstrap.atomic_write_text(sys.argv[1], "new line\\n" * 100000)
""")


def start_child(target: pathlib.Path) -> subprocess.Popen:
    return subprocess.Popen(
        [sys.executable, "-c", CHILD.format(scripts=str(SCRIPTS)), str(target)],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)


@POSIX
def test_an_interrupt_in_the_middle_of_a_write_leaves_the_old_file_and_no_temporary_file(tmp_path):
    target = tmp_path / "derived.yaml"
    target.write_text("old\n")
    child = start_child(target)

    assert child.stdout.readline() == "flushing\n", (
        "the write never reached the flush to disk: " + child.stderr.read())
    child.send_signal(signal.SIGINT)
    child.wait(timeout=30)

    assert child.returncode != 0, "the interrupt did not stop the process"
    assert target.read_text() == "old\n"
    assert leftovers(tmp_path) == []


@POSIX
def test_a_kill_leaves_the_old_file_and_the_one_temporary_file_that_nothing_could_remove(tmp_path):
    """The documented limit. The target is whole, and a stray file is named and harmless."""
    target = tmp_path / "derived.yaml"
    target.write_text("old\n")
    child = start_child(target)

    assert child.stdout.readline() == "flushing\n", child.stderr.read()
    child.kill()
    child.wait(timeout=30)

    assert target.read_text() == "old\n"
    stray = leftovers(tmp_path)
    assert len(stray) == 1 and stray[0].startswith(".derived.yaml."), stray

    bootstrap.atomic_write_text(target, "next\n")
    assert target.read_text() == "next\n", "a stray temporary file must not block the next write"


# --------------------------------------------------------------------------
# The version is read as text
# --------------------------------------------------------------------------


def test_the_version_is_the_one_in_the_manifest_as_a_yaml_reader_reads_it():
    manifest = yaml.safe_load((REPO_ROOT / "extensions" / "openup" / "extension.yml").read_text())

    assert bootstrap.specup_version() == str(manifest["extension"]["version"])


def manifest_text(monkeypatch, tmp_path: pathlib.Path, text: str | None) -> None:
    """Point the reader at a manifest holding `text`, or at none when `text` is None."""
    directory = tmp_path / "extension"
    directory.mkdir()
    if text is not None:
        (directory / "extension.yml").write_text(text)
    monkeypatch.setattr(bootstrap, "EXTENSION_DIR", directory)


@pytest.mark.parametrize("text, expected", [
    ('extension:\n  id: openup\n  version: "1.2.3"\n', "1.2.3"),
    ("extension:\n  id: openup\n  version: '1.2.3'\n", "1.2.3"),
    ("extension:\n  id: openup\n  version: 1.2.3\n", "1.2.3"),
    ('extension:\n  version: "1.2.3"   # the release\n', "1.2.3"),
    ('extension:   # the block\n  version: "1.2.3"\n', "1.2.3"),
    ('# a comment\n\nextension:\n\n  # another\n  version: "1.2.3"\n', "1.2.3"),
    ('requires:\n  version: "9.9.9"\nextension:\n  version: "1.2.3"\n', "1.2.3"),
    ('extension:\n  version: "1.2.3"\nrequires:\n  version: "9.9.9"\n', "1.2.3"),
    ('extension:\n  version: "0.1.2-rc.1"\n', "0.1.2-rc.1"),
], ids=["double-quoted", "single-quoted", "bare", "trailing-comment", "block-comment",
        "blank-lines", "another-block-first", "another-block-after", "pre-release"])
def test_the_version_reader_agrees_with_a_yaml_reader_on_each_layout(
        monkeypatch, tmp_path, text, expected):
    manifest_text(monkeypatch, tmp_path, text)

    assert bootstrap.specup_version() == expected
    assert str(yaml.safe_load(text)["extension"]["version"]) == expected, (
        "the case itself is wrong: a YAML reader reads another version")


@pytest.mark.parametrize("text", [
    None,
    "",
    "extension:\n  id: openup\n",
    'requires:\n  version: "9.9.9"\n',
    'extension:\nversion: "9.9.9"\n',
], ids=["no-file", "empty-file", "no-version", "version-in-another-block", "version-not-indented"])
def test_a_manifest_that_holds_no_version_reads_as_unknown_and_never_as_a_wrong_number(
        monkeypatch, tmp_path, text):
    manifest_text(monkeypatch, tmp_path, text)

    assert bootstrap.specup_version() == "unknown"


def test_the_version_line_names_the_command_and_the_version(monkeypatch, tmp_path):
    manifest_text(monkeypatch, tmp_path, 'extension:\n  version: "4.5.6"\n')

    assert bootstrap.version_line("audit.py") == "audit.py (SpecUP 4.5.6)"


def test_the_flag_prints_the_line_and_exits_0_before_a_required_argument_is_checked(capsys):
    parser = argparse.ArgumentParser(prog="demo.py")
    parser.add_argument("--needed", required=True)
    bootstrap.add_version_argument(parser)

    with pytest.raises(SystemExit) as stopped:
        parser.parse_args(["--version"])

    assert stopped.value.code == 0
    captured = capsys.readouterr()
    assert captured.out == f"demo.py (SpecUP {bootstrap.specup_version()})\n"
    assert captured.err == ""


def test_the_flag_is_listed_in_the_help_text(capsys):
    parser = argparse.ArgumentParser(prog="demo.py")
    bootstrap.add_version_argument(parser)

    with pytest.raises(SystemExit):
        parser.parse_args(["--help"])

    assert "--version" in capsys.readouterr().out


def test_the_flag_adds_nothing_to_the_parsed_arguments():
    parser = argparse.ArgumentParser()
    bootstrap.add_version_argument(parser)

    assert vars(parser.parse_args([])) == {}
