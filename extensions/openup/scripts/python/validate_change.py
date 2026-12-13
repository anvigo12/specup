#!/usr/bin/env python3
"""Report what a change does to the governance state, and refuse an approval of its own content.

Implements REQ-GATE-0012 and REQ-APV-0002. Every other validator reads one tree, so a threshold
that was raised in this change and one that was always there look the same to it. This one reads
three commits: the target (`--base`), the change's own commit (`--head`), and what a merge of the
two would hold.

Only CHG-003 fails. It compares content, and never an author's name: every approval that the
change brings counts as the author's. "That change" is read as "the content of the subject", so
the change that accepts a risk may still move it from `open` to `accepted`. What a pass proves is
that the approved content was on the target before the approval was. It does NOT prove that a
second person looked. When the change also edits the configuration, CHG-003 reads the change a
second time with the target's, or a new store path would hide what it approves.

Every other check is a WARN, so that a person sees the line before the merge. While one person
writes and merges every change, a FAIL here would have nobody who could clear it. They report a
class of edit and do NOT judge whether it is right.

Run the copy that belongs to the target branch. The change is only read as data. Does NOT read
uncommitted work, an approval written in a comment, or a test removed from a file that stays.
"""

from __future__ import annotations

import json
import pathlib
import posixpath
import sys
import tempfile
from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from typing import Any, Callable, Iterator

from bootstrap import atomic_write_text
from derivers import derive_gherkin_tags
from evaluation_tree import clone, commit_of, differences, git_bytes, merged, shown
from evaluator_surface import Surface
from openup_model import (
    FAIL, LIFECYCLE_KEYS, PASS, Edge, Graph, GraphError, Verdict, approval_hash, base_parser,
    envelope, expand_paths, guarded, load_graph, write_out,
)
from validate_approvals import STATE_ORDER

# What an approval of a risk is not about. The list stays here: LIFECYCLE_KEYS is part of the
# hash that approved edges store, so a key added there would void every one of them.
RISK_LIFECYCLE = {"status", "acceptance_approval", "history"}
STATUS_WORDS = {"A": "added", "D": "removed"}
# GitHub drops a summary that is larger than 1 MiB, and then nobody sees it.
SUMMARY_LIMIT = 900_000
# One long value must not push the other lines off the page. The log has the whole line.
SUMMARY_LINE = 1000


@dataclass(frozen=True)
class Side:
    """One commit, and the configuration it was loaded with."""

    root: pathlib.Path
    graph: Graph
    config: dict[str, Any]


@dataclass(frozen=True)
class Change:
    base: Side
    head: Side
    merged: Side
    # Path -> git's status letter, between the target and the merge.
    paths: dict[str, str]


@dataclass(frozen=True)
class Subject:
    """Something that can carry an approval, and what an approval of it is about."""

    kind: str
    status: str
    content: str
    approvals: tuple[str, ...]
    files: tuple[str, ...] = ()
    # An edge whose stored hash does not match its endpoints. TRC-013 does not count its approval.
    void: bool = False


def _canonical(value: Any) -> str:
    """One text for one value. An unquoted date in YAML is a date, which JSON cannot hold."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)


def _without(item: dict[str, Any], keys: set[str]) -> dict[str, Any]:
    return {key: value for key, value in item.items() if key not in keys}


# --------------------------------------------------------------------------
# CHG-003: the approvals
# --------------------------------------------------------------------------


def _stores(side: Side, section: str) -> set[str]:
    return {side.graph._rel(path)
            for path in expand_paths(side.graph.root, side.config[section]["stores"])}


def _edge_subject(graph: Graph, edge: Edge, stores: set[str]) -> Subject:
    """`approval_hash` covers the endpoints and the relation, and not what the edge itself says.

    The stored hash is part of the approval: to refresh it is to approve again.
    """
    current, stored = approval_hash(graph, edge), edge.approved_endpoints_hash
    own = [edge.note, edge.evidence, edge.derived_by, edge.edge_id,
           None if edge.source_file in stores else edge.source_file]
    return Subject("edge", edge.provenance, _canonical([current, own]),
                   () if edge.approval is None and stored is None
                   else (_canonical([edge.approval, stored]),),
                   (edge.from_id, edge.to_id), void=stored != current)


def subjects(side: Side) -> dict[tuple[str, str], Subject]:
    """Everything in one commit that can carry an approval, by its shape and its name.

    The loader writes the store's path into an artifact with no `source`, so a store that moved
    would look like new content. That default is left out of the artifact. It stays in the hash of
    an edge, so an artifact that moves to another store voids the approvals of its edges.
    """
    graph, found = side.graph, {}
    stores = _stores(side, "artifacts")
    for identifier, artifact in graph.artifacts.items():
        source = None if artifact.get("source") in stores else artifact.get("source")
        content = {**_without(artifact, LIFECYCLE_KEYS), "source": source}
        listed = artifact.get("approvals") or []
        found["artifact", identifier] = Subject(
            "artifact", str(artifact.get("status")), _canonical(content),
            tuple(_canonical(one) for one in (listed if isinstance(listed, list) else [listed])),
            (posixpath.normpath(str(source)),) if source else ())
    for identifier, risk in graph.risks.items():
        own = risk.get("acceptance_approval")
        found["risk", identifier] = Subject(
            "risk", str(risk.get("status")), _canonical(_without(risk, RISK_LIFECYCLE)),
            (_canonical(own),) if own is not None else ())
    edge_stores = _stores(side, "traceability")
    for edge in graph.edges:
        found["edge", edge.triple] = _edge_subject(graph, edge, edge_stores)
    # The loader keeps the first edge of a triple and sets the others aside. An approval on one
    # of those is still an approval that the change brings.
    for edge in graph.duplicate_edges:
        first, second = found["edge", edge.triple], _edge_subject(graph, edge, edge_stores)
        found["edge", edge.triple] = replace(first, content=first.content + second.content,
                                             approvals=first.approvals + second.approvals)
    return found


def _move(was: Subject | None, now: Subject | None) -> str:
    before, after = was.status if was else "absent", now.status if now else "removed"
    return before if before == after else f"{before} -> {after}"


def approval_findings(change: Change) -> tuple[list[str], list[str]]:
    """The approvals that approve content of this change, and every other approval it edits."""
    base, head, after = (subjects(side) for side in (change.base, change.head, change.merged))
    failures: list[str] = []
    reports: list[str] = []
    kept: dict[str, list[str]] = defaultdict(list)
    for key in sorted(base.keys() | after.keys()):
        was, now, own = base.get(key), after.get(key), head.get(key)
        before = Counter(was.approvals if was else ())
        here = Counter(now.approvals if now else ())
        new, gone = sorted((here - before).elements()), sorted((before - here).elements())
        # An endpoint can be a file, and a file name can hold an arrow. So the key is the triple, and
        # the text, which two edges can share, is only for the reader.
        name = key[1] if isinstance(key[1], str) else "{} --{}--> {}".format(*key[1])
        where = f"{name} [{_move(was, now)}]"
        edited = sorted(set((now or was).files) & change.paths.keys())
        same = was is not None and now is not None and was.content == now.content
        if new and not same:
            failures.append(
                f"{where}: this change adds or edits the approval, and it also writes the content "
                f"that the approval is for. Take the approval out, merge the content, and approve "
                f"it in the next change")
        elif new and (own is None or own.content != was.content):
            failures.append(
                f"{where}: the approval was written on content that is not the target's. Update "
                f"the change from the target, read the content again, and approve that")
        elif here and not same and not now.void:
            failures.append(
                f"{where}: this change edits the content and keeps the approval it had. Withdraw "
                f"the approval and put the status back, merge, and approve it in the next change")
        elif new or gone:
            reports.append(
                f"{where}: approval {', '.join(gone) or 'none'} -> {', '.join(new) or 'none'}"
                + (f"; this change also edits {', '.join(edited)}" if edited else ""))
        elif here and not same:
            reports.append(f"{where}: the edge or an endpoint changed, and the approval is for other "
                           f"content, so TRC-009 and TRC-013 do not count it")
        elif here and now.kind == "artifact":
            for path in edited:
                kept[path].append(name)
    reports += [f"{path}: edited, and it is the source of records that keep their approval: "
                f"{', '.join(names)}" for path, names in sorted(kept.items())]
    return failures, reports


# --------------------------------------------------------------------------
# CHG-002: the configuration
# --------------------------------------------------------------------------


def _number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _raised(old: Any, new: Any) -> bool | None:
    """True when a higher value is weaker and this one is higher. NaN compares false, so weaker."""
    return not new <= old if _number(old) and _number(new) else None


def _lowered(old: Any, new: Any) -> bool | None:
    return not new >= old if _number(old) and _number(new) else None


def _along(*strongest_first: Any) -> Callable[[Any, Any], bool | None]:
    """A direction for a key whose values have an order. A value outside it has no direction."""
    order = [_canonical(value) for value in strongest_first]

    def weaker(old: Any, new: Any) -> bool | None:
        if _canonical(old) not in order or _canonical(new) not in order:
            return None
        return order.index(_canonical(new)) > order.index(_canonical(old))
    return weaker


def _items(value: Any) -> set[str] | None:
    return None if not isinstance(value, (list, type(None))) else {_canonical(v) for v in value or []}


def _lost(old: Any, new: Any) -> bool | None:
    """True when a list no longer holds an entry it held. A new order has no direction."""
    before, after = _items(old), _items(new)
    return None if before is None or after is None or before == after else bool(before - after)


def _gained(old: Any, new: Any) -> bool | None:
    return _lost(new, old)


def _conditions(old: Any, new: Any) -> bool | None:
    """A gate that is new has no direction: the audit can take it in place of a stricter one."""
    return None if old is None else _lost(old, new)


_REQUIRED = _along(True, False)
_BAND = _along("high", "critical")
# For each key, the edit that makes a gate pass more. A key that is not here has no known direction.
WEAKER: dict[str, Callable[[Any, Any], bool | None]] = {
    "wbs.depth_policy": _along("strict", "semantic"),
    "wbs.never_terminal_above": _lowered,
    "wbs.max_children_warn": _raised,
    "risk.high_exposure_threshold": _raised,
    "risk.critical_exposure_threshold": _raised,
    "risk.require_mitigation_at_or_above": _BAND,
    "risk.require_verification_at_or_above": _BAND,
    "risk.require_residual_reduction": _REQUIRED,
    "approvals.require_witness_at_or_above": _along(*STATE_ORDER, None),
    "docs.enforce": _lost,
    "docs.max_docstring_lines": _raised,
    "traceability.perimeter.include": _lost,
    "traceability.perimeter.exclude": _gained,
    "traceability.coverage_thresholds.forward": _lowered,
    "traceability.coverage_thresholds.backward": _lowered,
    "traceability.baseline_min_provenance": _along("approved", "asserted", "derived"),
    "gherkin.require_ac_tag": _REQUIRED,
    "gherkin.require_requirement_tag": _REQUIRED,
    "gherkin.require_scenario_per_ac": _REQUIRED,
    "gates.*.conditions": _conditions,
    "audit.fail_on": _lost,
}


def _leaves(value: dict[str, Any], path: tuple[str, ...] = ()) -> Iterator[tuple[tuple[str, ...], Any]]:
    for key, child in value.items():
        if isinstance(child, dict):
            yield from _leaves(child, (*path, str(key)))
        else:
            yield (*path, str(key)), child


def config_findings(old: dict[str, Any], new: dict[str, Any]) -> list[str]:
    """Each key whose value differs, and whether the new value is weaker."""
    before, after = dict(_leaves(old)), dict(_leaves(new))
    # The audit takes the first gate of a phase, so the order of the gates is a setting too.
    before[("gates",)], after[("gates",)] = list(old.get("gates") or {}), list(new.get("gates") or {})
    found = []
    for key in sorted(before.keys() | after.keys()):
        was, now = before.get(key), after.get(key)
        if _canonical(was) == _canonical(now):
            continue
        general = ("gates", "*", key[-1]) if key[0] == "gates" and len(key) == 3 else key
        direction = WEAKER.get(".".join(general))
        weaker = direction(was, now) if direction else None
        word = {True: "weaker", False: "stricter", None: "changed, and no direction is known"}[weaker]
        found.append(f"{'.'.join(key)}: {word}: {_canonical(was)} -> {_canonical(now)}")
    return found


# --------------------------------------------------------------------------
# CHG-001 and CHG-004 to CHG-007
# --------------------------------------------------------------------------


def surface_findings(change: Change) -> list[str]:
    """Each protected path that the change edits, with its class."""
    surface = Surface(change.base.config,
                      [a["source"] for a in change.base.graph.artifacts.values() if a.get("source")])
    return [f"{match.id}: {path} {STATUS_WORDS.get(status, 'edited')}"
            for path, status in change.paths.items()
            if (match := surface.classify(path)).protected]


def _rank(state: Any) -> int:
    return STATE_ORDER.index(state) if state in STATE_ORDER else -1


def state_findings(change: Change) -> list[str]:
    """Each artifact that moves forward to a state past REVIEW."""
    found = []
    for identifier, artifact in change.merged.graph.artifacts.items():
        was, now = change.base.graph.artifacts.get(identifier, {}).get("status"), artifact.get("status")
        if _rank(now) > max(_rank(was), _rank("REVIEW")):
            found.append(f"{identifier}: {was or 'absent'} -> {now}"
                         + ("" if artifact.get("approvals") else ", with no approval"))
    return found


def _exposure(risk: dict[str, Any]) -> float | None:
    values = risk.get("probability"), risk.get("impact")
    return values[0] * values[1] if all(_number(value) for value in values) else None


def risk_findings(change: Change) -> list[str]:
    """Each risk that counts for less after the change: lowered, accepted, closed or removed."""
    thresholds = [change.base.config["risk"].get(f"{band}_exposure_threshold")
                  for band in ("high", "critical")]
    found = []
    for identifier, was in change.base.graph.risks.items():
        now = change.merged.graph.risks.get(identifier)
        if now is None:
            found.append(f"{identifier}: removed (it was {was.get('status')})")
            continue
        for key in ("probability", "impact"):
            if _number(was.get(key)) and _number(now.get(key)) and not now[key] >= was[key]:
                found.append(f"{identifier}: {key} {was[key]} -> {now[key]}")
        before, after = _exposure(was), _exposure(now)
        found += [f"{identifier}: exposure {before:.2f} -> {after:.2f} falls below {threshold}"
                  for threshold in thresholds
                  if None not in (before, after) and _number(threshold) and after < threshold <= before]
    for identifier, now in change.merged.graph.risks.items():
        was = change.base.graph.risks.get(identifier, {}).get("status")
        if now.get("status") in {"accepted", "closed"} and was != now.get("status"):
            found.append(f"{identifier}: {was or 'absent'} -> {now.get('status')}")
    return found


def graph_findings(change: Change) -> list[str]:
    """Each requirement or edge that is gone, and each edge whose label claims more."""
    base, after = change.base.graph, change.merged.graph
    found = [f"{identifier}: the requirement is removed"
             for identifier in base.requirements() if identifier not in after.artifacts]
    now = {edge.triple: edge for edge in after.edges}
    strength = {"asserted": 0, "approved": 1, "derived": 1}
    for edge in base.edges:
        other = now.get(edge.triple)
        if other is None:
            found.append(f"{edge}: the edge is removed")
        elif strength.get(other.provenance, 0) > strength.get(edge.provenance, 0):
            found.append(f"{edge}: {edge.provenance} -> {other.provenance}")
        if other and edge.status != other.status \
                and {edge.status, other.status} & {"broken", "superseded"}:
            found.append(f"{edge}: {edge.status} -> {other.status}")
    return found


def verifier_findings(change: Change) -> list[str]:
    """Each test or scenario that verified a requirement and is gone, by its record or its file."""
    base, after = change.base, change.merged
    found = []
    for edge in base.graph.edges:
        verifier = base.graph.artifacts.get(edge.from_id)
        if edge.relation != "verifies" or verifier is None:
            continue
        kept = after.graph.artifacts.get(edge.from_id)
        source = str(kept.get("source")) if kept else ""
        if kept is None:
            found.append(f"{edge.from_id}, which verified {edge.to_id}, is removed")
        elif (base.root / str(verifier.get("source"))).is_file() and not (after.root / source).is_file():
            found.append(f"{edge.from_id}, which verified {edge.to_id}: its file {source} is removed")
    for scenario, _, criterion in (derive_gherkin_tags(base.graph).triples
                                   - derive_gherkin_tags(after.graph).triples):
        for requirement in base.graph.follow(criterion, "verifies") or ["no requirement"]:
            found.append(f"{scenario} no longer executes {criterion}, which verifies {requirement}")
    return found


# --------------------------------------------------------------------------
# The verdict
# --------------------------------------------------------------------------


def judge(change: Change, as_target: Change) -> Verdict:
    """Seven checks. `as_target` is the same change, read with the target's configuration."""
    verdict = Verdict("validate-change")

    def report(check_id: str, findings: list[str], does: str, does_not: str) -> None:
        if findings:
            verdict.warn(check_id, f"{does} ({len(set(findings))})", findings)
        else:
            verdict.ok(check_id, does_not)

    failures, approvals = approval_findings(change)
    if as_target is not change:
        failures = sorted({*failures, *approval_findings(as_target)[0]})
    if failures:
        verdict.fail("CHG-003", f"an approval counts only for content that the target already has "
                                f"({len(failures)})", failures)
    if approvals or not failures:
        report("CHG-003", approvals, "approvals added, edited or removed",
               "no approval is added, edited or removed")
    report("CHG-002", config_findings(change.base.config, change.merged.config),
           "the configuration that is in force changes", "no configuration key changes")
    report("CHG-001", surface_findings(change), "protected paths are edited",
           "no protected path is edited")
    report("CHG-004", state_findings(change), "artifacts move past REVIEW",
           "no artifact moves past REVIEW")
    report("CHG-005", risk_findings(change), "risks are lowered, accepted, closed or removed",
           "no risk is lowered, accepted, closed or removed")
    report("CHG-006", graph_findings(change),
           "requirements or edges are removed, or an edge claims more",
           "no requirement or edge is removed, and no edge claims more")
    report("CHG-007", verifier_findings(change),
           "tests or scenarios that verified a requirement are removed",
           "no test or scenario that verified a requirement is removed")
    return verdict


def evaluate(repository: pathlib.Path, base_ref: str, head_ref: str) -> Verdict:
    """Check the three commits out beside each other, in a directory that is removed after."""
    base, head = commit_of(repository, base_ref), commit_of(repository, head_ref)
    with tempfile.TemporaryDirectory() as private:
        area = pathlib.Path(private).resolve()
        clone(repository, area / "git")
        after = merged(area / "git", base, head)
        # This stops on a link or a submodule that differs, so no store of the change is a link
        # to a file outside it.
        paths = dict(differences(area / "git", base, after))

        def side(name: str, commit: str) -> Side:
            git_bytes(area / "git", "worktree", "add", "--quiet", "--detach",
                      str(area / name), commit)
            return loaded(name, commit)

        def loaded(name: str, commit: str, config: dict[str, Any] | None = None) -> Side:
            try:
                return Side(area / name, *load_graph(str(area / name), config))
            except GraphError as error:
                # The text can hold a value that the change wrote.
                raise GraphError(f"{name} ({commit[:12]}) cannot be read: {shown(str(error))}") from None

        change = Change(side("base", base), side("head", head), side("merged", after), paths)
        as_target = change
        if _canonical(change.base.config) != _canonical(change.merged.config):
            as_target = replace(change, head=loaded("head", head, change.base.config),
                                merged=loaded("merged", after, change.base.config))
        verdict = judge(change, as_target)
    verdict.metrics = {"base": base, "head": head, "evaluated": after, "changed_paths": len(paths)}
    return verdict


def lines_of(verdict: Verdict) -> list[str]:
    """The whole report. Nothing is cut, because a cut line is an edit that nobody reports."""
    lines = [f"{verdict.validator}: {verdict.status}"]
    for check in verdict.checks:
        if check.status != PASS:
            lines.append(f"  [{check.status}] {check.id}  {check.message}")
            lines += [f"           - {shown(item)}" for item in check.evidence]
    passed = sum(check.status == PASS for check in verdict.checks)
    return [*lines, "", f"  {passed}/{len({check.id for check in verdict.checks})} checks have "
                        f"nothing to report"]


def summary_of(verdict: Verdict) -> str:
    """The report as Markdown. Each line of the change is in a code block, so it cannot add one."""
    parts = ["### What this change does to the governance state\n",
             "Read each line before the merge. No check judges whether a WARN line is right.\n"]
    for check in verdict.checks:
        if check.status != PASS:
            parts.append(f"**{check.id} {check.status}**: {check.message}\n")
            parts.append("".join(f"    {shown(item)[:SUMMARY_LINE]}\n" for item in check.evidence))
    if len(parts) == 2:
        parts[1] = "No check has a line to report.\n"
    text = "\n".join(parts) + "\n"
    if len(text.encode()) <= SUMMARY_LIMIT:
        return text
    failed = " CHG-003 fails." if verdict.status == FAIL else ""
    return f"{parts[0]}\nThe report is too long for this page.{failed} Read it in the log.\n\n"


def main() -> int:
    parser = base_parser(__doc__.splitlines()[0])
    parser.add_argument("--base", required=True, help="the commit the change targets")
    parser.add_argument("--head", default="HEAD", help="the commit of the change (default: HEAD)")
    parser.add_argument("--summary", default=None, metavar="PATH",
                        help="also add the report to this file as Markdown, for example "
                             "$GITHUB_STEP_SUMMARY")
    args = parser.parse_args()

    def run() -> int:
        verdict = evaluate(pathlib.Path(args.root).resolve(), args.base, args.head)
        payload = {**verdict.to_dict(), **envelope(args.root)}
        write_out(args.out, payload)
        if args.summary:
            page = pathlib.Path(args.summary)
            earlier = page.read_text() if page.is_file() else ""
            atomic_write_text(page, earlier + summary_of(verdict))
        print(json.dumps(payload, indent=2) if args.json else "\n".join(lines_of(verdict)))
        return verdict.exit_code

    return guarded(run, args, "validate-change")


if __name__ == "__main__":
    sys.exit(main())
