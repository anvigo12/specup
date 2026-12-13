"""Shared core for the SpecUP validators.

Loads the governed graph from the filesystem, indexes it, and provides the verdict
types every validator emits. ID patterns and the relation vocabulary are read out of
the JSON Schemas rather than restated here, so ID-GRAMMAR.md and the schemas stay the
single source of truth (specup.md s4: the filesystem is the authority).

Every validator built on this module obeys the same CLI contract:

    stdout   a JSON verdict (with --json) or a human-readable report
    --out    the same verdict, written to a file, whatever the exit code is
    exit 0   PASS
    exit 1   FAIL - a governance invariant was violated
    exit 2   ERROR - the run could not be evaluated

The dual contract is what lets one script serve both an AI agent (which reads the
JSON) and a workflow ``shell`` step (which branches on the exit code).

A run that ends with exit 2 replaces the `--out` file with an ERROR record, so a file read
after the run never describes an earlier run (NON-FR-CORE-0003).

Every verdict carries an envelope that says which commit, which configuration and which version
of SpecUP produced it, and when (NON-FR-CORE-0005 to NON-FR-CORE-0009). Two records are written
before a project root or a YAML reader exists, and they carry none.

Every command accepts `--version`, which prints the SpecUP version and exits 0
(NON-FR-CORE-0012). Every file a command writes is written whole or not at all
(NON-FR-CORE-0011). `bootstrap` does both, because neither may need PyYAML.
"""

from __future__ import annotations

import argparse
import contextlib
import datetime
import fnmatch
import functools
import glob
import hashlib
import json
import os
import pathlib
import re
import subprocess
import sys
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Iterator, NoReturn

from bootstrap import add_version_argument, atomic_write_text, specup_version, version_line

# --------------------------------------------------------------------------
# Reporting that needs nothing but the standard library
# --------------------------------------------------------------------------
#
# These sit above the PyYAML import on purpose. A missing PyYAML is the commonest reason a run
# cannot be evaluated, and it ends the run at import time, before anything below this block
# exists. A run that ends that way must still replace the file named by `--out`.


def write_out(path: str | None, payload: dict[str, Any]) -> None:
    """Persist a verdict to disk as durable evidence.

    A workflow cannot capture stdout with `tee` without destroying the exit code the
    pipeline depends on, so writing the file is the validator's job, not the shell's.
    The file is written whole or not at all (NON-FR-CORE-0011): an interrupt leaves the file
    that was there before, and never half of the new one.
    """
    if not path:
        return
    atomic_write_text(path, json.dumps(payload, indent=2) + "\n")


def write_error_record(path: str | None, payload: dict[str, Any]) -> None:
    """Replace the `--out` file with an ERROR record. Report a failed write, and never raise.

    Implements NON-FR-CORE-0003. A reporter that can crash would turn the one path that must
    exit 2 into an uncaught exception, which exits 1. Does NOT retry or choose another path:
    when the file cannot be written, the operator is told on stderr and the exit code stands.
    """
    try:
        write_out(path, payload)
    except OSError as exc:
        print(f"ERROR: could not write the verdict to --out: {exc}", file=sys.stderr)


def _out_argument(argv: list[str]) -> str | None:
    """Find the `--out` value in an argument list, without argparse.

    Used when argparse itself has failed, so its own result is not there to read. Matches
    `--out PATH` and `--out=PATH` only, and returns None for anything else.
    """
    for index, item in enumerate(argv):
        if item == "--out" and index + 1 < len(argv):
            return argv[index + 1]
        if item.startswith("--out="):
            return item[len("--out="):]
    return None


try:
    import yaml
except ImportError:
    # `--version` is answered even here: a person with a broken install asks which version it
    # is, and a command that cannot say has not met NON-FR-CORE-0012.
    if "--version" in sys.argv[1:]:
        print(version_line(pathlib.Path(sys.argv[0]).name or "openup"))
        raise SystemExit(0)
    _MISSING = "PyYAML is required. Start this script with run.sh, which gives it the packages"
    print(f"ERROR: {_MISSING}", file=sys.stderr)
    write_error_record(_out_argument(sys.argv[1:]), {
        "validator": pathlib.Path(sys.argv[0]).name or "openup", "status": "ERROR",
        "error": _MISSING,
    })
    raise SystemExit(2)

SCHEMA_DIR = pathlib.Path(__file__).resolve().parent.parent.parent / "schemas"

PASS, FAIL, WARN, SKIP = "PASS", "FAIL", "WARN", "SKIP"

# $defs keys whose derived name does not match the artifactType enum.
_TYPE_OVERRIDES = {"wbs": "wbs-node", "adr": "architecture-decision"}


class GraphError(Exception):
    """The graph could not be loaded. Maps to exit code 2, never to a FAIL verdict —
    a missing file is an operator error, not a governance violation."""


# --------------------------------------------------------------------------
# Verdicts
# --------------------------------------------------------------------------


@dataclass
class Check:
    id: str
    status: str
    message: str
    evidence: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "status": self.status,
            "message": self.message,
            "evidence": self.evidence,
        }


@dataclass
class Verdict:
    validator: str
    checks: list[Check] = field(default_factory=list)
    metrics: dict[str, Any] = field(default_factory=dict)

    def add(self, check_id: str, status: str, message: str, evidence: Iterable[str] = ()) -> None:
        self.checks.append(Check(check_id, status, message, sorted(set(evidence))))

    def ok(self, check_id: str, message: str) -> None:
        self.add(check_id, PASS, message)

    def fail(self, check_id: str, message: str, evidence: Iterable[str] = ()) -> None:
        self.add(check_id, FAIL, message, evidence)

    def warn(self, check_id: str, message: str, evidence: Iterable[str] = ()) -> None:
        self.add(check_id, WARN, message, evidence)

    @property
    def status(self) -> str:
        return FAIL if any(c.status == FAIL for c in self.checks) else PASS

    @property
    def exit_code(self) -> int:
        return 1 if self.status == FAIL else 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "validator": self.validator,
            "status": self.status,
            "checks": [c.to_dict() for c in self.checks],
            "metrics": self.metrics,
        }

    def render(self) -> str:
        lines = [f"{self.validator}: {self.status}", "=" * (len(self.validator) + len(self.status) + 2)]
        for check in self.checks:
            if check.status == PASS:
                continue
            lines.append(f"  [{check.status}] {check.id}  {check.message}")
            lines.extend(f"           - {item}" for item in check.evidence[:10])
            if len(check.evidence) > 10:
                lines.append(f"           ... {len(check.evidence) - 10} more")
        if self.metrics:
            lines.append("")
            lines.extend(f"  {k}: {v}" for k, v in self.metrics.items())
        passed = sum(1 for c in self.checks if c.status == PASS)
        lines.append(f"\n  {passed}/{len(self.checks)} checks passed")
        return "\n".join(lines)


def record(verdict: Verdict, check_id: str, failures: list[str], ok_message: str) -> None:
    """Record one check: FAIL listing every violation, or PASS with the reason it held.

    The shape every validator wants. It lived as an identical private copy in four of them
    until a fifth was needed; a helper duplicated once is a convenience, duplicated five times
    it is four places for the failure message to drift apart.

    Does NOT decide severity. A check that should warn rather than fail calls `record_warning`,
    and the choice between them is a governance decision made per check id, never a default.
    """
    if failures:
        verdict.fail(check_id, f"{len(failures)} violation(s)", failures)
    else:
        verdict.ok(check_id, ok_message)


def record_warning(verdict: Verdict, check_id: str, problems: list[str], ok_message: str) -> None:
    """Record one check as a WARN rather than a FAIL, so it never changes the exit code.

    The governing principle, from the operating manual: **a missing thing warns; a misleading
    thing fails.** A gap someone has not filled in yet should not stop an existing project's
    first audit; a statement that actively misleads an agent must.

    Use this only where that argument holds and is written down next to the check. A warning
    chosen to keep a run green is the defect the gates exist to reject.
    """
    if problems:
        verdict.warn(check_id, f"{len(problems)} gap(s)", problems)
    else:
        verdict.ok(check_id, ok_message)


def emit(verdict: Verdict, as_json: bool, out: str | None = None, root: str | None = None) -> int:
    """Print a verdict in the requested form and return the process exit code.

    With a `root`, the JSON verdict carries the envelope of that project. The text report does
    not: it is for a person at a terminal, and the file named by `--out` is the evidence.
    """
    payload = verdict.to_dict()
    if root is not None:
        payload.update(envelope(root))
    write_out(out, payload)
    print(json.dumps(payload, indent=2) if as_json else verdict.render())
    return verdict.exit_code


class _Parser(argparse.ArgumentParser):
    """An argument parser that records its own failure in the `--out` file before it exits.

    argparse ends a run it cannot parse with exit 2, which is a run that could not be
    evaluated, so the rule that covers every other exit 2 covers this one (NON-FR-CORE-0003).
    Does NOT change what argparse prints or the exit code.
    """

    def error(self, message: str) -> NoReturn:
        write_error_record(_out_argument(sys.argv[1:]), {
            "validator": self.prog, "status": "ERROR", "error": message,
        })
        super().error(message)


def base_parser(description: str) -> argparse.ArgumentParser:
    """The parser every validator starts from: `--root`, `--json`, `--out` and `--version`."""
    parser = _Parser(description=description)
    parser.add_argument("--root", default=".", help="project root (default: cwd)")
    parser.add_argument("--json", action="store_true", help="emit a JSON verdict on stdout")
    parser.add_argument("--out", default=None, metavar="PATH",
                        help="also write the JSON verdict here, as durable evidence")
    add_version_argument(parser)
    return parser


def _fail_to_evaluate(args: Any, validator: str, message: str, *, internal: bool,
                      where: str | None, stdout_on_error: str | None) -> int:
    """Report that a run could not be evaluated, and return exit code 2.

    The ERROR record goes to `--out` first, so the file a workflow step reads afterwards
    describes THIS run and not an earlier one (NON-FR-CORE-0003).
    """
    payload: dict[str, Any] = {"validator": validator, "status": "ERROR", "error": message}
    if getattr(args, "root", None) is not None:
        payload.update(envelope(args.root))
    if internal:
        payload["internal"] = True
        if where:
            payload["where"] = where
    write_error_record(getattr(args, "out", None), payload)
    if stdout_on_error is not None:
        print(stdout_on_error)
        print(f"ERROR: {message}", file=sys.stderr)
    elif getattr(args, "json", False):
        print(json.dumps(payload, indent=2))
    else:
        print(f"ERROR: {message}", file=sys.stderr)
    return 2


def guarded(work: Callable[[], int], args: Any, validator: str, *,
            stdout_on_error: str | None = None) -> int:
    """Run `work` and return its exit code. Turn every failure to evaluate into exit code 2.

    Implements NON-FR-CORE-0002 and NON-FR-CORE-0003. Exit 1 means a governance FAIL and
    nothing else, so this function never lets a crash leave the process as an uncaught
    exception, which Python reports as exit 1. A `GraphError` is a deliberate refusal and keeps
    its own message. Any other exception is a defect or an input nobody anticipated, and is
    reported as `internal: true`, with the exception type and the one line that raised it.
    Every one of them ends by replacing the `--out` file with an ERROR record.

    Does NOT print a traceback: a stack trace in a verdict that is committed as evidence leaks
    local paths and says nothing a person can act on. Does NOT catch `SystemExit` or
    `KeyboardInterrupt`, so an argument error and an interrupt keep their normal meaning.

    `stdout_on_error` replaces the JSON on stdout for a caller whose stdout must stay
    parseable as something else, such as the bare array `select_work.py --ids-only` prints.
    """
    try:
        return work()
    except GraphError as exc:
        return _fail_to_evaluate(args, validator, str(exc), internal=False, where=None,
                                 stdout_on_error=stdout_on_error)
    # openup: escape — exit 1 must mean a governance FAIL (NON-FR-CORE-0002). An uncaught
    # exception exits 1, so the catch is as wide as the contract; the exception type and the
    # raising line reach the verdict, and nothing is discarded.
    except Exception as exc:
        raised = exc.__traceback__
        while raised is not None and raised.tb_next is not None:
            raised = raised.tb_next
        where = (f"{pathlib.Path(raised.tb_frame.f_code.co_filename).name}:{raised.tb_lineno}"
                 if raised is not None else None)
        return _fail_to_evaluate(args, validator, f"{type(exc).__name__}: {exc}", internal=True,
                                 where=where, stdout_on_error=stdout_on_error)


def run(main_fn, parser: argparse.ArgumentParser) -> int:
    """Run a validator main so any failure to evaluate becomes exit 2, never a misleading FAIL."""
    args = parser.parse_args()
    return guarded(
        lambda: emit(main_fn(args), args.json, getattr(args, "out", None),
                     getattr(args, "root", None)),
        args, parser.prog)


def write_then_report(write: Callable[[Any], int], report: Callable[[Any], Verdict],
                      parser: argparse.ArgumentParser) -> int:
    """Write the files, then give a verdict on them when `--json` or `--out` asks for one.

    What `write` prints goes to stderr with `--json`, so stdout holds the verdict and nothing else.
    With neither flag the exit code is the write's, and nothing is judged.
    """
    args = parser.parse_args()

    def work() -> int:
        with contextlib.redirect_stdout(sys.stderr if args.json else sys.stdout):
            return write(args)

    code = guarded(work, args, parser.prog)
    return code if code or not (args.json or args.out) else run(report, parser)


# --------------------------------------------------------------------------
# Grammar, loaded from the schemas
# --------------------------------------------------------------------------


def _camel_to_kebab(name: str) -> str:
    return re.sub(r"(?<!^)(?=[A-Z])", "-", name).lower()


class Grammar:
    """ID patterns and the relation vocabulary, read from artifact.schema.json."""

    def __init__(self, schema_dir: pathlib.Path = SCHEMA_DIR):
        try:
            schema = json.loads((schema_dir / "artifact.schema.json").read_text())
        except OSError as exc:
            raise GraphError(f"cannot read artifact.schema.json: {exc}") from exc
        defs = schema["$defs"]

        self.patterns: dict[str, re.Pattern[str]] = {}
        for key, body in defs.items():
            if not key.endswith("Id") or "pattern" not in body:
                continue
            stem = _camel_to_kebab(key[:-2])
            self.patterns[_TYPE_OVERRIDES.get(stem, stem)] = re.compile(body["pattern"])

        self.relations: list[str] = defs["relation"]["enum"]
        self.states: list[str] = defs["governanceState"]["enum"]
        self.provenance: list[str] = defs["provenance"]["enum"]
        self.phases: list[str] = defs["phase"]["enum"]
        self._source_path = re.compile(defs["sourcePath"]["pattern"])

    def type_of(self, identifier: str) -> str | None:
        """Return the artifact type for an id, or 'source-artifact' for a path."""
        for artifact_type, pattern in self.patterns.items():
            if pattern.match(identifier):
                return artifact_type
        if "/" in identifier or "." in identifier:
            if self._source_path.match(identifier):
                return "source-artifact"
        return None

    def is_requirement(self, identifier: str) -> bool:
        return self.type_of(identifier) in {"requirement", "non-functional-requirement"}


# Inverse relations. Stored edges are active voice; inverses are derived at load time
# and never written to disk (ID-GRAMMAR.md s2).
INVERSE = {
    "refines": "refined-by",
    "contains": "contained-by",
    "implements": "implemented-by",
    "verifies": "verified-by",
    "executes": "executed-by",
    "tests": "tested-by",
    "conforms-to": "conformed-by",
    "validates": "validated-by",
    "mitigates": "mitigated-by",
    "evidences": "evidenced-by",
    "depends-on": "depended-on-by",
    "belongs-to": "owns",
    "approves": "approved-by",
    "supersedes": "superseded-by",
}

# Relations that must not contain a cycle.
ACYCLIC = ("contains", "refines", "depends-on", "supersedes")


# --------------------------------------------------------------------------
# WBS id helpers
# --------------------------------------------------------------------------


def wbs_segments(wbs_id: str) -> list[str]:
    return wbs_id[len("WBS-"):].split(".")


def wbs_level(wbs_id: str) -> int:
    """The level IS the segment count — the id encodes its own position (s15)."""
    return len(wbs_segments(wbs_id))


def wbs_parent_id(wbs_id: str) -> str | None:
    segments = wbs_segments(wbs_id)
    return f"WBS-{'.'.join(segments[:-1])}" if len(segments) > 1 else None


# --------------------------------------------------------------------------
# Config
# --------------------------------------------------------------------------

# Never inside the traceability perimeter, whatever the config says. These are the governance
# layer (s7, s9), not implementation: an AGENTS.md seeded into a source tree is not a file that
# needs an edge to a requirement. This is hard-coded rather than a config default because an
# exclude list REPLACES rather than merges, so a project carrying its own list would start
# failing backward coverage the moment it adopted the context hierarchy — a check punishing
# the very thing another part of the design asks for.
GOVERNANCE_FILES = ("AGENTS.md", "index.md", "SKILL.md")

DEFAULT_CONFIG: dict[str, Any] = {
    "lifecycle": {"phase": "INCEPTION", "iteration": None},
    "wbs": {"depth_policy": "semantic", "never_terminal_above": 3, "max_children_warn": 25,
            "store": ".specify/wbs/wbs.yaml"},
    "risk": {"high_exposure_threshold": 0.40, "critical_exposure_threshold": 0.65,
             "require_residual_reduction": True, "store": ".specify/risks/risk-register.yaml"},
    "artifacts": {"stores": [".specify/traceability/requirements.yaml", "specs/*/artifacts.yaml"]},
    "traceability": {
        "stores": [".specify/traceability/traceability.yaml", "specs/*/traceability/matrix.yaml",
                   ".specify/traceability/derived.yaml"],
        "perimeter": {"include": ["src/**"], "exclude": []},
        "coverage_thresholds": {"forward": 1.00, "backward": 0.95},
        "baseline_min_provenance": "approved",
    },
    "gherkin": {"features_glob": "specs/*/acceptance/**/*.feature",
                "require_ac_tag": True, "require_requirement_tag": True,
                "require_scenario_per_ac": True},
    "testing": {"stem_suffixes": [".test", ".spec", "_test", "_spec", "-test", "Test"],
                "stem_prefixes": ["test_", "test-"]},
    "gates": {},
    "audit": {"fail_on": []},
}


def _deep_merge(base: dict, overlay: dict) -> dict:
    out = dict(base)
    for key, value in overlay.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = value
    return out


def config_file(root: pathlib.Path) -> pathlib.Path | None:
    """The one configuration file a project is read with, or None when it has none.

    The project copy under `.specify/extensions/openup/` wins over the product copy under
    `extensions/openup/`. Does NOT look for any other file. `load_config` and the envelope of
    a verdict both ask here, so the file that decided a verdict is the file the verdict names.
    """
    for candidate in (
        root / ".specify" / "extensions" / "openup" / "openup-config.yml",
        root / "extensions" / "openup" / "openup-config.yml",
    ):
        if candidate.is_file():
            return candidate
    return None


def _config_schema() -> dict[str, Any]:
    """The configuration schema, read with the standard library. Raise GraphError if it cannot be."""
    try:
        return json.loads((SCHEMA_DIR / "config.schema.json").read_text())
    except (OSError, ValueError) as exc:
        raise GraphError(f"cannot read config.schema.json: {exc}") from exc


def unknown_keys(document: Any, schema: dict[str, Any],
                 path: str = "") -> list[tuple[str, list[str]]]:
    """Every key of `document` that `schema` does not name, with the keys that are allowed there.

    Implements NON-FR-CORE-0010. It reads `properties` and `additionalProperties` of a JSON
    Schema and nothing else, so it needs no library beyond the standard one. A key is unknown
    when its mapping forbids extras and does not name it. Does NOT check a value's type, and
    does NOT descend into a value that is not a mapping: the code that reads the value finds
    that, and a schema that names only keys is the one the maintainer approved.
    """
    if not isinstance(document, dict) or not isinstance(schema, dict):
        return []
    named = schema.get("properties", {})
    extra = schema.get("additionalProperties", True)
    found: list[tuple[str, list[str]]] = []
    for key, value in document.items():
        dotted = f"{path}.{key}" if path else str(key)
        if key in named:
            child = named[key]
        elif isinstance(extra, dict):
            child = extra
        elif extra is False:
            found.append((dotted, sorted(str(name) for name in named)))
            continue
        else:
            continue
        found += unknown_keys(value, child, dotted)
    return found


def load_config(root: pathlib.Path) -> dict[str, Any]:
    """Merge the defaults with ONE configuration file. Read no other layer.

    Implements NON-FR-CORE-0004 and NON-FR-CORE-0010. The file is the one `config_file` names. A
    machine-local file such as `openup-config.local.yml` is not read, whatever it holds. Before
    this, such a file could replace the conditions of a gate with an empty list, and the gate
    passed. Nobody reviewed the file, because it was not tracked, and a continuous-integration
    run never saw it.

    A key that `config.schema.json` does not name ends the run with a GraphError, exit 2, and the
    id CFG-001. Before this, `high_exposure_treshold: 0.99` was ignored in silence and the
    threshold stayed at 0.4. Does NOT warn about a stray local file, because nothing reads it,
    and does NOT check the type of a value.
    """
    found = config_file(root)
    if found is None:
        return DEFAULT_CONFIG
    document = load_yaml(found)
    unknown = unknown_keys(document, _config_schema())
    if unknown:
        raise GraphError(f"{found}: CFG-001: " + "; ".join(
            f"unknown configuration key `{dotted}` (the keys allowed there are: "
            f"{', '.join(allowed) or 'none'})" for dotted, allowed in unknown))
    return _deep_merge(DEFAULT_CONFIG, document)


# --------------------------------------------------------------------------
# git, and the envelope every verdict carries
# --------------------------------------------------------------------------

VERDICT_SCHEMA_VERSION = "1.0"


class GitUnavailable(GraphError):
    """git is needed to answer a question and is not usable here.

    A GraphError subclass on purpose: `guarded()` turns it into exit 2. A run that needs git and
    cannot have it has produced no verdict, and saying so is different from saying that the
    project failed. A gate lets this one end the run, where it fails the one condition for any
    other GraphError.
    """


# Settings that git takes from a file in the user's home with no key naming it, switched off.
_NO_USER_FILES = ("-c", f"core.excludesFile={os.devnull}", "-c", f"core.attributesFile={os.devnull}")


def git_environment() -> dict[str, str]:
    """The environment for a git call: this one, with no setting of the user or the machine.

    Implements NON-FR-CORE-0014. Every `GIT_*` variable is dropped, because a hook sets `GIT_DIR`
    and a shell may set settings of its own. The global and the system configuration are switched
    off. A `safe.directory` that the caller passed in `GIT_CONFIG_KEY_n` is kept, because a
    container needs it and it changes no answer. Does NOT switch off `.git/config`, and needs git
    2.32 or later to switch off the global file.
    """
    kept = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    kept.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
    allowed = [os.environ.get(f"GIT_CONFIG_VALUE_{index}", "")
               for index in range(int(os.environ.get("GIT_CONFIG_COUNT") or 0))
               if os.environ.get(f"GIT_CONFIG_KEY_{index}", "").lower() == "safe.directory"]
    for index, value in enumerate(allowed):
        kept[f"GIT_CONFIG_KEY_{index}"] = "safe.directory"
        kept[f"GIT_CONFIG_VALUE_{index}"] = value
    if allowed:
        kept["GIT_CONFIG_COUNT"] = str(len(allowed))
    return kept


def git(root: pathlib.Path | str, *args: str, needed_for: str,
        text: bool = True, env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    """Run git in `root`. Raise GitUnavailable when the binary is missing or does not answer.

    `needed_for` ends the message, as in "git is not on PATH, and an approval declares a commit".
    Replacement refs are not followed: `git replace` is a local ref that changes which object a
    commit id names, so a stale record read as current and an unsigned commit read as signed.
    Pass `text=False` to read bytes, which a caller that reads file names must do: text mode
    rewrites a carriage return in a name. `env` adds variables to `git_environment()`, for one
    caller that needs more than it does.
    Does NOT judge the return code: a caller decides what a failing command means, because "this
    is not a repository" is an answer for one caller and a fault for another.
    """
    try:
        return subprocess.run(["git", "--no-replace-objects", *_NO_USER_FILES, "-C", str(root), *args],
                              capture_output=True, text=text, timeout=30,
                              env={**git_environment(), **(env or {})})
    except FileNotFoundError as exc:
        raise GitUnavailable(f"git is not on PATH, and {needed_for}") from exc
    except subprocess.TimeoutExpired as exc:
        raise GitUnavailable(f"git did not answer within 30s: {' '.join(args)}") from exc
    except OSError as exc:
        raise GitUnavailable(f"git could not run: {exc}") from exc


def git_state(root: pathlib.Path | str) -> tuple[str | None, bool | None]:
    """The commit at HEAD, and whether `root` holds changes that were not committed.

    Returns (None, None) when git cannot say: no binary, not a repository, or no commit yet.
    A change counts when it is staged, unstaged or untracked, because an overlay that was never
    committed changes a run while no tracked file changes. Ignored files do not count.
    Does NOT raise: a verdict states what it could not learn, and the run goes on.
    """
    try:
        head = git(root, "rev-parse", "HEAD", needed_for="a verdict names a commit")
        if head.returncode != 0:
            return None, None
        status = git(root, "status", "--porcelain", "--", ".", needed_for="a verdict names a commit")
    except GitUnavailable:
        return None, None
    if status.returncode != 0:
        return None, None
    return head.stdout.strip(), bool(status.stdout.strip())


def envelope(root: pathlib.Path | str) -> dict[str, Any]:
    """What every verdict states about the run that produced it.

    Implements NON-FR-CORE-0005 to NON-FR-CORE-0009: the commit, whether the working tree held
    uncommitted changes, the configuration files that were read, one digest of them, the
    SpecUP version, the schema version of this envelope, and the time of the run. The digest is
    the SHA-256 of the bytes of those files joined in the order listed, so with one file it is the
    digest `sha256sum` prints for it. With none, it is the digest of no bytes.

    Does NOT raise, and does NOT run anything but git. A field it cannot learn is `None`.
    """
    base = pathlib.Path(root).resolve()
    commit, dirty = git_state(base)
    found = config_file(base)
    files: list[str] = []
    content = b""
    digest: str | None = None
    try:
        if found is not None:
            content = found.read_bytes()
            files = [found.relative_to(base).as_posix()]
        digest = hashlib.sha256(content).hexdigest()
    except OSError:
        digest = None
    return {
        "schema_version": VERDICT_SCHEMA_VERSION,
        "specup_version": specup_version(),
        "git_commit": commit,
        "git_dirty": dirty,
        "config_files": files,
        "config_sha256": digest,
        "generated_at": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }


# --------------------------------------------------------------------------
# Graph
# --------------------------------------------------------------------------


@dataclass
class Edge:
    """One stored relation.

    Every field the schema allows is carried here. That is not tidiness: a loader that
    drops fields is a projection, and validating a projection against the schema checks
    a document nobody wrote (which is exactly how `approved` became unusable — the schema
    demanded the fields the loader had just discarded).
    """

    from_id: str
    relation: str
    to_id: str
    provenance: str
    status: str = "active"
    source_file: str | None = None
    evidence: list[str] = field(default_factory=list)
    derived_by: str | None = None
    edge_id: str | None = None
    approval: dict[str, Any] | None = None
    approved_endpoints_hash: str | None = None
    note: str | None = None

    @property
    def triple(self) -> tuple[str, str, str]:
        return (self.from_id, self.relation, self.to_id)

    def __str__(self) -> str:
        return f"{self.from_id} --{self.relation}--> {self.to_id}"


def load_yaml(path: pathlib.Path) -> dict[str, Any]:
    """Read one YAML file as a mapping, or raise a GraphError that names the file.

    Used for every store and for the configuration, so an unreadable file, invalid YAML and a
    document that is not a mapping all end as exit 2 with the same kind of message.
    """
    try:
        data = yaml.safe_load(path.read_text())
    except yaml.YAMLError as exc:
        raise GraphError(f"{path}: invalid YAML: {exc}") from exc
    except (OSError, UnicodeDecodeError) as exc:
        raise GraphError(f"{path}: cannot read: {exc}") from exc
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise GraphError(f"{path}: expected a mapping at the top level")
    return data


def _records(document: dict[str, Any], key: str, rel: str, kind: str) -> list[dict[str, Any]]:
    """Return the list of mappings under `key`, or raise a GraphError that names the offender.

    A missing or empty key is an empty list. Anything else that is not a list of mappings is
    refused here, with the file, the key and the index, because every loader below calls
    `.get()` on each entry and a string or a number would crash with no useful message.
    """
    items = document.get(key)
    if items is None:
        return []
    if not isinstance(items, list):
        raise GraphError(
            f"{rel}: `{key}` must be a list of {kind} mappings, found {type(items).__name__}"
        )
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            raise GraphError(
                f"{rel}: `{key}[{index}]` must be a {kind} mapping, found {type(item).__name__}"
            )
    return items


def inside(root: pathlib.Path, named: str) -> pathlib.Path:
    """The path that the configuration names, or a GraphError when it leaves the project.

    A store outside the project is in no commit, so nobody reviews an edit to it. Does NOT follow
    a symbolic link.
    """
    path = pathlib.PurePath(named)
    if path.is_absolute() or ".." in path.parts:
        raise GraphError(f"the configuration names {named!r}, which is absolute or holds `..`, so it can be "
                         f"outside the project")
    return root / path


def expand_paths(root: pathlib.Path, patterns: Iterable[str]) -> Iterator[pathlib.Path]:
    for pattern in patterns:
        inside(root, pattern)
        if any(ch in pattern for ch in "*?["):
            for match in sorted(glob.glob(str(root / pattern), recursive=True)):
                path = pathlib.Path(match)
                if path.is_file():
                    yield path
        else:
            path = root / pattern
            if path.is_file():
                yield path


class Graph:
    """The governed graph, loaded from the filesystem and indexed for traversal."""

    def __init__(self, root: pathlib.Path, config: dict[str, Any], grammar: Grammar):
        self.root = root
        self.config = config
        self.grammar = grammar

        self.wbs: dict[str, dict] = {}
        self.risks: dict[str, dict] = {}
        self.artifacts: dict[str, dict] = {}
        self.edges: list[Edge] = []
        self.duplicate_edges: list[Edge] = []
        self.wbs_doc: dict[str, Any] = {}
        self.loaded_files: list[str] = []
        # Relative path -> the traceability document exactly as parsed. Schema checks run
        # against these, never against anything rebuilt from the Edge objects.
        self.raw_stores: dict[str, dict] = {}

        self._load_wbs()
        self._load_risks()
        self._load_artifacts()
        self._load_edges()
        self._index()

    # -- loading ----------------------------------------------------------

    def _rel(self, path: pathlib.Path) -> str:
        try:
            return str(path.relative_to(self.root))
        except ValueError:
            return str(path)

    def _register(self, store: dict[str, dict], declared_in: dict[str, str],
                  identifier: str | None, item: dict, kind: str, rel: str) -> None:
        """Add one item to a store, refusing a missing or duplicated id.

        Both refusals are GraphError — exit 2, "cannot evaluate" — rather than a FAIL check,
        and deliberately so. A store declaring `REQ-AUTH-0014` twice does not describe a graph
        that violates a policy; it describes no graph at all, because every downstream check
        would be computing over whichever of the two happened to load last. Reporting that as
        a governance failure would claim the graph was read and found wanting, when the truth
        is that the loader silently discarded half of what was written.

        An id is a name, and two things cannot share one. This is the single place that holds
        for all three stores: the WBS enforced it from the start while artifacts and risks
        overwrote in silence, which meant the most-edited store in the system was the one
        where a collision cost you a requirement and said nothing.
        """
        if not identifier:
            # Name the entry by whatever it does carry. The commonest cause is a typo'd `id:`
            # key, and "one of your 200 artifacts has no id" is not a finding anyone can act on.
            hint = item.get("title") or item.get("name")
            raise GraphError(f"{rel}: {kind} with no id" + (f" ({hint!r})" if hint else ""))
        if identifier in store:
            first = declared_in[identifier]
            where = f"already declared in {first}" if first != rel else "declared twice here"
            raise GraphError(
                f"{rel}: duplicate {kind} {identifier} — {where}. An id names exactly one "
                f"artifact for its whole life; supersede it, never reuse it."
            )
        declared_in[identifier] = rel
        store[identifier] = item

    def _load_wbs(self) -> None:
        path = inside(self.root, self.config["wbs"].get("store", ".specify/wbs/wbs.yaml"))
        if not path.is_file():
            return
        self.wbs_doc = load_yaml(path)
        rel = self._rel(path)
        self.loaded_files.append(rel)
        declared_in: dict[str, str] = {}
        for node in _records(self.wbs_doc, "nodes", rel, "WBS node"):
            self._register(self.wbs, declared_in, node.get("id"), node, "WBS node", rel)

    def _load_risks(self) -> None:
        path = inside(self.root, self.config["risk"].get("store", ".specify/risks/risk-register.yaml"))
        if not path.is_file():
            return
        rel = self._rel(path)
        self.loaded_files.append(rel)
        declared_in: dict[str, str] = {}
        for risk in _records(load_yaml(path), "risks", rel, "risk"):
            self._register(self.risks, declared_in, risk.get("id"), risk, "risk", rel)

    def _load_artifacts(self) -> None:
        # Artifacts are the only store that spans several files — specs/*/artifacts.yaml all
        # merge into the same graph — so this map lives outside the loop. Two features
        # independently reaching for REQ-AUTH-0001 is the natural collision here, not an
        # exotic one, and an error naming only the second file leaves the reader hunting for
        # the first.
        declared_in: dict[str, str] = {}
        for path in expand_paths(self.root, self.config["artifacts"]["stores"]):
            rel = self._rel(path)
            self.loaded_files.append(rel)
            doc = load_yaml(path)
            for artifact in _records(doc, "artifacts", rel, "artifact"):
                artifact.setdefault("source", rel)
                self._register(self.artifacts, declared_in, artifact.get("id"), artifact,
                               "artifact", rel)

    def _load_edges(self) -> None:
        seen: dict[tuple[str, str, str], Edge] = {}
        for path in expand_paths(self.root, self.config["traceability"]["stores"]):
            rel = self._rel(path)
            self.loaded_files.append(rel)
            doc = load_yaml(path)
            self.raw_stores[rel] = doc
            for raw in _records(doc, "edges", rel, "edge"):
                edge = Edge(
                    from_id=raw.get("from", ""),
                    relation=raw.get("relation", ""),
                    to_id=raw.get("to", ""),
                    provenance=raw.get("provenance", "asserted"),
                    status=raw.get("status", "active"),
                    source_file=raw.get("source_file") or rel,
                    evidence=list(raw.get("evidence", []) or []),
                    derived_by=raw.get("derived_by"),
                    edge_id=raw.get("id"),
                    approval=raw.get("approval"),
                    approved_endpoints_hash=raw.get("approved_endpoints_hash"),
                    note=raw.get("note"),
                )
                if edge.triple in seen:
                    self.duplicate_edges.append(edge)
                    continue
                seen[edge.triple] = edge
                self.edges.append(edge)

    def _index(self) -> None:
        self.out: dict[str, list[Edge]] = {}
        self.inc: dict[str, list[Edge]] = {}
        for edge in self.edges:
            self.out.setdefault(edge.from_id, []).append(edge)
            self.inc.setdefault(edge.to_id, []).append(edge)

        self.children: dict[str, list[str]] = {}
        for node_id in self.wbs:
            parent = wbs_parent_id(node_id)
            if parent:
                self.children.setdefault(parent, []).append(node_id)

    # -- queries ----------------------------------------------------------

    def is_leaf(self, wbs_id: str) -> bool:
        return not self.children.get(wbs_id)

    def requirements(self) -> dict[str, dict]:
        return {
            aid: art
            for aid, art in self.artifacts.items()
            if self.grammar.is_requirement(aid)
        }

    def exists(self, identifier: str) -> bool:
        """An id resolves if it is a known artifact, WBS node, risk, or an on-disk file."""
        if identifier in self.artifacts or identifier in self.wbs or identifier in self.risks:
            return True
        if self.grammar.type_of(identifier) == "source-artifact":
            return (self.root / identifier).exists()
        return False

    def follow(self, start: str, relation: str, reverse: bool = False) -> list[str]:
        index = self.inc if reverse else self.out
        return [
            (e.from_id if reverse else e.to_id)
            for e in index.get(start, [])
            if e.relation == relation and e.status != "broken"
        ]

    def reaches(self, start: str, relations: tuple[str, ...], reverse: bool = False) -> set[str]:
        """Transitive closure over the given relations, cycle-safe."""
        seen: set[str] = set()
        stack = [start]
        index = self.inc if reverse else self.out
        while stack:
            current = stack.pop()
            for edge in index.get(current, []):
                if edge.relation not in relations or edge.status == "broken":
                    continue
                nxt = edge.from_id if reverse else edge.to_id
                if nxt not in seen:
                    seen.add(nxt)
                    stack.append(nxt)
        return seen

    def in_perimeter(self, path: str) -> bool:
        if path.rsplit("/", 1)[-1] in GOVERNANCE_FILES:
            return False
        perimeter = self.config["traceability"]["perimeter"]
        included = any(fnmatch.fnmatch(path, pat) for pat in perimeter.get("include", []))
        excluded = any(fnmatch.fnmatch(path, pat) for pat in perimeter.get("exclude", []))
        return included and not excluded

    def perimeter_files(self) -> list[str]:
        """Every file inside the traceability perimeter (s54, scoped by config).

        When the root is the top of a git repository, git lists the files: those in the index and
        every other file on disk (NON-FR-CORE-0013). Walking a tree that holds a virtual
        environment takes several times longer. Otherwise the tree is walked. A submodule or a
        nested repository is one entry to git, so it is walked too. No ignore rule is applied: an
        ignore file can be local to one machine, and a local file must not change the perimeter
        (NON-FR-CORE-0004). Only the config's `exclude` patterns narrow it. Does NOT list anything
        under a directory named `.git`, because git cannot commit it, and does NOT see a file that
        appears after the first call: one graph is one snapshot (NON-FR-CORE-0001).
        """
        return list(self._perimeter)

    @functools.cached_property
    def _perimeter(self) -> list[str]:
        listed = self._git_listing()
        if listed is None:
            files = self._walk(self.root)
        else:
            files = []
            for name in listed:
                path = self.root / name
                if path.is_dir() and not path.is_symlink():
                    files.extend(self._walk(path))
                elif path.is_file():
                    files.append(name)
        return sorted({
            rel for rel in files if ".git" not in rel.split("/") and self.in_perimeter(rel)
        })

    def _walk(self, base: pathlib.Path) -> list[str]:
        """Every file under `base`, as a path relative to the root."""
        return [self._rel(path).replace("\\", "/") for path in base.rglob("*") if path.is_file()]

    def _git_listing(self) -> list[str] | None:
        """The paths git lists under the root, or None when the tree has to be walked instead."""
        needed_for = "the perimeter is listed"
        try:
            top = git(self.root, "rev-parse", "--show-toplevel", needed_for=needed_for)
            if top.returncode != 0 or pathlib.Path(top.stdout.strip()).resolve() != self.root:
                return None
            # core.ignorecase is a setting of one machine. With it, a new `A.py` beside a
            # tracked `a.py` is not listed.
            listing = git(self.root, "-c", "core.ignorecase=false", "ls-files", "-z", "--cached",
                          "--others", needed_for=needed_for, text=False)
        except GitUnavailable:
            return None
        if listing.returncode != 0:
            return None
        return [os.fsdecode(name) for name in listing.stdout.split(b"\0") if name]

    def find_cycle(self, relation: str) -> list[str] | None:
        """Return one cycle over `relation`, or None. Iterative, so deep graphs are safe."""
        colour: dict[str, int] = {}
        for start in list(self.out):
            if colour.get(start):
                continue
            stack: list[tuple[str, list[str]]] = [(start, [start])]
            while stack:
                node, path = stack.pop()
                state = colour.get(node, 0)
                if state == 2:
                    continue
                if state == 0:
                    colour[node] = 1
                    stack.append((node, path))  # revisit to mark black
                    for nxt in self.follow(node, relation):
                        if colour.get(nxt) == 1:
                            return path[path.index(nxt):] + [nxt] if nxt in path else [nxt, node, nxt]
                        if colour.get(nxt, 0) == 0:
                            stack.append((nxt, path + [nxt]))
                else:
                    colour[node] = 2
        return None


# --------------------------------------------------------------------------
# Approval binding
# --------------------------------------------------------------------------

# Lifecycle bookkeeping, excluded from the fingerprint. An approval is about WHAT was
# approved, not where the artifact currently sits in s31's state machine: advancing
# APPROVED -> BASELINED must not void a signature, but editing the requirement must.
LIFECYCLE_KEYS = {"status", "approvals", "baseline"}

# DOD-001 needs evidence on a node that is done. If that record voided the approvals of the node,
# the last step of each task would fail TRC-009, and CHG-003 would refuse the repair beside it.
NODE_LIFECYCLE_KEYS = LIFECYCLE_KEYS | {"evidence"}


def endpoint_fingerprint(graph: "Graph", identifier: str) -> str:
    """Canonical text for one endpoint of an approved edge.

    A source path fingerprints as the path itself, not as the bytes at that path. An
    approved edge to a file records *which file was approved for this role*; source churn
    is continuous and expected, and hashing content would void every approval on every
    commit until nobody used approvals at all. Whether the file is still correct is what
    tests and TRC-010 derivation are for. (ID-GRAMMAR.md s3 states this externally, because
    the two behaviours are indistinguishable from outside.)
    """
    # The registry comes last. It takes an entry with any id, and one with the id of a risk would
    # otherwise stand in front of the risk, so an edit to the risk would void no approval.
    for store in (graph.wbs, graph.risks, graph.artifacts):
        if identifier in store:
            lifecycle = NODE_LIFECYCLE_KEYS if store is graph.wbs else LIFECYCLE_KEYS
            body = {k: v for k, v in store[identifier].items() if k not in lifecycle}
            # An unquoted date in YAML is a date, which JSON cannot hold.
            return json.dumps(body, sort_keys=True, separators=(",", ":"), default=str)
    return identifier


def approval_hash(graph: "Graph", edge: Edge) -> str:
    """SHA256 binding an approval to the exact content it was given for.

    The relation is inside the hash deliberately: re-pointing an approved edge at a
    different relation must void the approval, not inherit it.
    """
    payload = "\x00".join((
        endpoint_fingerprint(graph, edge.from_id),
        edge.relation,
        endpoint_fingerprint(graph, edge.to_id),
    ))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


# A validator is built once per (directory, schema, definition) and reused. Building one reads
# every schema in the directory and builds a registry, and the artifact check asks for one
# validator once per artifact.
_VALIDATORS: dict[tuple[str, str, str | None], Any] = {}


def _schema_validator(schema_name: str, schema_dir: pathlib.Path, definition: str | None) -> Any:
    key = (str(schema_dir), schema_name, definition)
    if key in _VALIDATORS:
        return _VALIDATORS[key]
    try:
        from jsonschema import Draft202012Validator
        from referencing import Registry, Resource
    except ImportError as exc:  # pragma: no cover
        raise GraphError(f"jsonschema and referencing are required: {exc}") from exc

    resources = {}
    for path in schema_dir.glob("*.json"):
        doc = json.loads(path.read_text())
        resource = Resource.from_contents(doc)
        resources[doc["$id"]] = resource
        resources[path.name] = resource

    registry = Registry().with_resources(resources.items())
    schema = json.loads((schema_dir / schema_name).read_text())
    if definition is not None:
        schema = {"$ref": f"{schema['$id']}#/$defs/{definition}"}
    _VALIDATORS[key] = Draft202012Validator(schema, registry=registry)
    return _VALIDATORS[key]


def schema_errors(instance: Any, schema_name: str, schema_dir: pathlib.Path = SCHEMA_DIR,
                  definition: str | None = None) -> list[str]:
    """Validate an instance against one of the SpecUP schemas.

    Cross-file ``$ref``s are resolved by registering every schema in the directory under
    both its ``$id`` and its bare filename, which is the form the relative refs use. With a
    `definition`, the instance is checked against that entry of the schema's `$defs`, which is
    how one file holds several record shapes.
    """
    validator = _schema_validator(schema_name, schema_dir, definition)

    messages = []
    for error in sorted(validator.iter_errors(instance), key=lambda e: list(e.path)):
        location = "/".join(str(p) for p in error.path) or "<root>"
        messages.append(f"{location}: {error.message}")
    return messages


def load_graph(root_arg: str, config: dict[str, Any] | None = None) -> tuple[Graph, dict[str, Any]]:
    """Load the graph with the project's own configuration, or with the one the caller gives."""
    root = pathlib.Path(root_arg).resolve()
    if not root.is_dir():
        raise GraphError(f"project root does not exist: {root}")
    config = load_config(root) if config is None else config
    graph = Graph(root, config, Grammar())
    return graph, config


def resolve_graph(args: Any) -> tuple[Graph, dict[str, Any]]:
    """Return the graph a validator reads: the caller's, when it passed one, and a fresh load if not.

    A gate and the audit call several validators over the same tree. `args.loaded` carries the
    one `(graph, config)` pair they loaded, so every validator reads that snapshot and not a
    new one (NON-FR-CORE-0001). A command-line run has no `loaded` attribute and loads its own.
    Does NOT copy the graph, so a validator must not mutate it.
    """
    loaded = getattr(args, "loaded", None)
    return loaded if loaded is not None else load_graph(args.root)
