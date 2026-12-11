"""One file lists every path that decides a gate verdict (REQ-GATE-0009).

`extensions/openup/evaluator-surface.yml` is data, and `evaluator_surface.py` is the one reading of
it. These tests hold it to the code from three sides: what a run of the gates and the audit really opens, what the
evaluator's source names, and which configuration keys hold a path. A fourth looks at a real
`specify init` project, and runs only where specify-cli is installed.

They do NOT show that the list is complete for a path that no run reads and no source names. A
`protected` flag that is wrong for a path listed here passes every test but the last group below,
which fixes the cases that matter by name.
"""

from __future__ import annotations

import ast
import json
import pathlib
import subprocess
import sys

import pytest
import yaml
from engine_harness import ENGINE_AVAILABLE
from test_installed_layout import install

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
EXTENSION = REPO_ROOT / "extensions" / "openup"
SCRIPTS = EXTENSION / "scripts" / "python"
SURFACE = yaml.safe_load((EXTENSION / "evaluator-surface.yml").read_text())
sys.path.insert(0, str(SCRIPTS))

import openup_model  # noqa: E402
from evaluator_surface import UNMATCHED, Match, Surface  # noqa: E402

GATES = ("GATE-LIFECYCLE_OBJECTIVES", "GATE-LIFECYCLE_ARCHITECTURE",
         "GATE-INITIAL_OPERATIONAL_CAPABILITY", "GATE-PRODUCT_RELEASE")


def classify(rel: str, config: dict, sources: list[str] = ()) -> Match:
    return Surface(config, sources).classify(rel)


def unlisted(root: pathlib.Path, paths) -> list[str]:
    graph, config = openup_model.load_graph(str(root))
    sources = [a["source"] for a in graph.artifacts.values() if a.get("source")]
    surface = Surface(config, sources)
    return sorted(p for p in paths if surface.classify(p).id == UNMATCHED)


class TestShape:
    def test_each_class_says_what_it_decides_and_whether_it_is_protected(self):
        ids = [entry["id"] for entry in SURFACE["classes"]]
        assert len(ids) == len(set(ids))
        for entry in SURFACE["classes"]:
            assert isinstance(entry["protected"], bool), entry["id"]
            assert entry["decides"].strip(), entry["id"]
            assert entry["paths"], entry["id"]

    def test_each_entry_is_a_pattern_or_a_reference_this_module_can_read(self):
        for entry in SURFACE["classes"]:
            for path in entry["paths"]:
                assert isinstance(path, str) or path in (
                    {"config": path.get("config")}, {"artifacts": "source"}), path


# Records the files a script opens under the project root. An audit hook sees every `open`,
# whichever library makes it.
TRACER = """
import contextlib, io, json, os, runpy, sys
root, script, out = sys.argv[1], sys.argv[2], sys.argv[3]
seen = set()
def hook(event, args):
    if event == "open" and args and isinstance(args[0], (str, os.PathLike)):
        path = os.path.abspath(os.fspath(args[0]))
        if path.startswith(root + os.sep) and os.path.isfile(path):
            seen.add(os.path.relpath(path, root).replace(os.sep, "/"))
sys.addaudithook(hook)
sys.path.insert(0, os.path.dirname(script))
sys.argv = [script] + sys.argv[4:]
with contextlib.redirect_stdout(io.StringIO()):
    try:
        runpy.run_path(script, run_name="__main__")
    except SystemExit:
        pass
sys.addaudithook(lambda *a: None)
open(out, "w").write(json.dumps(sorted(seen)))
"""


def opened_by(root: pathlib.Path, tmp_path: pathlib.Path, script: str, *args: str) -> set[str]:
    out = tmp_path / "opened.json"
    installed = root / ".specify" / "extensions" / "openup" / "scripts" / "python" / script
    subprocess.run([sys.executable, "-B", "-c", TRACER, str(root), str(installed), str(out),
                    "--root", str(root), *args], check=True, capture_output=True, text=True)
    return set(json.loads(out.read_text()))


@pytest.fixture
def installed(project):
    root = project.root.resolve()
    config = (root / ".specify" / "extensions" / "openup" / "openup-config.yml").read_text()
    install(root)
    (root / ".specify" / "extensions" / "openup" / "openup-config.yml").write_text(config)
    return root


def test_every_file_a_gate_or_the_audit_opens_is_listed(installed, tmp_path):
    opened: set[str] = set()
    for gate in GATES:
        opened |= opened_by(installed, tmp_path, "evaluate_gate.py", "--gate", gate)
    opened |= opened_by(installed, tmp_path, "audit.py")
    # A control: a run that opened nothing would pass the assertion below.
    assert {".specify/evidence/security-review.json", ".specify/wbs/wbs.yaml",
            ".specify/extensions/openup/openup-config.yml"} <= opened
    assert unlisted(installed, opened) == []


def named_paths(script: pathlib.Path) -> set[str]:
    """Project paths written in a script's code, with `{...}` parts of an f-string as `*`."""
    tree = ast.parse(script.read_text())
    docstrings = {id(node.value) for node in ast.walk(tree)
                  if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)}
    found: set[str] = set()
    parts: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.JoinedStr):
            parts |= {id(value) for value in node.values}
            text = "".join(v.value if isinstance(v, ast.Constant) else "*" for v in node.values)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            if id(node) in docstrings or id(node) in parts:
                continue
            text = node.value
        else:
            continue
        if text.startswith((".specify/", "docs/", "specs/")) and " " not in text:
            found.add(text)
    return found


def test_every_path_the_evaluator_names_is_listed():
    # render_views and init_openup write files and decide nothing, so they are not read here.
    scripts = [*SCRIPTS.glob("validate_*.py"), SCRIPTS / "evaluate_gate.py",
               SCRIPTS / "openup_model.py", SCRIPTS / "audit.py", SCRIPTS / "record_override.py"]
    named = set().union(*(named_paths(script) for script in scripts))
    assert ".specify/lifecycle/vision.md" in named
    # `docs/{name}` takes its four names from the release-evidence condition.
    named.remove("docs/*")
    named |= {f"docs/{name}" for name in ("release-readiness.md", "deployment-plan.md",
                                          "operations.md", "acceptance-report.md")}
    # A directory is listed when its context map is.
    missing = sorted(
        path for path in named
        if classify(path, openup_model.DEFAULT_CONFIG).id == UNMATCHED
        and not (not pathlib.PurePosixPath(path).suffix
                 and classify(path + "/index.md", openup_model.DEFAULT_CONFIG).id != UNMATCHED))
    assert missing == []


def path_keys(config: dict, prefix: str = ""):
    for key, value in config.items():
        if isinstance(value, dict):
            yield from path_keys(value, f"{prefix}{key}.")
        elif "/" in str(value):
            yield prefix + key


def test_every_configuration_key_that_holds_a_path_is_referred_to():
    shipped = yaml.safe_load((EXTENSION / "openup-config.yml").read_text())
    referred = {path["config"] for entry in SURFACE["classes"] for path in entry["paths"]
                if isinstance(path, dict) and "config" in path}
    held = set(path_keys(openup_model.DEFAULT_CONFIG)) | set(path_keys(shipped))
    # `perimeter.exclude` takes files out. The two contract globs are read by no script.
    held -= {"traceability.perimeter.exclude", "contracts.openapi_glob",
             "contracts.asyncapi_glob"}
    assert held - referred == set()
    for script in SCRIPTS.glob("*.py"):
        assert "asyncapi_glob" not in script.read_text(), script.name


def test_a_store_that_the_configuration_moves_stays_listed():
    moved = {"risk": {"store": "governance/risks.yaml"}}
    assert classify("governance/risks.yaml", moved).id == "governed-data"
    assert classify("governance/risks.yaml", {}).id == UNMATCHED


@pytest.mark.parametrize("path, expected", [
    (".specify/extensions/openup/scripts/python/evaluate_gate.py", "evaluator-code"),
    (".specify/extensions/openup/openup-config.yml", "evaluator-config"),
    (".specify/governance/allowed-signers", "trust-root"),
    (".specify/workflows/overlays/quiet/overlay.yml", "consequence"),
    (".specify/workflows/openup-inception/workflow.yml", "consequence"),
    (".specify/evidence/acceptance-results.json", "scored-evidence"),
    (".specify/evidence/gates/x.json", "records"),
    (".github/workflows/ci.yml", "outside-evaluator"),
    ("extensions/openup/scripts/python/openup_model.py", "evaluator-code"),
])
def test_the_party_being_judged_must_not_write_the_judge(path, expected):
    # The source layout of this repository is also inside its own perimeter. The judge wins.
    own = {"traceability": {"perimeter": {"include": ["extensions/openup/scripts/python/**"]}}}
    found = classify(path, own)
    assert found == Match(expected, True)


@pytest.mark.parametrize("path", [
    ".git/config.worktree", ".git/packed-refs", ".git/refs/replace/abc", ".gitmodules",
])
def test_what_changes_gits_answer_is_protected(path):
    assert classify(path, {}).id == "version-control-settings"


@pytest.mark.parametrize("config, path, expected", [
    ({"risk": {"store": "./governance//risks.yaml"}}, "governance/risks.yaml", "governed-data"),
    ({"approvals": {"allowed_signers": "./keys/signers"}}, "keys/signers", "trust-root"),
    ({"gherkin": {"features_glob": "features/**/*.feature"}}, "features/a.feature",
     "governed-data"),
])
def test_a_configured_path_is_matched_as_the_engine_reads_it(config, path, expected):
    assert classify(path, config).id == expected


@pytest.mark.parametrize("path", ["README.md", "package.json", "a/new/file.bin", ".env"])
def test_a_path_that_no_class_matches_is_protected(path):
    assert classify(path, openup_model.DEFAULT_CONFIG) == Match(UNMATCHED, True)


def test_a_source_written_with_a_leading_dot_is_listed():
    assert classify("contracts/a.yaml", {}, ["./contracts/a.yaml"]).id == "artifact-sources"


@pytest.mark.parametrize("path", [
    ".specify/wbs/wbs.yaml", ".specify/risks/risk-register.yaml",
    ".specify/traceability/traceability.yaml", "specs/001-auth/acceptance/a.feature",
    "src/auth/login.py", "tests/test_login.py",
])
def test_the_work_of_the_judged_party_stays_writable(path):
    config = {**openup_model.DEFAULT_CONFIG}
    assert classify(path, config).protected is False


@pytest.mark.skipif(not ENGINE_AVAILABLE, reason="specify-cli is not installed")
def test_every_file_of_a_real_installed_project_is_listed(tmp_path):
    from engine_harness import engine_project

    project = engine_project(tmp_path)
    present = [
        path.relative_to(project).as_posix()
        for path in (project / ".specify").rglob("*") if path.is_file()
        and "__pycache__" not in path.parts
    ]
    assert len(present) > 20
    assert unlisted(project, present) == []


@pytest.mark.parametrize("path, expected", [
    ("index.md", Match("context-maps", False)),
    (".specify/wbs/index.md", Match("context-maps", False)),
    ("docs/index.md", Match("context-maps", False)),
    # A map inside the perimeter is the project's work already.
    ("src/auth/index.md", Match("governed-data", False)),
    # A map under a protected directory keeps that directory's class.
    (".specify/governance/index.md", Match("trust-root", True)),
    ("skills/traceability/index.md", Match("instructions", True)),
    (".github/index.md", Match("outside-evaluator", True)),
    ("tools/index.md", Match("developer-tooling", True)),
    # A directory that a class names only in part does not protect its map.
    (".specify/evidence/index.md", Match("context-maps", False)),
])
def test_a_context_map_comes_from_the_change_unless_its_directory_is_protected(path, expected):
    """The audit checks the ids a map names against the change's stores (CTX-002)."""
    assert classify(path, openup_model.DEFAULT_CONFIG) == expected


@pytest.mark.parametrize("path", [
    "Taskfile.yaml", "Taskfile.yml", "taskfile.dist.yaml", ".pre-commit-config.yaml",
    "tools/build_catalog.py",
])
def test_the_tooling_that_runs_on_the_maintainers_machine_stays_protected(path):
    """Even when a registered artifact names it as its source, which makes a file writable."""
    assert classify(path, openup_model.DEFAULT_CONFIG, [path]) == Match("developer-tooling", True)


def test_an_artifact_source_still_makes_a_plain_file_writable():
    """The route the tooling class closes, shown on a file that no class protects."""
    assert classify("README.md", openup_model.DEFAULT_CONFIG).protected is True
    assert classify("README.md", openup_model.DEFAULT_CONFIG, ["README.md"]).protected is False


@pytest.mark.parametrize("path", ["tools/build.py", "Taskfile.yaml", "docs/Taskfile.yml"])
def test_a_project_whose_perimeter_covers_its_tooling_keeps_it_writable(path):
    """The base branch's configuration decides, ahead of the tooling class."""
    config = {**openup_model.DEFAULT_CONFIG,
              "traceability": {"perimeter": {"include": ["tools/**", "Taskfile.yaml", "docs/**"]}}}
    assert classify(path, config) == Match("governed-data", False)


def test_a_nested_taskfile_is_tooling_too():
    assert classify("docs/Taskfile.yml", openup_model.DEFAULT_CONFIG, ["docs/Taskfile.yml"]) \
        == Match("developer-tooling", True)


@pytest.mark.parametrize("path", ["docs/dev/taskfile.md", "docs/Taskfile-guide.md",
                                  "contracts/taskfile-api.yaml"])
def test_a_document_about_the_taskfile_is_not_tooling(path):
    assert classify(path, openup_model.DEFAULT_CONFIG, [path]) == Match("artifact-sources", False)
