"""Shared test helpers.

Every broken fixture is the good fixture plus one deliberate mutation. Keeping a single
good fixture and mutating a copy means a change to the data model updates one file, not
twenty, and each test states exactly which invariant it is breaking.
"""

from __future__ import annotations

import importlib.util
import json
import os
import pathlib
import subprocess
import sys
from typing import Any, Callable

import pytest
import yaml

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS = REPO_ROOT / "extensions" / "openup" / "scripts" / "python"
GOOD_FIXTURE = REPO_ROOT / "tests" / "fixtures" / "good"

sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(REPO_ROOT / "tests"))

# Git reads none of the developer's own configuration during a test run. A `status.showUntrackedFiles`
# of `no`, or a signing key, would change what a validator or a fixture sees, and a test that
# depends on who ran it proves less than it appears to. A test that needs a setting sets it in
# the repository it builds.
os.environ["GIT_CONFIG_GLOBAL"] = os.devnull
os.environ["GIT_CONFIG_NOSYSTEM"] = "1"

from good_repository import copy_good_repository  # noqa: E402
from good_repository import git as run_git  # noqa: E402
from good_repository import head as git_head  # noqa: E402


def pytest_addoption(parser):
    parser.addoption("--strict-skips", action="store_true", help=(
        "Fail when a test skips, unless it needs Spec Kit and Spec Kit is not installed. CI uses it: "
        "a skip on a runner is a test that nobody ran, in a report that is green."))


def pytest_sessionfinish(session, exitstatus):
    """Does NOT judge a run that failed already, or one without the option."""
    if not session.config.getoption("--strict-skips") or exitstatus != pytest.ExitCode.OK:
        return
    reporter = session.config.pluginmanager.get_plugin("terminalreporter")
    missing = importlib.util.find_spec("specify_cli") is None
    skipped = [f"{report.nodeid}: {report.longrepr[2]}" for report in reporter.stats.get("skipped", [])]
    wrong = [line for line in skipped
             if not (missing and line.endswith(": Skipped: specify-cli is not installed"))]
    if wrong or (missing and not skipped):
        reporter.write_line("\n--strict-skips: these tests must run here:" if wrong else
                            "\n--strict-skips: the tests that need Spec Kit did not say that they skip")
        for line in wrong:
            reporter.write_line(f"  {line}")
        session.exitstatus = pytest.ExitCode.TESTS_FAILED


class Project:
    """A mutable copy of the good fixture, as a git repository whose evidence is current."""

    def __init__(self, root: pathlib.Path):
        self.root = root

    # -- git and evidence -------------------------------------------------

    def git(self, *args: str, check: bool = True) -> subprocess.CompletedProcess:
        return run_git(self.root, *args, check=check)

    def head(self) -> str:
        return git_head(self.root)

    def commit(self, message: str = "a change") -> str:
        """Commit whatever has changed, and return the new HEAD."""
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", message)
        return self.head()

    def evidence(self, name: str) -> dict[str, Any]:
        return json.loads((self.root / ".specify" / "evidence" / name).read_text())

    def write_evidence(self, name: str, document: Any) -> None:
        (self.root / ".specify" / "evidence" / name).write_text(json.dumps(document))

    def edit_evidence(self, name: str, mutate: Callable[[dict], None]) -> None:
        document = self.evidence(name)
        mutate(document)
        self.write_evidence(name, document)

    # -- mutation helpers -------------------------------------------------

    def edit_yaml(self, relative: str, mutate: Callable[[dict], None]) -> None:
        path = self.root / relative
        document = yaml.safe_load(path.read_text())
        mutate(document)
        path.write_text(yaml.safe_dump(document, sort_keys=False))

    def wbs(self, mutate: Callable[[dict], None]) -> None:
        self.edit_yaml(".specify/wbs/wbs.yaml", mutate)

    def risks(self, mutate: Callable[[dict], None]) -> None:
        self.edit_yaml(".specify/risks/risk-register.yaml", mutate)

    def edges(self, mutate: Callable[[dict], None]) -> None:
        self.edit_yaml(".specify/traceability/traceability.yaml", mutate)

    def artifacts(self, mutate: Callable[[dict], None]) -> None:
        self.edit_yaml(".specify/traceability/requirements.yaml", mutate)

    def config(self, mutate: Callable[[dict], None]) -> None:
        self.edit_yaml(".specify/extensions/openup/openup-config.yml", mutate)

    def node(self, node_id: str) -> Callable:
        """Return a mutator factory targeting one WBS node."""
        def apply(change: Callable[[dict], None]) -> None:
            def mutate(document: dict) -> None:
                for node in document["nodes"]:
                    if node["id"] == node_id:
                        change(node)
                        return
                raise AssertionError(f"fixture has no node {node_id}")
            self.wbs(mutate)
        return apply

    def risk(self, risk_id: str) -> Callable:
        def apply(change: Callable[[dict], None]) -> None:
            def mutate(document: dict) -> None:
                for risk in document["risks"]:
                    if risk["id"] == risk_id:
                        change(risk)
                        return
                raise AssertionError(f"fixture has no risk {risk_id}")
            self.risks(mutate)
        return apply

    def artifact(self, artifact_id: str) -> Callable:
        def apply(change: Callable[[dict], None]) -> None:
            def mutate(document: dict) -> None:
                for artifact in document["artifacts"]:
                    if artifact["id"] == artifact_id:
                        change(artifact)
                        return
                raise AssertionError(f"fixture has no artifact {artifact_id}")
            self.artifacts(mutate)
        return apply

    def drop_edges(self, **match: str) -> None:
        def mutate(document: dict) -> None:
            document["edges"] = [
                edge for edge in document["edges"]
                if not all(edge.get(k) == v for k, v in match.items())
            ]
        self.edges(mutate)

    def add_edge(self, **edge: Any) -> None:
        self.edges(lambda document: document["edges"].append(edge))

    def asserted_edges_touching(self, artifact_id: str) -> list[tuple[str, str, str]]:
        """The triples TRC-009 would demand an approval on — derived edges are exempt."""
        document = yaml.safe_load((self.root / ".specify/traceability/traceability.yaml").read_text())
        return [(e["from"], e["relation"], e["to"]) for e in document["edges"]
                if artifact_id in (e["from"], e["to"]) and e["provenance"] == "asserted"]

    # -- approval ---------------------------------------------------------

    def approve_rc(self, from_id: str, relation: str, to_id: str, **options: str) -> int:
        """Run approve_edge.py the way a person would, and return its exit code.

        Out of process on purpose: the hash it writes has to survive a real YAML round-trip
        through the file, not just agree with an in-memory value.
        """
        argv = ["--root", str(self.root), "--from", from_id, "--relation", relation, "--to", to_id]
        for key, value in options.items():
            argv += [f"--{key}", value]
        return subprocess.run(
            [sys.executable, str(SCRIPTS / "approve_edge.py"), *argv],
            capture_output=True, text=True,
        ).returncode

    def approve(self, from_id: str, relation: str, to_id: str, **options: str) -> None:
        code = self.approve_rc(from_id, relation, to_id, **options)
        assert code == 0, f"approve_edge.py refused {from_id} --{relation}--> {to_id} (exit {code})"

    # -- the write-mode and report CLIs -----------------------------------

    def _script(self, name: str, *argv: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, str(SCRIPTS / name), "--root", str(self.root), *argv],
            capture_output=True, text=True,
        )

    def script_rc(self, name: str, *argv: str) -> int:
        """Run a validator as a real process and return its exit code.

        In-process `run()` surfaces a GraphError as an exception; only the process boundary
        shows whether that becomes exit 2 rather than exit 1, which is the contract a
        workflow's setup-fault branch actually reads.
        """
        return self._script(name, *argv).returncode

    def render_views(self) -> None:
        result = self._script("render_views.py", "--write")
        assert result.returncode == 0, f"render_views.py --write failed: {result.stderr}"

    def impact_rc(self, identifier: str) -> int:
        return self._script("impact.py", "--of", identifier, "--json").returncode

    def impact(self, identifier: str) -> dict:
        result = self._script("impact.py", "--of", identifier, "--json")
        assert result.returncode == 0, f"impact.py failed: {result.stderr}"
        return json.loads(result.stdout)

    # -- running ----------------------------------------------------------

    def run(self, module_name: str, **kwargs: Any):
        """Run a validator in-process and return its Verdict.

        `validate` is the convention; select_work.py predates it and calls its entry point
        `select`, which reads better for a selector than for a check.
        """
        import importlib

        module = importlib.import_module(module_name)
        entry = getattr(module, "validate", None) or module.select

        class Args:
            root = str(self.root)
            json = False
        for key, value in kwargs.items():
            setattr(Args, key, value)
        return entry(Args())

    def gate(self, gate_name: str):
        import evaluate_gate
        import validate_approvals
        import validate_done
        import validate_risk
        import validate_trace
        import validate_wbs
        from openup_model import load_graph

        class Args:
            root = str(self.root)
            json = False

        graph, config = load_graph(str(self.root))
        ctx = evaluate_gate.GateContext(
            root=graph.root, graph=graph, config=config,
            wbs=validate_wbs.validate(Args()),
            risk=validate_risk.validate(Args()),
            trace=validate_trace.validate(Args()),
            done=validate_done.validate(Args()),
            approvals=validate_approvals.validate(Args()),
        )
        return evaluate_gate.evaluate(gate_name, ctx)


@pytest.fixture
def project(tmp_path: pathlib.Path) -> Project:
    return Project(copy_good_repository(tmp_path / "project"))


def failing(verdict) -> set[str]:
    """The ids of every FAILing check in a verdict."""
    return {check.id for check in verdict.checks if check.status == "FAIL"}


def assert_fails(verdict, check_id: str) -> None:
    ids = failing(verdict)
    assert verdict.status == "FAIL", f"expected FAIL, got {verdict.status}"
    assert check_id in ids, f"expected {check_id} to fail; failing checks were {sorted(ids) or 'none'}"
