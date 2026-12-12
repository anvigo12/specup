#!/usr/bin/env python3
"""Check that an installed OpenUP workflow still stops on a failed gate, and report its overlays.

REQ-GATE-0005: a gate must fail when an installed workflow no longer stops on a failed gate.

The workflow is where a failed gate becomes a consequence, and Spec Kit lets a project change
an installed workflow in two ways that leave no trace in the verdict: edit the installed file,
or add an overlay under `.specify/workflows/overlays/<workflow>/`. A five-line overlay that
removes the two steps which branch on the exit code makes a run complete over a FAIL, with the
verdict file still saying FAIL and nobody asked. This module reads both places on every gate
evaluation, so the verdict records the change even when the changed workflow ignores it.

    WFL-001  FAIL  an overlay removes or replaces a step that stops a failed gate
    WFL-002  FAIL  an overlay inserts a step between the evaluation and the branch on it
    WFL-003  FAIL  an installed workflow no longer holds the steps that stop a failed gate
    WFL-004  WARN  any other overlay of an OpenUP workflow. It is legal, and it must be visible

This does NOT make the workflow tamper-proof. An overlay can still remove `evaluate-gate`
itself, and a project can still delete the workflow. A file in the working tree cannot
anchor its own enforcement. What this module gives is a record: the gate fails, and the
failure names the file. The anchor is an evaluator outside the tree being judged.

It reads the files Spec Kit writes and does not import Spec Kit, so it runs in the same
interpreter as every other validator. A project with no installed OpenUP workflow passes,
because there is nothing there that could have stopped listening.
"""

from __future__ import annotations

import pathlib
import re
import sys
from dataclasses import dataclass
from typing import Any, Iterator

from openup_model import GraphError, Verdict, base_parser, load_yaml, record, record_warning, run

# Steps whose removal or replacement lets a failed gate go unnoticed. The first six are in every
# OpenUP phase workflow. The last two are in the Construction workflow only: the selection of
# ready work, and the check that a node marked done is done.
PROTECTED = (
    "evaluate-gate", "halt-if-unevaluable", "cannot-evaluate", "enforce-gate", "gate-failed",
    "record-override", "check-done", "select-work",
)
GATE_STEPS = PROTECTED[:6]
EXTRA_STEPS = {
    "openup-construction": {"select-work": "select_work.py", "check-done": "validate_done.py"},
}

# What each branch must say, whole. A search for `== 1` also accepts `== 10` and `== 1 and false`.
# The first one names the two codes that are a verdict, because a timeout, a missing command and a
# killed process have codes of their own, and each of them used to go on to the next phase.
EXIT_CODE = "steps.evaluate-gate.output.exit_code"
CONDITIONS = {
    "halt-if-unevaluable": f"{{{{ {EXIT_CODE} != 0 and {EXIT_CODE} != 1 }}}}",
    "enforce-gate": f"{{{{ {EXIT_CODE} == 1 }}}}",
}

# An insertion here puts a step between the evaluation and the branch on its exit code.
BETWEEN = {
    ("insert_after", "evaluate-gate"), ("insert_after", "halt-if-unevaluable"),
    ("insert_before", "halt-if-unevaluable"), ("insert_before", "enforce-gate"),
}

NESTED = ("then", "else", "steps", "default")
OPERATIONS = ("insert_after", "insert_before", "replace", "remove")
SAFE_ID = re.compile(r"^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?$")
WORKFLOWS = ".specify/workflows"


# --------------------------------------------------------------------------
# Walking a step tree the way the engine does
# --------------------------------------------------------------------------


def _nested_lists(step: dict[str, Any]) -> Iterator[list[Any]]:
    for key in NESTED:
        if isinstance(step.get(key), list):
            yield step[key]
    cases = step.get("cases")
    if isinstance(cases, dict):
        for branch in cases.values():
            if isinstance(branch, list):
                yield branch


def _walk(steps: list[Any]) -> Iterator[dict[str, Any]]:
    """Every step in a tree. Does NOT enter a fan-out template: the engine cannot address it."""
    for step in steps:
        if isinstance(step, dict):
            yield step
            for nested in _nested_lists(step):
                yield from _walk(nested)


def _index(steps: list[Any]) -> dict[str, dict[str, Any]]:
    found: dict[str, dict[str, Any]] = {}
    for step in _walk(steps):
        if isinstance(step.get("id"), str):
            found.setdefault(step["id"], step)
    return found


def _container(steps: list[Any], step_id: str) -> list[Any] | None:
    """The list that holds a step, so its position among its siblings can be read."""
    for step in steps:
        if isinstance(step, dict):
            if step.get("id") == step_id:
                return steps
            for nested in _nested_lists(step):
                found = _container(nested, step_id)
                if found is not None:
                    return found
    return None


def _contained_protected(step: dict[str, Any]) -> list[str]:
    """The protected steps inside a step, so that removing the outer one is seen for what it is."""
    inside = [nested for lists in _nested_lists(step) for nested in _walk(lists)]
    return [item["id"] for item in inside if item.get("id") in PROTECTED]


# --------------------------------------------------------------------------
# WFL-003: what an installed workflow must still hold
# --------------------------------------------------------------------------


def _stops_the_run(step: dict[str, Any]) -> bool:
    """A shell step stops the run on a failure unless it asks to be allowed to fail."""
    return not step.get("continue_on_error")


def enforcement_problems(workflow_id: str, document: dict[str, Any]) -> list[str]:
    """What is wrong with an installed workflow's gate block. Empty means it still holds.

    The rules are the ones `tests/test_workflows.py` states about SpecUP's own four workflows,
    moved here so that they run on the copy a project has installed and not only on the source
    tree. Does NOT judge any other step, and does NOT run anything.
    """
    steps = document.get("steps")
    if not isinstance(steps, list):
        return ["`steps` is not a list"]
    index = _index(steps)
    problems = [f"step `{step_id}` is missing"
                for step_id in (*GATE_STEPS, *EXTRA_STEPS.get(workflow_id, {}))
                if step_id not in index]

    for step_id, script in EXTRA_STEPS.get(workflow_id, {}).items():
        if step_id in index and script not in str(index[step_id].get("run", "")):
            problems.append(f"step `{step_id}` does not run {script}")

    evaluate = index.get("evaluate-gate")
    if evaluate is not None:
        run_text = str(evaluate.get("run", ""))
        if evaluate.get("type") != "shell" or "evaluate_gate.py" not in run_text:
            problems.append("step `evaluate-gate` does not run evaluate_gate.py")
        problems += [f"step `evaluate-gate` has no {flag}"
                     for flag in ("--gate", "--json", "--out") if flag not in run_text]
        if evaluate.get("continue_on_error") is not True:
            problems.append("step `evaluate-gate` does not set continue_on_error: true, so the "
                            "branches on its exit code can never run")

    for step_id, wanted in CONDITIONS.items():
        branch = index.get(step_id)
        if branch is not None and (
            branch.get("type") != "if"
            or " ".join(str(branch.get("condition", "")).split()) != wanted
        ):
            problems.append(f"step `{step_id}` does not branch on exactly `{wanted}`")

    stop = index.get("cannot-evaluate")
    if stop is not None and ("exit 2" not in str(stop.get("run", "")) or not _stops_the_run(stop)):
        problems.append("step `cannot-evaluate` does not end the run with exit 2")

    refusal = index.get("gate-failed")
    if refusal is not None and not (
        refusal.get("type") == "gate" and "reject" in (refusal.get("options") or [])
        and refusal.get("on_reject") == "abort"
    ):
        problems.append("step `gate-failed` does not offer `reject` with `on_reject: abort`")

    recording = index.get("record-override")
    if recording is not None and (
        "record_override.py" not in str(recording.get("run", "")) or not _stops_the_run(recording)
    ):
        problems.append("step `record-override` does not run record_override.py, or can fail "
                        "without stopping the run")

    problems += _order_problems(steps, index)
    return problems


def _order_problems(steps: list[Any], index: dict[str, dict[str, Any]]) -> list[str]:
    problems: list[str] = []
    ids = ("evaluate-gate", "halt-if-unevaluable", "enforce-gate")
    if all(step_id in index for step_id in ids):
        holder = _container(steps, "evaluate-gate") or []
        positions = [next((i for i, s in enumerate(holder) if isinstance(s, dict)
                           and s.get("id") == step_id), None) for step_id in ids]
        if None in positions or positions != sorted(positions):
            problems.append("steps `evaluate-gate`, `halt-if-unevaluable` and `enforce-gate` are "
                            "not in that order at the same level")
    enforce = index.get("enforce-gate")
    if enforce is not None and isinstance(enforce.get("then"), list):
        order = [s.get("id") for s in enforce["then"] if isinstance(s, dict)]
        if "gate-failed" in order and "record-override" in order and (
            order.index("gate-failed") > order.index("record-override")
        ):
            problems.append("step `record-override` comes before `gate-failed`")
    return problems


# --------------------------------------------------------------------------
# Overlays: read as the engine reads them, then judged
# --------------------------------------------------------------------------


@dataclass
class Edit:
    """One edit of an overlay: its position, its operation, and the step id it is anchored on.

    Does NOT carry the step an insertion adds. Only the anchor decides whether an edit is judged.
    """

    index: int
    operation: str
    anchor: str


@dataclass
class Overlay:
    """One overlay file, read and checked the way Spec Kit reads it."""

    path: pathlib.Path
    id: str
    enabled: bool
    edits: list[Edit]


def _read_edit(raw: Any, index: int, where: str) -> Edit:
    """Read one edit the way Spec Kit's overlay schema does, or refuse with a GraphError."""
    if not isinstance(raw, dict):
        raise GraphError(f"{where}: edit {index} must be a mapping")
    shorthand = [key for key in raw if key in OPERATIONS]
    if len(shorthand) > 1 or (shorthand and "operation" in raw):
        raise GraphError(f"{where}: edit {index} names more than one operation")
    operation, anchor = ((shorthand[0], raw[shorthand[0]]) if shorthand
                         else (raw.get("operation"), raw.get("anchor")))
    if operation not in OPERATIONS:
        raise GraphError(f"{where}: edit {index} has no valid operation, one of {list(OPERATIONS)}")
    if not isinstance(anchor, str) or not anchor:
        raise GraphError(f"{where}: edit {index} has no anchor")
    return Edit(index, operation, anchor)


def _read_overlay(path: pathlib.Path, workflow_id: str, rel: str) -> Overlay:
    if path.is_symlink():
        raise GraphError(f"{rel}: a symlinked overlay is not allowed. Spec Kit refuses it too")
    document = load_yaml(path)
    for key in ("id", "extends"):
        if not isinstance(document.get(key), str) or not SAFE_ID.fullmatch(document[key]):
            raise GraphError(f"{rel}: `{key}` must be lowercase letters, digits and hyphens")
    if document["extends"] != workflow_id:
        raise GraphError(f"{rel}: extends {document['extends']!r} but is stored under {workflow_id!r}")
    edits = document.get("edits")
    if not isinstance(edits, list) or not edits:
        raise GraphError(f"{rel}: `edits` must be a list with at least one edit")
    enabled = document.get("enabled", True)
    if not isinstance(enabled, bool):
        raise GraphError(f"{rel}: `enabled` must be true or false")
    return Overlay(path, document["id"], enabled,
                   [_read_edit(raw, i, rel) for i, raw in enumerate(edits)])


def _judge(edit: Edit, base_steps: list[Any] | None) -> tuple[str, str] | None:
    """Return (check id, reason) when one edit weakens a gate's enforcement, else None."""
    if edit.operation in ("remove", "replace"):
        if edit.anchor in PROTECTED:
            return "WFL-001", f"{edit.operation}s the protected step `{edit.anchor}`"
        if base_steps is not None:
            target = _index(base_steps).get(edit.anchor)
            held = _contained_protected(target) if target is not None else []
            if held:
                return "WFL-001", (f"{edit.operation}s `{edit.anchor}`, which holds the protected "
                                   f"step `{held[0]}`")
    if (edit.operation, edit.anchor) in BETWEEN:
        return "WFL-002", f"{edit.operation} `{edit.anchor}` puts a step between the evaluation " \
                          f"and the branch on its exit code"
    return None


# --------------------------------------------------------------------------
# The verdict
# --------------------------------------------------------------------------


def _installed(root: pathlib.Path) -> dict[str, tuple[pathlib.Path, dict[str, Any]]]:
    found: dict[str, tuple[pathlib.Path, dict[str, Any]]] = {}
    directory = root / WORKFLOWS
    if not directory.is_dir():
        return found
    for path in sorted(directory.glob("openup-*/workflow.yml")):
        found[path.parent.name] = (path, load_yaml(path))
    return found


def validate(args: Any) -> Verdict:
    """Read every installed OpenUP workflow and every overlay of one, and judge them."""
    root = pathlib.Path(args.root).resolve()
    if not root.is_dir():
        raise GraphError(f"project root does not exist: {root}")
    installed = _installed(root)

    holds: list[str] = []
    for workflow_id, (path, document) in installed.items():
        holds += [f"{path.relative_to(root)}: {problem}"
                  for problem in enforcement_problems(workflow_id, document)]

    removed: list[str] = []
    between: list[str] = []
    visible: list[str] = []
    overlays_dir = root / WORKFLOWS / "overlays"
    count = 0
    for directory in sorted(overlays_dir.glob("openup-*")) if overlays_dir.is_dir() else []:
        if not directory.is_dir():
            continue
        base = installed.get(directory.name)
        base_steps = base[1].get("steps") if base and isinstance(base[1].get("steps"), list) else None
        for path in sorted([*directory.glob("*.yml"), *directory.glob("*.yaml")]):
            rel = str(path.relative_to(root))
            overlay = _read_overlay(path, directory.name, rel)
            count += 1
            findings = [(edit, _judge(edit, base_steps)) for edit in overlay.edits]
            harmful = [(edit, found) for edit, found in findings if found]
            if not overlay.enabled:
                note = "disabled, so not applied"
                if harmful:
                    note += f", and enabling it would fail {harmful[0][1][0]}"
                visible.append(f"{rel}: overlay of {directory.name} ({note})")
                continue
            for edit, (check, reason) in harmful:
                target = removed if check == "WFL-001" else between
                target.append(f"{rel}: edit {edit.index} {reason}")
            if not harmful:
                visible.append(f"{rel}: overlay of {directory.name} with {len(overlay.edits)} edit(s)")

    verdict = Verdict("validate-workflows")
    record(verdict, "WFL-001", removed,
           f"no overlay removes or replaces a protected step ({count} overlay(s) read)")
    record(verdict, "WFL-002", between, "no overlay inserts a step between the evaluation and its branch")
    record(verdict, "WFL-003", holds,
           f"{len(installed)} installed OpenUP workflow(s) hold every step that stops a failed gate"
           if installed else "no OpenUP workflow is installed, so no enforcement can have been lost")
    record_warning(verdict, "WFL-004", visible, "no overlay changes an OpenUP workflow")
    verdict.metrics = {"workflows": sorted(installed), "overlays": count}
    return verdict


def main() -> int:
    """Run the four checks. Return 0, 1 when a gate would not be stopped, or 2 when unreadable.

    Does NOT write anything, and does NOT run Spec Kit.
    """
    return run(validate, base_parser(__doc__.splitlines()[0]))


if __name__ == "__main__":
    sys.exit(main())
