"""The exit-code contract holds for generated inputs, not only the ones somebody thought of.

`test_exit_contract.py` holds the cases a person wrote down. This file asks the question the
other way round: take the good fixture, damage it in a way nobody planned, run a command, and
check what the contract promises whatever the damage was.

The contract, for a command that reports a verdict:

  * the exit code is 0, 1 or 2;
  * nothing on stderr is a Python traceback;
  * under `--json`, stdout is one JSON document;
  * exit 0 means the status is PASS;
  * exit 1 means the status is FAIL, and some check failed;
  * exit 2 means the status is ERROR;
  * the file named by `--out` holds the verdict that stdout holds, whatever the exit code is.
    A stale PASS is planted there first, so a command that wrote nothing is caught.

For the commands that write files or take no verdict, only the first two clauses, the shape of
stdout for `--ids-only`, and one more are checked: when such a command exits 2, the `--out` file
holds an ERROR record. Exit 1 there means the command refused, not that a check failed.

Hypothesis is a required development dependency, installed by `task venv` and `task venv:core`.
The module does not skip without it. A run that quietly did not run the property would look
like a run in which the property held, so a missing Hypothesis is an import error.

The commands run in process, through `runpy`, because a generated example costs a fraction of a
process start. The parity test at the end holds that shortcut honest against a real process.
"""

from __future__ import annotations

import contextlib
import io
import json
import pathlib
import runpy
import shutil
import subprocess
import sys
import tempfile
import traceback
from typing import Any, NamedTuple

import pytest
import yaml
from good_repository import copy_good_repository
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS = REPO_ROOT / "extensions" / "openup" / "scripts" / "python"
GOOD = REPO_ROOT / "tests" / "fixtures" / "good"

# `database=None` keeps Hypothesis from writing a `.hypothesis/` directory into the repository.
# `derandomize=True` makes a failure reproduce on every machine and on every run.
PROPERTY = settings(
    max_examples=100, derandomize=True, deadline=None, database=None, print_blob=False,
    suppress_health_check=[HealthCheck.too_slow, HealthCheck.data_too_large],
)


# --------------------------------------------------------------------------
# Running a command the way a process would end
# --------------------------------------------------------------------------


class Outcome(NamedTuple):
    code: int
    stdout: str
    stderr: str


def run_cli(script: str, *argv: str) -> Outcome:
    """Run one command in process, and end it the way a real process would end.

    `SystemExit` gives the exit code. Any other exception is an uncaught crash, which Python
    reports as a traceback on stderr and exit 1, so that is what is recorded.
    """
    out, err = io.StringIO(), io.StringIO()
    code = 0
    saved = sys.argv
    sys.argv = [script, *argv]
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                runpy.run_path(str(SCRIPTS / script), run_name="__main__")
            except SystemExit as stop:
                if stop.code is None:
                    code = 0
                elif isinstance(stop.code, int):
                    code = stop.code
                else:
                    print(stop.code, file=err)
                    code = 1
            except Exception:  # noqa: BLE001 — recording an uncaught crash is the point
                traceback.print_exc(file=err)
                code = 1
    finally:
        sys.argv = saved
    return Outcome(code, out.getvalue(), err.getvalue())


# --------------------------------------------------------------------------
# The damage
# --------------------------------------------------------------------------

# Path -> the key that holds the list of records, or None for a document that is not a store.
DOCUMENTS: dict[str, str | None] = {
    ".specify/wbs/wbs.yaml": "nodes",
    ".specify/risks/risk-register.yaml": "risks",
    ".specify/traceability/requirements.yaml": "artifacts",
    ".specify/traceability/traceability.yaml": "edges",
    ".specify/traceability/derived.yaml": "edges",
    ".specify/extensions/openup/openup-config.yml": None,
    ".specify/evidence/acceptance-results.json": None,
    ".specify/evidence/security-review.json": None,
    ".specify/evidence/security-validation.json": None,
}
# Files that are text and have no structure to damage in a structured way.
TEXT_FILES = (
    ".specify/governance/approval-matrix.md",
    "specs/001-auth/acceptance/vehicle-auth.feature",
)

RAW_TEXT = (
    "traceability: [unclosed\n",
    "{{{",
    "- a\n b: c",
    "\t\tkey: [\n",
    "&a [*a]\n",
    "key: !!python/object:os.system ls\n",
)


def _read(path: str) -> Any:
    text = (GOOD / path).read_text()
    return json.loads(text) if path.endswith(".json") else yaml.safe_load(text)


def _key_paths(node: Any, prefix: tuple[str, ...] = (), depth: int = 3) -> list[tuple[str, ...]]:
    """Every key path, down to `depth` levels, through the mappings of one document."""
    if not isinstance(node, dict) or depth == 0:
        return []
    found: list[tuple[str, ...]] = []
    for key, value in node.items():
        found.append(prefix + (key,))
        found.extend(_key_paths(value, prefix + (key,), depth - 1))
    return found


# What the good fixture really contains, so that the damage lands on keys the commands read.
KEY_PATHS = {path: _key_paths(_read(path)) for path in DOCUMENTS}
# The top-level keys alone. The loaders read each section of the configuration before anything
# else runs, so a section of the wrong type reaches every command. Drawing from all key paths
# at once buried those few keys among the nested ones.
TOP_PATHS = {path: [key for key in paths if len(key) == 1] for path, paths in KEY_PATHS.items()}
ITEM_KEYS = {
    path: sorted({key for item in _read(path)[listing] for key in item})
    for path, listing in DOCUMENTS.items() if listing
}

# Values of the wrong type come first, because a command that reads a list and finds a string
# is the common crash. Generated values follow, for the shapes nobody listed.
WRONG_TYPES = st.sampled_from([
    None, "", "x", 0, -1, 7, 1.5, True, [], {}, [None], ["x"], [1], [{}], {"a": 1}, {"stores": 5},
])
SCALARS = (st.none() | st.booleans() | st.integers(-3, 3)
           | st.floats(allow_nan=False, allow_infinity=False) | st.text(max_size=8))
VALUES = WRONG_TYPES | st.recursive(
    SCALARS,
    lambda inner: st.lists(inner, max_size=3) | st.dictionaries(st.text(max_size=6), inner, max_size=3),
    max_leaves=5,
)


class Damage(NamedTuple):
    path: str
    kind: str
    key: tuple[str, ...] = ()
    index: int = 0
    value: Any = None


CONFIG = ".specify/extensions/openup/openup-config.yml"
STORES = [path for path, listing in DOCUMENTS.items() if listing]

# Every command reads the configuration and the five stores, so damage there reaches all of
# them. The evidence files and the text files matter to a few commands each. A uniform choice
# spent most of its examples on files that cannot crash anything.
WEIGHTED_PATHS = sorted(DOCUMENTS) + [CONFIG] * 3 + STORES * 2 + list(TEXT_FILES)


@st.composite
def damage(draw) -> Damage:
    """One change to the fixture: delete a file, rewrite it, or damage one key or one field."""
    path = draw(st.sampled_from(WEIGHTED_PATHS))
    if path in TEXT_FILES:
        kind = draw(st.sampled_from(["delete", "raw"]))
        return Damage(path, kind, value=draw(st.text(max_size=40)))

    # Most of the weight is on a single key or a single field, which is where a document that
    # parses but means something else does its harm.
    kinds = ["delete", "raw", "replace"] + ["set-path"] * 4 + (["set-field"] * 4 if DOCUMENTS[path] else [])
    kind = draw(st.sampled_from(kinds))
    if kind == "raw":
        return Damage(path, kind, value=draw(st.text(max_size=40) | st.sampled_from(RAW_TEXT)))
    if kind == "replace":
        return Damage(path, kind, value=draw(VALUES))
    if kind == "set-path":
        unknown = st.lists(st.text(max_size=6), min_size=1, max_size=2).map(tuple)
        key = draw(st.sampled_from(TOP_PATHS[path]) | st.sampled_from(KEY_PATHS[path]) | unknown)
        return Damage(path, kind, key=key, value=draw(VALUES))
    if kind == "set-field":
        field = draw(st.sampled_from(ITEM_KEYS[path]) | st.text(max_size=6))
        return Damage(path, kind, key=(field,), index=draw(st.integers(0, 50)), value=draw(VALUES))
    return Damage(path, kind)


def _write(target: pathlib.Path, value: Any) -> None:
    target.write_text(json.dumps(value) if target.suffix == ".json" else yaml.safe_dump(value))


def _set(container: Any, key: tuple[str, ...], value: Any) -> None:
    """Set the value at a key path. Do nothing when a level on the way is not a mapping."""
    for step in key[:-1]:
        if not isinstance(container, dict) or step not in container:
            return
        container = container[step]
    if isinstance(container, dict):
        container[key[-1]] = value


def apply(root: pathlib.Path, change: Damage) -> None:
    target = root / change.path
    if change.kind == "delete":
        target.unlink(missing_ok=True)
    elif change.kind == "raw":
        target.write_text(change.value)
    elif change.kind == "replace":
        _write(target, change.value)
    else:
        document = _read_from(target)
        if not isinstance(document, dict):
            return
        if change.kind == "set-path":
            _set(document, change.key, change.value)
        else:
            records = document.get(DOCUMENTS[change.path])
            if isinstance(records, list) and records:
                _set(records[change.index % len(records)], change.key, change.value)
        _write(target, document)


def _read_from(target: pathlib.Path) -> Any:
    """The parsed document, or None when it is missing or an earlier damage broke it.

    A key cannot be damaged inside a file that does not parse, so that damage does nothing.
    """
    if not target.is_file():
        return None
    try:
        text = target.read_text()
        return json.loads(text) if target.suffix == ".json" else yaml.safe_load(text)
    except (ValueError, yaml.YAMLError):
        return None


def damaged_copy(changes: list[Damage]) -> tuple[tempfile.TemporaryDirectory, pathlib.Path]:
    workdir = tempfile.TemporaryDirectory()
    root = copy_good_repository(pathlib.Path(workdir.name) / "project")
    for change in changes:
        apply(root, change)
    return workdir, root


# --------------------------------------------------------------------------
# The commands
# --------------------------------------------------------------------------

# Commands that report a verdict. Each takes `--root` and `--json`.
VERDICT_COMMANDS = [
    ("validate_wbs.py", ()),
    ("validate_risk.py", ()),
    ("validate_trace.py", ()),
    ("validate_done.py", ()),
    ("validate_context.py", ()),
    ("validate_approvals.py", ()),
    ("validate_docs.py", ()),
    ("select_work.py", ()),
    ("derive_edges.py", ()),
    ("render_views.py", ()),
    ("audit.py", ()),
    ("evaluate_gate.py", ("--gate", "GATE-LIFECYCLE_OBJECTIVES")),
    ("evaluate_gate.py", ("--gate", "GATE-LIFECYCLE_ARCHITECTURE")),
    ("evaluate_gate.py", ("--gate", "GATE-INITIAL_OPERATIONAL_CAPABILITY")),
    ("evaluate_gate.py", ("--gate", "GATE-PRODUCT_RELEASE")),
]

# Commands that write, or that do not report a verdict. Exit 1 there means "refused".
OTHER_COMMANDS = [
    ("render_views.py", ("--write",)),
    ("derive_edges.py", ("--write",)),
    ("select_work.py", ("--ids-only",)),
    ("impact.py", ("--of", "REQ-AUTH-0014", "--json")),
    ("approve_edge.py", ("--from", "REQ-AUTH-0014", "--relation", "refines",
                         "--to", "BUS-OBJ-0017", "--by", "product-owner")),
    ("init_openup.py", ("--json",)),
]


# A verdict from an earlier run that passed. Planted before every run, so a run that leaves the
# `--out` file alone is a run whose file still says PASS.
STALE = {"validator": "planted", "status": "PASS", "checks": [], "metrics": {"planted": True}}


def has_failed_check(payload: dict[str, Any]) -> bool:
    """A verdict names what failed. The audit does so in `reasons`, the rest in `checks`."""
    if "checks" in payload:
        return any(check.get("status") == "FAIL" for check in payload["checks"])
    return bool(payload.get("reasons"))


@given(command=st.sampled_from(VERDICT_COMMANDS), changes=st.lists(damage(), min_size=1, max_size=3))
@PROPERTY
def test_a_verdict_command_keeps_the_exit_code_contract_whatever_the_damage(command, changes):
    script, extra = command
    workdir, root = damaged_copy(changes)
    with workdir:
        # Outside the project, so that planting the file cannot change what a command reads.
        out = pathlib.Path(workdir.name) / "verdict.json"
        out.write_text(json.dumps(STALE))
        result = run_cli(script, "--root", str(root), "--json", "--out", str(out), *extra)
        written = out.read_text()

    where = f"{script} {' '.join(extra)}".strip()
    assert result.code in (0, 1, 2), f"{where}: exit {result.code}\n{result.stderr}"
    assert "Traceback" not in result.stderr, f"{where}: crashed\n{result.stderr}"
    try:
        payload = json.loads(result.stdout)
    except ValueError:
        pytest.fail(f"{where}: stdout is not one JSON document\n{result.stdout!r}\n{result.stderr}")
    assert json.loads(written) == payload, (
        f"{where}: exit {result.code}, and the --out file does not hold the verdict on stdout\n"
        f"{written}"
    )

    if result.code == 0:
        assert payload["status"] == "PASS", f"{where}: exit 0 with status {payload['status']}"
    elif result.code == 1:
        assert payload["status"] == "FAIL", f"{where}: exit 1 with status {payload['status']}"
        assert has_failed_check(payload), f"{where}: exit 1 and no check failed\n{payload}"
    else:
        assert payload["status"] == "ERROR", f"{where}: exit 2 with status {payload['status']}"
        assert isinstance(payload.get("error"), str), f"{where}: exit 2 and no error message"


@given(command=st.sampled_from(OTHER_COMMANDS), changes=st.lists(damage(), min_size=1, max_size=3))
@PROPERTY
def test_a_writing_command_never_crashes_whatever_the_damage(command, changes):
    script, extra = command
    takes_out = script != "init_openup.py"
    workdir, root = damaged_copy(changes)
    with workdir:
        out = pathlib.Path(workdir.name) / "verdict.json"
        out.write_text(json.dumps(STALE))
        argv = ["--root", str(root), *(["--out", str(out)] if takes_out else []), *extra]
        result = run_cli(script, *argv)
        written = out.read_text()

    where = f"{script} {' '.join(extra)}".strip()
    assert result.code in (0, 1, 2), f"{where}: exit {result.code}\n{result.stderr}"
    assert "Traceback" not in result.stderr, f"{where}: crashed\n{result.stderr}"
    if "--ids-only" in extra:
        assert isinstance(json.loads(result.stdout), list), f"{where}: stdout is not an array"
    if takes_out and result.code == 2:
        record = json.loads(written)
        assert record != STALE and record["status"] == "ERROR", (
            f"{where}: exit 2, and the --out file does not hold an ERROR record\n{written}"
        )


# --------------------------------------------------------------------------
# The shortcut is honest
# --------------------------------------------------------------------------


def test_running_in_process_ends_the_way_a_real_process_ends(tmp_path):
    """The property test above runs commands in process. This is why that is allowed."""
    root = tmp_path / "project"
    shutil.copytree(GOOD, root)
    with (root / ".specify/extensions/openup/openup-config.yml").open("a") as handle:
        handle.write("traceability: [unclosed\n")
    argv = ["--root", str(root), "--gate", "GATE-LIFECYCLE_OBJECTIVES", "--json"]

    in_process = run_cli("evaluate_gate.py", *argv)
    real = subprocess.run([sys.executable, str(SCRIPTS / "evaluate_gate.py"), *argv],
                          capture_output=True, text=True)

    assert in_process.code == real.returncode == 2
    assert unstamped(in_process.stdout) == unstamped(real.stdout)
    assert in_process.stderr == real.stderr


def unstamped(stdout: str) -> dict:
    """The report without its time, which each run takes from its own clock."""
    report = json.loads(stdout)
    assert report.pop("generated_at")
    return report


@pytest.mark.parametrize("source, code, in_stderr", [
    ("raise RuntimeError('boom')", 1, "Traceback"),
    ("import sys\nsys.exit(2)", 2, ""),
    ("import sys\nsys.exit('a message')", 1, "a message"),
    ("print('fine')", 0, ""),
], ids=["uncaught-crash", "exit-2", "exit-with-message", "falls-off-the-end"])
def test_the_harness_sees_a_crash_as_a_real_process_does(tmp_path, source, code, in_stderr):
    """The property test is only as good as its ability to see a crash.

    A harness that reported a crash as exit 0 would make the property pass over code that
    does not hold it.
    """
    script = tmp_path / "probe.py"
    script.write_text(source + "\n")

    outcome = run_cli(str(script))

    assert outcome.code == code
    assert in_stderr in outcome.stderr
