"""A command that writes a file never leaves it partly written (NON-FR-CORE-0011).

`test_bootstrap.py` tests the helper. This file tests that the commands use it, in two ways.

An interrupt is raised at the step that replaces the file, inside each command that writes one.
The command must stop with the interrupt, and the file must be as it was before, or absent. The
same call with no interrupt is run first as a control, so that a test cannot pass because the
command never wrote anything. A command that wrote the file in place would not reach that step,
would not be interrupted, and would fail the test.

A scan of the source finds any script that writes a file in another way, by name and not by
guessing: `write_text`, an `open` for writing, a copy, a move. It is tested on small examples, so
that a scan that can find nothing does not pass for one that found nothing.

`init_openup.py` matters most. It never overwrites an authored file, so a template that an
interrupt left half written would be kept as authored content on the next run.

They do NOT test a file that a command only reads, and they do NOT test a directory.
"""

from __future__ import annotations

import ast
import errno
import importlib
import json
import os
import pathlib
import sys

import pytest

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS = REPO_ROOT / "extensions" / "openup" / "scripts" / "python"


def raise_interrupt(*_arguments, **_keywords):
    raise KeyboardInterrupt


def raise_disk_error(*_arguments, **_keywords):
    raise OSError(errno.EIO, "input/output error")


def call(monkeypatch, module: str, argv: list[str], *, replace=None) -> int:
    """Run `module.main()` as a command, with `os.replace` swapped for `replace` if it is given."""
    command = importlib.import_module(module)
    with monkeypatch.context() as patched:
        patched.setattr(sys, "argv", [f"{module}.py", *argv])
        if replace is not None:
            patched.setattr(os, "replace", replace)
        return command.main()


def interrupted(monkeypatch, module: str, argv: list[str]) -> None:
    with pytest.raises(KeyboardInterrupt):
        call(monkeypatch, module, argv, replace=raise_interrupt)


def files(root: pathlib.Path) -> dict[str, bytes]:
    return {str(path.relative_to(root)): path.read_bytes() for path in sorted(root.rglob("*"))
            if path.is_file() and ".git" not in path.relative_to(root).parts}


def strays(root: pathlib.Path) -> list[str]:
    return sorted(str(path.relative_to(root)) for path in root.rglob("*.tmp"))


# --------------------------------------------------------------------------
# The verdict file: --out
# --------------------------------------------------------------------------


def test_an_interrupt_leaves_the_earlier_verdict_in_the_out_file(project, tmp_path, monkeypatch):
    out = tmp_path / "verdict.json"
    out.write_text("an earlier verdict\n")

    interrupted(monkeypatch, "validate_workflows",
                ["--root", str(project.root), "--json", "--out", str(out)])

    assert out.read_text() == "an earlier verdict\n"
    assert strays(tmp_path) == []


def test_the_same_call_without_an_interrupt_replaces_the_verdict(project, tmp_path, monkeypatch):
    out = tmp_path / "verdict.json"
    out.write_text("an earlier verdict\n")

    code = call(monkeypatch, "validate_workflows",
                ["--root", str(project.root), "--json", "--out", str(out)])

    assert code == 0 and json.loads(out.read_text())["status"] == "PASS"


# --------------------------------------------------------------------------
# derive_edges.py --write: the machine-owned store
# --------------------------------------------------------------------------


def test_an_interrupted_derive_leaves_the_store_as_it_was(project, monkeypatch):
    store = project.root / ".specify" / "traceability" / "derived.yaml"
    before = store.read_bytes()

    interrupted(monkeypatch, "derive_edges", ["--root", str(project.root), "--write"])

    assert store.read_bytes() == before
    assert strays(project.root) == []


def test_the_same_derive_without_an_interrupt_rewrites_the_store(project, monkeypatch):
    store = project.root / ".specify" / "traceability" / "derived.yaml"
    before = store.read_bytes()

    assert call(monkeypatch, "derive_edges", ["--root", str(project.root), "--write"]) == 0
    assert store.read_bytes() != before


# --------------------------------------------------------------------------
# render_views.py --write: the generated views
# --------------------------------------------------------------------------


def test_an_interrupted_render_leaves_every_view_as_it_was(project, monkeypatch):
    stale = project.root / ".specify" / "wbs" / "wbs.md"
    stale.write_text("a stale view\n")
    before = files(project.root)

    interrupted(monkeypatch, "render_views", ["--root", str(project.root), "--write"])

    assert files(project.root) == before
    assert strays(project.root) == []


def test_the_same_render_without_an_interrupt_replaces_the_stale_view(project, monkeypatch):
    stale = project.root / ".specify" / "wbs" / "wbs.md"
    stale.write_text("a stale view\n")

    assert call(monkeypatch, "render_views", ["--root", str(project.root), "--write"]) == 0
    assert stale.read_text() != "a stale view\n"


# --------------------------------------------------------------------------
# approve_edge.py: a hand-maintained store, edited in place
# --------------------------------------------------------------------------

APPROVAL = ["--from", "REQ-AUTH-0014", "--relation", "refines", "--to", "BUS-OBJ-0017",
            "--by", "product-owner"]


def test_an_interrupted_approval_leaves_the_store_as_it_was(project, monkeypatch):
    store = project.root / ".specify" / "traceability" / "traceability.yaml"
    before = store.read_bytes()

    interrupted(monkeypatch, "approve_edge", ["--root", str(project.root), *APPROVAL])

    assert store.read_bytes() == before
    assert strays(project.root) == []


def test_the_same_approval_without_an_interrupt_records_it(project, monkeypatch):
    store = project.root / ".specify" / "traceability" / "traceability.yaml"

    assert call(monkeypatch, "approve_edge", ["--root", str(project.root), *APPROVAL]) == 0
    assert "approved_endpoints_hash" in store.read_text()


# --------------------------------------------------------------------------
# init_openup.py: the scaffold never overwrites, so a half file would stay half
# --------------------------------------------------------------------------


def test_an_interrupted_scaffold_leaves_no_file_at_all(tmp_path, monkeypatch):
    root = tmp_path / "fresh"
    root.mkdir()

    interrupted(monkeypatch, "init_openup", ["--root", str(root), "--no-render"])

    assert files(root) == {}, "a file that exists is a file the next run will not replace"
    assert strays(root) == []


def test_a_scaffold_run_again_after_an_interrupt_writes_every_file_whole(tmp_path, monkeypatch):
    import init_openup

    root = tmp_path / "fresh"
    root.mkdir()
    interrupted(monkeypatch, "init_openup", ["--root", str(root), "--no-render"])

    assert call(monkeypatch, "init_openup", ["--root", str(root), "--no-render"]) == 0

    for template, destination in init_openup.SEEDS.items():
        source = init_openup.TEMPLATE_DIR / template
        if source.is_file():
            assert (root / destination).read_text() == source.read_text(), destination
    assert strays(root) == []


# --------------------------------------------------------------------------
# record_override.py: the record that must exist, or the run must stop
# --------------------------------------------------------------------------

VERDICT = {"validator": "gate:GATE-LIFECYCLE_ARCHITECTURE", "status": "FAIL", "checks": [],
           "metrics": {}}


def override_arguments(root: pathlib.Path) -> list[str]:
    (root / "verdict.json").write_text(json.dumps(VERDICT))
    return ["--root", str(root), "--gate", "GATE-LIFECYCLE_ARCHITECTURE",
            "--verdict", "verdict.json", "--run-id", "r1", "--out", str(root / "override.json")]


def test_an_interrupt_leaves_no_override_record_behind(tmp_path, monkeypatch):
    arguments = override_arguments(tmp_path)

    interrupted(monkeypatch, "record_override", arguments)

    assert not (tmp_path / "override.json").exists(), "a half record would read as an override"
    assert strays(tmp_path) == []


def test_the_same_call_without_an_interrupt_records_the_override(tmp_path, monkeypatch):
    arguments = override_arguments(tmp_path)

    assert call(monkeypatch, "record_override", arguments) == 0
    assert json.loads((tmp_path / "override.json").read_text())["verdict"] == VERDICT


def test_a_disk_error_still_ends_the_run_at_exit_2_with_no_record(tmp_path, monkeypatch):
    """An ordinary error at the replacement is a failure to record. The workflow step stops."""
    arguments = override_arguments(tmp_path)

    code = call(monkeypatch, "record_override", arguments, replace=raise_disk_error)

    assert code == 2
    assert not (tmp_path / "override.json").exists() or (
        json.loads((tmp_path / "override.json").read_text()).get("status") == "ERROR"
    ), "no record of an override may exist"
    assert strays(tmp_path) == []


# --------------------------------------------------------------------------
# No script writes a file in any other way
# --------------------------------------------------------------------------

COPIES = {"copy", "copyfile", "copy2", "copytree", "copyfileobj", "move"}
RENAMES = {"rename", "replace", "renames"}


def writes_in_place(source: str) -> list[tuple[int, str]]:
    """The line and the kind of every call in `source` that writes or moves a file."""
    found = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.Call):
            continue
        function = node.func
        name = function.attr if isinstance(function, ast.Attribute) else getattr(function, "id", "")
        owner = function.value.id if (isinstance(function, ast.Attribute)
                                      and isinstance(function.value, ast.Name)) else ""
        if name in {"write_text", "write_bytes", "touch"}:
            found.append((node.lineno, name))
        elif name == "open":
            modes = [keyword.value for keyword in node.keywords if keyword.arg == "mode"]
            modes += node.args[1:2] if isinstance(function, ast.Name) else node.args[:1]
            if any(isinstance(mode, ast.Constant) and isinstance(mode.value, str)
                   and set(mode.value) & set("wax+") for mode in modes):
                found.append((node.lineno, "open for writing"))
        elif owner == "shutil" and name in COPIES:
            found.append((node.lineno, f"shutil.{name}"))
        elif owner == "os" and name in RENAMES:
            found.append((node.lineno, f"os.{name}"))
    return sorted(found)


@pytest.mark.parametrize("source, kind", [
    ("path.write_text('x')", "write_text"),
    ("path.write_bytes(b'x')", "write_bytes"),
    ("path.touch()", "touch"),
    ("open(path, 'w')", "open for writing"),
    ("open(path, mode='a')", "open for writing"),
    ("open(path, 'r+')", "open for writing"),
    ("path.open('w')", "open for writing"),
    ("path.open(mode='x')", "open for writing"),
    ("shutil.copyfile(a, b)", "shutil.copyfile"),
    ("shutil.move(a, b)", "shutil.move"),
    ("os.replace(a, b)", "os.replace"),
    ("os.rename(a, b)", "os.rename"),
])
def test_the_scan_finds_each_way_of_writing_a_file(source, kind):
    assert [found for _, found in writes_in_place(source)] == [kind]


@pytest.mark.parametrize("source", [
    "open(path)", "open(path, 'r')", "open(path, 'rb')", "path.open()", "path.open('r')",
    "path.read_text()", "stream.write('x')", "shutil.which('git')", "os.path.exists(a)",
])
def test_the_scan_leaves_a_read_alone(source):
    assert writes_in_place(source) == []


def test_no_script_writes_a_file_except_through_the_helper():
    offenders = []
    for script in sorted(SCRIPTS.glob("*.py")):
        if script.name == "bootstrap.py":
            continue
        offenders += [f"{script.name}:{line}  {kind}"
                      for line, kind in writes_in_place(script.read_text())]

    assert offenders == [], (
        "write through bootstrap.atomic_write_text, so that an interrupt cannot leave half a "
        "file:\n  " + "\n  ".join(offenders))
