"""The operating manual names every check, command, gate condition and setting that exists.

Implements the tests of NON-FR-DOCS-0001, in both directions. The code is read with `ast`, so a
check id that only a docstring or a comment mentions does not count as a check.

They do NOT read a sentence. A description that is wrong about the right id still passes, and so
does a severity: the manual's `Sev` column is prose to this test. The defaults in IN_WORDS are
sentences too.
"""

from __future__ import annotations

import ast
import json
import pathlib
import re

import pytest
import yaml

import audit
import evaluate_gate
from conftest import REPO_ROOT, SCRIPTS
from good_repository import copy_good_repository
from openup_model import DEFAULT_CONFIG, _deep_merge

MANUAL = (REPO_ROOT / "docs" / "guide" / "using-specup.md").read_text()
README = (REPO_ROOT / "README.md").read_text()
GUIDE = (REPO_ROOT / "docs" / "guide" / "README.md").read_text()
CONFIG = yaml.safe_load((SCRIPTS.parent.parent / "openup-config.yml").read_text())
# `TEST-PERF-022` and `SHA-256` are not check ids.
CHECK_ID = re.compile(r"(?<![A-Z-])(?!SHA-)[A-Z]{3,4}-\d{3}\b")
# The manual says of each of these that it is not built.
NOT_BUILT = {"EVD-002"}
# The manual describes the default of each of these and does not list it.
IN_WORDS = {"traceability.stores", "traceability.perimeter.exclude"}


def section(title: str, level: int = 2, text: str = MANUAL) -> str:
    """The text under one heading, up to the next heading of the same level or a higher one."""
    start = re.search(rf"^{'#' * level} {title}", text, re.M)
    assert start, f"the manual has no heading `{title}`"
    rest = text[start.end():]
    end = re.search(rf"^#{{2,{level}}} ", rest, re.M)
    return rest[:end.start()] if end else rest


def rows(text: str) -> list[list[str]]:
    """The cells of each table row, without the header and the rule under it."""
    found = [[cell.strip() for cell in line.strip("|").split(" | ")]
             for line in text.splitlines() if line.startswith("| ")]
    return [row for row in found if row[0].startswith("`")]


def emitted_by(script: pathlib.Path) -> set[str]:
    """The check ids in the strings of one module, apart from its docstrings."""
    tree = ast.parse(script.read_text())
    prose = {id(node.value) for node in ast.walk(tree)
             if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)}
    return {found for node in ast.walk(tree)
            if isinstance(node, ast.Constant) and isinstance(node.value, str)
            and id(node) not in prose for found in CHECK_ID.findall(node.value)}


CODE = {script.name: emitted_by(script) for script in sorted(SCRIPTS.glob("*.py"))}
COMMANDS = {script.name for script in SCRIPTS.glob("*.py")
            if '\nif __name__ == "__main__":\n' in script.read_text()}
REFERENCE = section("6. Check reference")
COUNTED = re.findall(r"^### `(\w+\.py)` — (\d+) checks", REFERENCE, re.M)


def test_the_check_reference_and_the_code_name_the_same_checks():
    assert set().union(*CODE.values()) == set(CHECK_ID.findall(REFERENCE)) - NOT_BUILT


def test_no_other_section_names_a_check_that_does_not_exist():
    for text in (MANUAL, README, GUIDE):
        assert set(CHECK_ID.findall(text)) - NOT_BUILT <= set().union(*CODE.values())


def test_a_check_that_is_not_built_is_said_to_be_not_built():
    flat = " ".join(REFERENCE.split())
    for check in NOT_BUILT:
        assert re.search(rf"`{check}`[^.]*not built", flat)


@pytest.mark.parametrize("script, count", COUNTED)
def test_the_count_in_a_heading_is_the_number_of_checks(script, count):
    body = section(rf"`{re.escape(script)}` — {count} checks", 3)
    named = set(CHECK_ID.findall("\n".join(row[0] for row in rows(body))) or CHECK_ID.findall(body))
    family = {check for check in named if check in CODE[script]}
    assert len(family) >= int(count), f"{script}: {sorted(named)}"
    # A module may name the check of another module in a message, and the reference is where one
    # family belongs to one script.
    prefixes = {check.split("-")[0] for check in family}
    assert {check for check in CODE[script] if check.split("-")[0] in prefixes} == family


def test_every_script_that_has_checks_has_a_heading_with_a_count():
    families = {check.split("-")[0] for checks in CODE.values() for check in checks}
    counted = {check.split("-")[0] for script, _ in COUNTED for check in CODE[script]}
    assert families - counted == {"CFG", "GATE"}, "these two have a heading with no count"


def test_the_total_at_the_start_of_the_reference_is_the_sum():
    assert f"{sum(int(count) for _, count in COUNTED)} named checks across {len(COUNTED)} scripts" \
        in REFERENCE


@pytest.mark.parametrize("text", [README, GUIDE], ids=["README.md", "docs/guide/README.md"])
def test_a_table_of_scripts_gives_the_same_counts(text):
    counts = dict(COUNTED)
    listed = [row for row in rows(text) if row[0].strip("`") in CODE]
    assert listed
    for script, number, *_ in listed:
        wanted = counts.get(script.strip("`"))
        if script == "`evaluate_gate.py`":
            wanted = f"{len(evaluate_gate.CONDITIONS)} conditions"
        assert number == (wanted or "—"), script


def test_every_command_is_in_the_list_of_commands_and_in_the_readme():
    start = section("Everything is a script you can run yourself", 3)
    assert {row[0].strip("`") for row in rows(start)} == COMMANDS
    assert f"**{len(COMMANDS)} command-line entry points**" in start
    assert {row[0].strip("`") for row in rows(README)} & set(CODE) == COMMANDS
    assert f"{len(COMMANDS)} CLIs." in README


def test_the_table_of_commands_gives_the_number_of_checks():
    counts = dict(COUNTED)
    compared = 0
    for script, purpose, *_ in rows(section("Everything is a script you can run yourself", 3)):
        written = re.match(r"(\d+) checks?\b", purpose)
        if written:
            assert written[1] == counts[script.strip("`")], script
            compared += 1
    assert compared > 3


def test_the_manual_describes_the_gates_that_exist_each_in_its_phase():
    described = re.findall(r"^### `(GATE-\w+)` — (\w+)$", section("7. Gates"), re.M)
    assert [(gate, phase.upper()) for gate, phase in described] \
        == [(gate, declared["phase"]) for gate, declared in CONFIG["gates"].items()]


def test_the_audit_report_in_the_manual_is_the_real_one(tmp_path, monkeypatch, capsys):
    """It said `Real output from the fixture`, and two of its sections were absent."""
    root = copy_good_repository(tmp_path / "project")
    monkeypatch.setattr("sys.argv", ["audit.py", "--root", str(root)])
    assert audit.main() == 0
    real = capsys.readouterr().out.strip().splitlines()
    start = MANUAL.index("OPENUP AI ENGINEERING AUDIT")
    shown = MANUAL[start:MANUAL.index("```", start)].strip().splitlines()
    cut = shown.index("  ...")
    assert shown[:cut] == real[:cut] and shown[cut + 1:] == real[cut + 1 - len(shown):]


def test_each_gate_table_lists_the_conditions_of_the_shipped_configuration():
    for gate, declared in CONFIG["gates"].items():
        listed = [row[0].strip("`") for row in rows(section(f"`{gate}` — ", 3))]
        assert listed == declared["conditions"], gate


def test_the_number_of_conditions_is_the_number_that_exists():
    declared = sum(len(gate["conditions"]) for gate in CONFIG["gates"].values())
    assert f"**{declared} condition declarations over {len(evaluate_gate.CONDITIONS)} implementations**" \
        in MANUAL


def leaves(schema: dict, path: str = "") -> set[str]:
    found = set()
    for key, value in schema.get("properties", {}).items():
        found |= leaves(value, f"{path}{key}.") or {f"{path}{key}"}
    return found


def settings() -> dict[str, str]:
    """Each key of the configuration reference, with its default as the manual writes it."""
    reference, found = section("11. Configuration reference"), {}
    for block in re.findall(r"^### `(\w+)`$", reference, re.M):
        for row in rows(section(f"`{block}`$", 3, reference)):
            found[f"{block}.{row[0].strip('`').removesuffix('[]')}"] = row[1]
    return found


def test_the_configuration_reference_has_every_key_that_the_configuration_can_hold():
    schema = json.loads((SCRIPTS.parent.parent / "schemas" / "config.schema.json").read_text())
    # `gates` is a map that the project writes, and its section describes the two keys of a gate.
    assert set(settings()) == leaves(schema) - {"schema_version", "gates"}


def test_a_default_in_the_configuration_reference_is_the_shipped_one():
    for key, written in settings().items():
        shipped = _deep_merge(DEFAULT_CONFIG, CONFIG)
        for part in key.split("."):
            shipped = shipped.get(part) if isinstance(shipped, dict) else None
        values = [yaml.safe_load(value) for value in re.findall(r"`([^`]+)`", written)]
        if key in IN_WORDS:
            assert values != shipped, f"{key} is listed now, so take it out of IN_WORDS"
        else:
            assert values in (shipped, [shipped]), (key, written)
