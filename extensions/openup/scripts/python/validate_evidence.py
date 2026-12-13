#!/usr/bin/env python3
"""Check the evidence records a gate scores: that each one conforms, and that each one is current.

REQ-GATE-0007: a gate must reject evidence that does not name the commit it tested.
REQ-GATE-0008: a gate must reject evidence for a commit that is not current for the perimeter.

A gate used to accept any JSON file with the right key. With `acceptance-results.json` set to
`{"total": 1}`, the Construction gate passed. A record now carries an envelope that names the
commit it describes (`evidence.schema.json`), and this module reads two things from it:

    EVD-000  FAIL  a record does not conform to evidence.schema.json, so it names no commit
    EVD-001  FAIL  a record names a commit that is not current for the perimeter

A record is current when it names HEAD, or when the diff from its commit to HEAD touches nothing
inside the traceability perimeter. A record that names a commit this repository does not hold is
not current. The check reads committed files. Whether the working tree is dirty is stated in the
envelope of the verdict, and it is not judged here.

Exit 2 when git is needed and not usable: a missing binary, or a project that is not a git
repository. That is a setup fault. A record that fails EVD-000 is rejected before git is asked.

This does NOT check that a record is true. A person can still write `{"status": "passed"}` with a
valid commit and a made-up producer, and nothing here can tell. It does NOT check that a record
exists: a missing record fails the condition that reads it. EVD-002, that every registered scenario
is among the passed ones, has no approved wording and is not built.
"""

from __future__ import annotations

import json
import pathlib
import sys
from dataclasses import dataclass, field
from typing import Any

from openup_model import (
    GitUnavailable,
    Verdict,
    base_parser,
    git,
    resolve_graph,
    record,
    run,
    schema_errors,
)

EVIDENCE_DIR = ".specify/evidence"
SCHEMA = "evidence.schema.json"

# The file a gate reads, and the entry of the schema's `$defs` that describes it.
RECORDS = {
    "acceptance-results.json": "acceptanceResults",
    "security-review.json": "securityReview",
    "security-validation.json": "securityValidation",
}


@dataclass
class Record:
    """One evidence file, read and judged. `present` is False when there is no file."""

    name: str
    present: bool
    document: dict[str, Any] | None = None
    conformity: list[str] = field(default_factory=list)
    freshness: list[str] = field(default_factory=list)

    @property
    def problems(self) -> list[str]:
        """Everything wrong with the record. Empty means a gate may score it."""
        return [*self.conformity, *self.freshness]


def _conformity(path: pathlib.Path, rel: str, name: str) -> tuple[dict[str, Any] | None, list[str]]:
    """Read one record and check its shape. Return the document, and what is wrong with it."""
    try:
        document = json.loads(path.read_text())
    except json.JSONDecodeError as exc:
        return None, [f"{rel}: not valid JSON: {exc}"]
    except (OSError, UnicodeDecodeError) as exc:
        return None, [f"{rel}: cannot read: {exc}"]
    problems = [f"{rel}: {message}" for message in schema_errors(document, SCHEMA,
                                                                 definition=RECORDS[name])]
    return (document if isinstance(document, dict) else None), problems


def _freshness(graph: Any, rel: str, commit: str) -> list[str]:
    """What is wrong with a record that names `commit`. Raise GitUnavailable if git cannot answer.

    Does NOT look at the working tree. A path in the diff counts when it is inside the
    traceability perimeter, as the project configured it.
    """
    root = graph.root
    needed = "evidence names a commit to check against"
    if git(root, "rev-parse", "--git-dir", needed_for=needed).returncode != 0:
        raise GitUnavailable(f"{root} is not a git repository, and {rel} names a commit to check "
                             f"against")
    head = git(root, "rev-parse", "HEAD", needed_for=needed)
    if head.returncode != 0:
        raise GitUnavailable(f"{root} has no commit to compare {rel} with")
    if commit == head.stdout.strip():
        return []
    if git(root, "cat-file", "-e", f"{commit}^{{commit}}", needed_for=needed).returncode != 0:
        return [f"{rel}: names commit {commit}, which is not a commit in this repository"]
    diff = git(root, "diff", "--name-only", "--no-renames", "--relative",
               # .gitmodules can tell git to leave a changed submodule out of a diff.
               "--ignore-submodules=none", commit, "HEAD", "--", ".",
               needed_for=needed)
    if diff.returncode != 0:
        detail = (diff.stderr or "").strip().splitlines()
        raise GitUnavailable(f"git could not compare {commit} with HEAD"
                             + (f": {detail[-1]}" if detail else ""))
    touched = [path for path in diff.stdout.splitlines() if graph.in_perimeter(path)]
    if not touched:
        return []
    shown = ", ".join(touched[:5]) + (f" and {len(touched) - 5} more" if len(touched) > 5 else "")
    return [f"{rel}: names commit {commit[:12]}, and {len(touched)} file(s) in the perimeter have "
            f"changed since: {shown}"]


def read_record(graph: Any, name: str) -> Record:
    """Read one evidence record, and judge its shape and then its commit.

    The shape comes first and needs no git. A record that does not conform names no commit that
    can be trusted, so git is asked only about a record that does. Raises GitUnavailable when it
    must ask and cannot. Does NOT decide what the record's own fields mean: `status` and the
    counts are the gate condition's to read.
    """
    path = graph.root / EVIDENCE_DIR / name
    if not path.is_file():
        return Record(name, present=False)
    rel = f"{EVIDENCE_DIR}/{name}"
    document, conformity = _conformity(path, rel, name)
    if conformity or document is None:
        return Record(name, present=True, document=document, conformity=conformity)
    return Record(name, present=True, document=document,
                  freshness=_freshness(graph, rel, document["subject"]["git_commit"]))


def validate(args: Any) -> Verdict:
    """Judge every evidence record that is present. A record that is absent is not judged here."""
    graph, _ = resolve_graph(args)
    records = [read_record(graph, name) for name in sorted(RECORDS)]
    present = [item for item in records if item.present]

    verdict = Verdict("validate-evidence")
    record(verdict, "EVD-000", [problem for item in present for problem in item.conformity],
           f"{len(present)} evidence record(s) conform to {SCHEMA}")
    record(verdict, "EVD-001", [problem for item in present for problem in item.freshness],
           f"{len(present)} evidence record(s) name HEAD, or a commit with no change to the "
           f"perimeter since")
    verdict.metrics = {
        "present": [item.name for item in present],
        "absent": [item.name for item in records if not item.present],
    }
    return verdict


def main() -> int:
    """Run the two checks. Return 0, 1 when a record is rejected, or 2 when git cannot answer.

    Does NOT write anything, and does NOT touch the working tree.
    """
    return run(validate, base_parser(__doc__.splitlines()[0]))


if __name__ == "__main__":
    sys.exit(main())
