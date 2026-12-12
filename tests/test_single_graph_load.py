"""A gate and the audit read one graph (NON-FR-CORE-0001).

`evaluate_gate.py` used to build the graph and then call five validators that each built their
own, so a gate joined verdicts about six snapshots of a tree an agent might be editing. The audit
did the same with eight. Each test below counts how many `Graph` objects one command builds.

They do NOT test that the snapshot is consistent when files change mid-run: a graph read once is
one snapshot, and the test that proves it is the count.
"""

from __future__ import annotations

import pathlib
import sys

import pytest

SCRIPTS = pathlib.Path(__file__).resolve().parent.parent / "extensions" / "openup" / "scripts" / "python"
sys.path.insert(0, str(SCRIPTS))

import audit  # noqa: E402
import evaluate_gate  # noqa: E402
import openup_model  # noqa: E402


@pytest.fixture
def graph_builds(monkeypatch):
    """A list that grows by one each time a Graph is built."""
    builds: list[int] = []
    original = openup_model.Graph.__init__

    def counting(self, *args, **kwargs):
        builds.append(1)
        original(self, *args, **kwargs)

    monkeypatch.setattr(openup_model.Graph, "__init__", counting)
    return builds


def test_a_gate_builds_the_graph_once(project, graph_builds, monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["evaluate_gate.py", "--root", str(project.root),
                                      "--gate", "GATE-LIFECYCLE_ARCHITECTURE", "--json"])
    evaluate_gate.main()
    assert len(graph_builds) == 1


def test_the_audit_builds_the_graph_once(project, graph_builds, monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["audit.py", "--root", str(project.root), "--json"])
    audit.main()
    assert len(graph_builds) == 1


def test_a_validator_run_alone_still_builds_its_own_graph(project, graph_builds):
    import validate_wbs

    class Args:
        root = str(project.root)
        json = False

    validate_wbs.validate(Args())
    assert len(graph_builds) == 1


def test_a_validator_given_a_graph_builds_none(project, graph_builds):
    import validate_wbs

    loaded = openup_model.load_graph(str(project.root))
    graph_builds.clear()

    class Args:
        root = str(project.root)
        json = False

    Args.loaded = loaded
    validate_wbs.validate(Args())
    assert graph_builds == []


@pytest.mark.parametrize("module, arguments", [
    (evaluate_gate, ["--gate", "GATE-INITIAL_OPERATIONAL_CAPABILITY"]), (audit, [])])
def test_the_perimeter_is_listed_once(project, monkeypatch, capsys, module, arguments):
    """Three validators ask for it. Two answers could differ when a file appears between them."""
    listings: list[int] = []
    original = openup_model.Graph._git_listing
    monkeypatch.setattr(openup_model.Graph, "_git_listing",
                        lambda self: listings.append(1) or original(self))
    monkeypatch.setattr(sys, "argv", [module.__file__, "--root", str(project.root), *arguments])
    module.main()
    assert len(listings) == 1


def test_a_caller_cannot_edit_the_listed_perimeter(project):
    graph, _ = openup_model.load_graph(str(project.root))
    graph.perimeter_files().clear()
    assert graph.perimeter_files()
