#!/usr/bin/env python3
"""Validate that approvals bind a human, not just a name.

specup.md s59 reserves a class of decision for a named human: business scope, requirement and
architecture baselines, high-risk acceptance, breaking API changes, security exceptions and
release. s31 adds "generated does not mean approved". Until this module existed, none of that
was checked, and the README said so plainly: an agent could run `approve_edge.py
--by product-owner` exactly as a human could, so `approved` meant "someone took accountability
under this name", never "a human checked this".

This closes that, and the mechanism is the one the README already named as the only real
anchor: `approval.commit` pointing at a signed commit, verified against git.

An approval therefore has a provenance level, exactly as a traceability edge does:

    witnessed   the commit resolves AND its SSH signature verifies against the project's
                allowed signers
    claimed     a name and a date, and nothing tying them to a person

The trust root is a version-controlled project artifact, `.specify/governance/allowed-signers`,
and NOT the operator's global git config. That matters: a trust root a reviewer cannot see in
the diff is one the agent could have written. Signature verification runs with
`-c gpg.ssh.allowedSignersFile=<that file>` so the answer depends only on what is committed.

Only SSH signatures count. git checks an OpenPGP or X.509 signature against the keyring of the
machine that runs the check, not against this file, so any key on that machine could approve.
This module reads the signature from the commit, refuses every other format by name, and calls
`ssh-keygen` by its absolute path, so that a `gpg.ssh.program` in `.git/config` cannot answer.
The trust level and the revocation file that `.git/config` can set are set here too, and git
runs in UTC, because git gives ssh-keygen the commit time in the local time of the machine.

The trust root is read once, before this check's first git call, and ssh-keygen gets a copy
that holds only the key lines that passed the line check. A line that fails the check is a
finding and verifies nothing: a key type that some OpenSSH versions do not read, a time limit
without `Z`, a character that is not printable ASCII (a line that a person reads as a comment
can be a key to ssh-keygen), and a line that ssh-keygen could read in another way than this
module. git does not fetch a missing object during the check (`GIT_NO_LAZY_FETCH`), because a
fetch runs a program that `.git/config` names.

Does NOT compare the person that a key is listed for with the committer or with the approver's
name: git finds the person from the key. APV-003 compares names only.

    validate_approvals.py --json

Exit 0 if every approval in scope holds, 1 if one does not, 2 if the graph will not load or
git or ssh-keygen is needed and unavailable — a missing git binary is a setup fault, not a governance
failure, and collapsing the two would report a broken environment as a broken project.
"""

from __future__ import annotations

import base64
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
from typing import Any, Iterable

from bootstrap import atomic_write_text
from openup_model import (
    GitUnavailable,
    Verdict,
    base_parser,
    git,
    resolve_graph,
    record,
    record_warning,
    run,
)

# Where the named humans come from. Authored, never generated: who may decide something is a
# fact about an organisation, and no validator can recompute it.
APPROVAL_MATRIX = ".specify/governance/approval-matrix.md"
DEFAULT_ALLOWED_SIGNERS = ".specify/governance/allowed-signers"

# The key types that every OpenSSH in use reads the same way: the plain key types that
# `ssh -Q key-plain` lists on OpenSSH 10.2p1. DSA is gone from OpenSSH 10, so a DSA line could
# verify on one machine and not on another.
ACCEPTED_KEY_TYPES = (
    "ssh-ed25519", "sk-ssh-ed25519@openssh.com",
    "ecdsa-sha2-nistp256", "ecdsa-sha2-nistp384", "ecdsa-sha2-nistp521",
    "sk-ecdsa-sha2-nistp256@openssh.com", "ssh-rsa",
)

# One key line of the trust root: `<principals> [<options>] <keytype> <key> [<comment>]`.
# Stricter than ssh-keygen on purpose. Each option value is in double quotes, with no backslash
# and no quote in it, and a quoted principal ends at white space. ssh-keygen reads a backslash
# and a quote that touches the next word in its own way, so a line that uses them could show a
# reader one key type and time limit and show ssh-keygen another.
_VALUE = r'"[^"\\]*"'
_OPTION = rf"(?:cert-authority|namespaces={_VALUE}|valid-(?:after|before)={_VALUE})"
_KEY_LINE = re.compile(
    rf'[ \t]*(?P<principals>"[^"\\]+"|[^\s"\\]+)[ \t]+'
    rf"(?:(?P<options>{_OPTION}(?:,{_OPTION})*)[ \t]+)?"
    rf"(?P<type>[A-Za-z0-9@.-]+)[ \t]+(?P<key>[A-Za-z0-9+/]+={{0,2}})(?:[ \t]+.*)?",
    re.IGNORECASE)
_TIME_LIMIT = re.compile(r'(valid-(?:after|before))="([^"]*)"', re.IGNORECASE)
# A time that ssh-keygen reads as UTC. It reads a final Z, z or UTC as UTC (measured on OpenSSH
# 10.2p1); its manual names Z only.
_UTC_TIME = re.compile(r"\d{8}(?:\d{4}(?:\d{2})?)?(?:Z|UTC)", re.IGNORECASE)

# The environment of every git call for an approval. No lazy fetch: in a partial clone, a missing
# object makes git fetch it, and the fetch runs a program that `.git/config` names, which could
# change the trust root during the check. UTC: git gives ssh-keygen the commit time in local
# time, so a time limit read near a clock change would depend on the machine.
_GIT_ENV = {"GIT_NO_LAZY_FETCH": "1", "TZ": "UTC"}

# How git names the format of a signature: by its first line (gpg-interface.c). The header that
# holds it depends on the object format of the repository.
SIGNATURE_FORMATS = (
    (b"-----BEGIN SSH SIGNATURE-----", "SSH"),
    (b"-----BEGIN PGP SIGNATURE-----", "OpenPGP"),
    (b"-----BEGIN PGP MESSAGE-----", "OpenPGP"),
    (b"-----BEGIN SIGNED MESSAGE-----", "X.509"),
)
SIGNATURE_HEADER = {"sha1": b"gpgsig ", "sha256": b"gpgsig-sha256 "}

# Governance states at or beyond which an approval must be witnessed. Ordered, so a config
# value names a floor rather than a set.
STATE_ORDER = ["DRAFT", "REVIEW", "APPROVED", "BASELINED", "IMPLEMENTED", "VERIFIED", "ACCEPTED"]

# A markdown table row, split into its cells. The matrix is authored prose, so this stays
# deliberately forgiving — a name a human can read in the table is a name this must find.
_TABLE_ROW = re.compile(r"^\s*\|(?P<body>.*)\|\s*$")
_SEPARATOR = re.compile(r"^[\s|:-]+$")

# Cells that are structure rather than a person.
_NOT_A_NAME = re.compile(
    r"^(?:|-|—|n/?a|tbd|none|who\s+approves|who|decision|gate|rule|recorded\s+as|"
    r"required\s+evidence|what\s+must\s+be\s+recorded|when\s+the\s+remediation\s+is\s+due)$",
    re.IGNORECASE,
)


def _git(root, *args: str, text: bool = True) -> subprocess.CompletedProcess:
    """Run git for an approval that declares a commit. A missing git is `GitUnavailable`, exit 2.

    A project whose approvals declare commits, evaluated where git cannot answer, has produced
    no verdict, and saying so is different from saying the approvals are bad.
    """
    return git(root, *args, needed_for="an approval declares a commit", text=text, env=_GIT_ENV)


def _blob_type(key: str) -> str | None:
    """The key type that a base64 key holds in its first field, or None when it holds none."""
    try:
        blob = base64.b64decode(key, validate=True)
    except ValueError:  # binascii.Error is a ValueError
        return None
    size = int.from_bytes(blob[:4], "big") if len(blob) >= 4 else -1
    name = blob[4:4 + size]
    return name.decode("ascii", "replace") if size >= 0 and len(name) == size else None


def signer_lines(data: bytes, where: str) -> tuple[list[str], list[str]]:
    """The key lines of the trust root that pass the check, and a finding for each that fails.

    The file is git's `gpg.ssh.allowedSignersFile`. Lines are split and comments are found the
    way ssh-keygen finds them: a line ends at a newline only, and a comment line starts with `#`
    after spaces, tabs and carriage returns. Each other line that is not blank is a key line to
    ssh-keygen, so it is checked here, and only a line that passes goes into the copy that
    ssh-keygen reads.
    """
    accepted: list[str] = []
    findings: list[str] = []
    for number, raw in enumerate(data.split(b"\n"), start=1):
        line = raw[:-1] if raw.endswith(b"\r") else raw
        bare = line.lstrip(b" \t\r")
        if not bare or bare.startswith(b"#"):
            continue
        place = f"{where}:{number}"
        if any(byte != 0x09 and not 0x20 <= byte <= 0x7E for byte in line):
            findings.append(f"{place}: the line holds a character that is not printable ASCII, so "
                            f"a person and ssh-keygen can read it differently")
            continue
        match = _KEY_LINE.fullmatch(line.decode("ascii"))
        if match is None:
            findings.append(f"{place}: the line is not <principals> [<options>] <keytype> <key>, "
                            f"with each option value in double quotes, so ssh-keygen can read it "
                            f"in another way or skip it")
            continue
        problems = []
        if match["type"] not in ACCEPTED_KEY_TYPES:
            problems.append(f"the key type {match['type']} is not accepted; use one of "
                            f"{', '.join(ACCEPTED_KEY_TYPES)}")
        elif _blob_type(match["key"]) != match["type"]:
            problems.append(f"the key is not a {match['type']} key, so ssh-keygen skips the line")
        for name, value in _TIME_LIMIT.findall(match["options"] or ""):
            if not _UTC_TIME.fullmatch(value):
                problems.append(f'{name.lower()}="{value}" is not YYYYMMDD[HHMM[SS]] followed by '
                                f"Z; ssh-keygen reads a time without Z in the time zone of the "
                                f"machine")
        findings.extend(f"{place}: {problem}" for problem in problems)
        if not problems:
            accepted.append(match.group(0).strip())
    return accepted, findings


def signature_format(root, sha: str) -> str:
    """The format of the commit's signature as git reads it: SSH, OpenPGP, X.509, unknown, or
    none. The header and the first line are compared byte for byte, as git compares them.
    """
    found = _git(root, "rev-parse", "--show-object-format")
    header = SIGNATURE_HEADER.get((found.stdout or "").strip(), SIGNATURE_HEADER["sha1"])
    commit = _git(root, "cat-file", "commit", sha, text=False)
    for line in commit.stdout.split(b"\n"):
        if not line:
            break  # the end of the headers
        if line.startswith(header):
            value = line[len(header):]
            return next((name for start, name in SIGNATURE_FORMATS if value.startswith(start)),
                        "unknown")
    return "none"


def _ssh_keygen(root) -> str:
    """The ssh-keygen that PATH names, from the absolute PATH entries outside the repository.

    An empty or a relative entry names the working directory, which can be the repository under
    check, and an entry inside the repository, such as an activated `.venv/bin`, holds files
    that the repository supplies. Either could hold a file named ssh-keygen.
    Does NOT protect the lookup of git itself, which uses the whole of PATH.
    """
    inside = pathlib.Path(root).resolve()
    entries = [entry for entry in os.environ.get("PATH", os.defpath).split(os.pathsep)
               if os.path.isabs(entry)
               and inside not in (path := pathlib.Path(entry).resolve(), *path.parents)]
    found = shutil.which("ssh-keygen", path=os.pathsep.join(entries))
    if found is None:
        raise GitUnavailable("ssh-keygen is not in an absolute PATH entry outside the repository, "
                             "and an approval declares an SSH-signed commit to verify")
    return found


def _cells(line: str) -> list[str] | None:
    """The cells of one markdown table row, or None if this is not a row."""
    match = _TABLE_ROW.match(line)
    if not match or _SEPARATOR.match(line):
        return None
    return [cell.strip().strip("`*_ ") for cell in match.group("body").split("|")]


def named_humans(root) -> set[str]:
    """Every name the approval matrix records as accountable for something.

    Reads only the "who" column of each table, found by its header. Scraping every cell would
    treat "Business scope" and "security review" as approvers, which would make APV-000 pass on
    the shipped template — the exact opposite of what it is for.

    The matrix ships with those cells blank and says why that matters: "If nobody is named
    here, anyone can override anything and the gate is decorative." **An empty result is a
    finding, not an error**, and APV-000 is where it is reported.
    """
    path = root / APPROVAL_MATRIX
    if not path.is_file():
        return set()

    names: set[str] = set()
    who_column: int | None = None
    lines = path.read_text().splitlines()

    for index, line in enumerate(lines):
        cells = _cells(line)
        if cells is None:
            # A blank line ends a table, so a stale column index cannot leak into the next one.
            if not line.strip():
                who_column = None
            continue

        # A header row is the one a separator row follows. Detecting it any other way reads a
        # body cell containing the word "approvals" as a column heading, and then every
        # subsequent row is read from the wrong column.
        following = lines[index + 1] if index + 1 < len(lines) else ""
        if _TABLE_ROW.match(following) and _SEPARATOR.match(following):
            who_column = next(
                (i for i, cell in enumerate(cells)
                 if cell.lower().startswith("who") or "approve" in cell.lower()),
                None,
            )
            continue

        if who_column is None or who_column >= len(cells):
            # The Overrides table has no "who" heading: its rows are question/answer pairs, and
            # the question is in the first cell. Read the answer beside it.
            if len(cells) == 2 and cells[0].lower().startswith("who"):
                names.update(_split_names(cells[1]))
            continue

        names.update(_split_names(cells[who_column]))

    return names


def _split_names(cell: str) -> set[str]:
    """One matrix cell into the names it holds. A cell may list several, or a standing group."""
    if not cell or _NOT_A_NAME.match(cell):
        return set()
    found = set()
    for candidate in re.split(r",|/| or | and ", cell):
        candidate = candidate.strip().strip("`*_ ")
        if not candidate or candidate.startswith(("GATE-", "REQ-", "ADR-", "RISK-")):
            continue
        if len(candidate.split()) > 6:
            continue
        found.add(candidate)
    return found


def approvals_in_scope(graph) -> list[dict[str, Any]]:
    """Every approval in the graph, tagged with what it approves and that thing's state.

    Three shapes, all defined by `$defs/approval`: an artifact carries a list under
    `approvals`, an edge carries a single object under `approval`, and a risk carries one
    under `acceptance_approval`. They are collected into one list so a check reads "every
    approval" rather than "every approval on an artifact, and separately".

    The risk shape was missing until SpecUP governed itself and accepted a risk of its own.
    Accepting a live risk is the §59 decision most likely to be taken quietly — the schema
    says so in that field's own description, and RISK-000 requires the approval to be there —
    yet every APV check looked straight past it, so the one approval in this repository was
    the one nothing verified. That is the shape of the gap worth naming: the checks covered
    the stores an approval is usually written in, not the decision class they exist to cover.

    Registered as `state: "accepted"`, which is a risk status rather than a governance state.
    Deliberate: `require_witness_at_or_above` names artifact states, and mapping a risk
    acceptance onto one of them would let a floor set for requirement baselines silently start
    failing risk acceptances too. `accepted` is not in `STATE_ORDER`, so `_at_or_above` returns
    False for it and APV-005 skips it by construction rather than by a special case. APV-001 to
    APV-004 all apply, so a risk accepted with no commit still warns.
    """
    found: list[dict[str, Any]] = []

    for artifact_id, artifact in sorted(graph.artifacts.items()):
        for approval in artifact.get("approvals", []) or []:
            found.append({
                "subject": artifact_id,
                "state": artifact.get("status", "DRAFT"),
                "approval": approval,
            })

    for risk_id, risk in sorted(getattr(graph, "risks", {}).items()):
        approval = risk.get("acceptance_approval") or {}
        if approval:
            found.append({
                "subject": f"{risk_id} (accepted)",
                "state": "accepted",
                "approval": approval,
            })

    for edges in (graph.out.values() if hasattr(graph, "out") else []):
        for edge in edges:
            approval = getattr(edge, "approval", None) or {}
            if approval:
                found.append({
                    "subject": f"{edge.from_id} --{edge.relation}--> {edge.to_id}",
                    "state": "APPROVED",
                    "approval": approval,
                })

    return found


def _verify(root, entries, resolved, accepted: list[str]) -> tuple[list[str], dict[str, bool]]:
    """Verify each resolved commit against the accepted key lines: (findings, verified by sha).

    ssh-keygen reads a private copy that holds only the accepted lines, so a line that failed the
    check can witness nothing. The settings that `.git/config` could use to change the answer
    are given here: the program, the trust level and the revocation file.
    """
    findings: list[str] = []
    verified: dict[str, bool] = {}
    with tempfile.TemporaryDirectory() as private:
        copy = pathlib.Path(private) / "allowed-signers"
        atomic_write_text(copy, "".join(f"{line}\n" for line in accepted))
        for entry in entries:
            sha = entry["approval"]["commit"]
            if not resolved.get(sha):
                continue  # APV-001 already reported it; one defect, one finding.
            kind = signature_format(root, sha)
            if kind != "SSH":
                findings.append(
                    f"{entry['subject']}: commit {sha} "
                    + ("is not signed" if kind == "none"
                       else f"is signed in the {kind} format, and only SSH signatures count, "
                            f"because git checks the others against the machine's keyring")
                )
                continue
            result = _git(
                root,
                "-c", f"gpg.ssh.allowedSignersFile={copy}",
                "-c", f"gpg.ssh.program={_ssh_keygen(root)}",
                "-c", "gpg.minTrustLevel=fully",
                "-c", f"gpg.ssh.revocationFile={os.devnull}",
                "verify-commit", "--raw", sha,
            )
            verified[sha] = result.returncode == 0
            if not verified[sha]:
                detail = (result.stderr or "").strip().splitlines()
                findings.append(
                    f"{entry['subject']}: commit {sha} has no signature this project trusts"
                    + (f" — {detail[-1]}" if detail else "")
                )
    return findings, verified


def _at_or_above(state: str, floor: str) -> bool:
    """True when `state` is at or beyond `floor` in the governance state machine."""
    if floor not in STATE_ORDER:
        return False
    if state not in STATE_ORDER:
        return False
    return STATE_ORDER.index(state) >= STATE_ORDER.index(floor)


def validate(args: Any) -> Verdict:
    graph, config = resolve_graph(args)
    verdict = Verdict("validate-approvals")
    root = graph.root

    settings = config.get("approvals", {}) or {}
    signers_path = settings.get("allowed_signers", DEFAULT_ALLOWED_SIGNERS)

    # Off by default, and that is a decision rather than timidity. Defaulting this to BASELINED
    # would fail the first audit of every project that upgrades, over approvals recorded before
    # the field existed — the brownfield failure `existing-project.md` is written against.
    # APV-004 warns on every claimed approval regardless, so the gap is visible from day one;
    # raising the floor is the deliberate act that makes it consequential.
    witness_floor = settings.get("require_witness_at_or_above", None)

    scope = approvals_in_scope(graph)
    humans = named_humans(root)

    # APV-000 — the matrix names somebody.
    #
    # Checked first because every other check is weaker without it. A matrix with an empty
    # "who" column does not constrain anyone, and the template says so in its own words.
    record(
        verdict, "APV-000",
        [] if humans else [
            f"{APPROVAL_MATRIX} names no approver — with the 'who' column blank, anyone can "
            f"approve anything and the matrix is decorative"
        ],
        f"the approval matrix names {len(humans)} approver(s)",
    )

    declared_commits = [entry for entry in scope if entry["approval"].get("commit")]

    # The trust root is read here, once, before this check's first git call. Nothing that runs
    # during the check can then change the file that is checked or the file that ssh-keygen reads.
    signers = root / signers_path
    trust_root = signers.read_bytes() if signers.is_file() else None

    # APV-001 — a declared commit resolves to a real commit in this repository.
    resolved: dict[str, bool] = {}
    unresolvable: list[str] = []
    if declared_commits:
        if _git(root, "rev-parse", "--git-dir").returncode != 0:
            raise GitUnavailable(
                f"{root} is not a git repository, and {len(declared_commits)} approval(s) "
                f"declare a commit to verify against"
            )
        for entry in declared_commits:
            sha = entry["approval"]["commit"]
            ok = _git(root, "cat-file", "-e", f"{sha}^{{commit}}").returncode == 0
            resolved[sha] = ok
            if not ok:
                unresolvable.append(
                    f"{entry['subject']}: approval names commit {sha}, which is not a commit "
                    f"in this repository"
                )
    record(
        verdict, "APV-001", unresolvable,
        f"every declared approval commit resolves ({len(declared_commits)} checked)",
    )

    # APV-002 — that commit carries an SSH signature that verifies against the project's signers.
    #
    # `-c gpg.ssh.allowedSignersFile` is what makes the trust root the committed file rather
    # than whatever the operator happens to have configured. Without it the same repository
    # would verify differently on two machines, and the check would be about the machine. For
    # the same reason, no other signature format is given to git, and `_verify` sets what
    # `.git/config` could set. The file that git reads is a private copy of the accepted lines.
    accepted, unwitnessed = (signer_lines(trust_root, signers_path) if trust_root is not None
                             else ([], []))
    verified: dict[str, bool] = {}
    if declared_commits and trust_root is None:
        unwitnessed.append(
            f"{signers_path} does not exist, so no signature can be verified — this file is "
            f"the project's trust root and belongs in version control"
        )
    elif declared_commits:
        failures, verified = _verify(root, declared_commits, resolved, accepted)
        unwitnessed.extend(failures)
    witnessed = sum(1 for entry in declared_commits if verified.get(entry["approval"]["commit"]))
    record(
        verdict, "APV-002", unwitnessed,
        f"{witnessed} approval(s) are witnessed by a verified signature, against "
        f"{len(accepted)} key line(s) in {signers_path}",
    )

    # APV-003 — the name on an approval is one the matrix records.
    unknown = [
        f"{entry['subject']}: approved by '{entry['approval'].get('by')}', who is not named "
        f"in {APPROVAL_MATRIX}"
        for entry in scope
        if humans and entry["approval"].get("by") not in humans
    ]
    record(
        verdict, "APV-003", unknown,
        f"every approval names someone the matrix records ({len(scope)} checked)",
    )

    # APV-004 — an approval with no commit is claimed, not witnessed.
    #
    # WARN, not FAIL, and the reason is a migration rather than a judgement: `commit` is
    # optional in the schema and existing approvals predate this check. `require_witness_at_or_
    # above` is the ratchet — set it, and the states at or beyond that floor start failing.
    claimed = [
        f"{entry['subject']}: approved by '{entry['approval'].get('by')}' with no commit, so "
        f"nothing ties the approval to a person"
        for entry in scope if not entry["approval"].get("commit")
    ]
    record_warning(
        verdict, "APV-004", claimed,
        f"every approval declares a commit ({len(scope)} checked)",
    )

    # The ratchet. Unlike APV-004 this one fails, and only for the states the project has
    # decided must be witnessed. Witnessed means that APV-002 verified the signature: a commit
    # that only resolves is still a claim.
    # A floor that is not a state would check no approval and pass, so it fails here.
    must_witness = [
        entry for entry in scope
        if witness_floor and _at_or_above(entry["state"], witness_floor)
    ]
    unwitnessed_at_floor = [
        f"{entry['subject']} is {entry['state']}, at or above the '{witness_floor}' floor, and "
        f"its approval is claimed rather than witnessed"
        for entry in must_witness
        if not (entry["approval"].get("commit") and verified.get(entry["approval"]["commit"]))
    ] + ([
        f"approvals.require_witness_at_or_above is '{witness_floor}', which is not one of "
        f"{', '.join(STATE_ORDER)}, so no approval would be checked"
    ] if witness_floor and witness_floor not in STATE_ORDER else [])
    record(
        verdict, "APV-005", unwitnessed_at_floor,
        f"every approval at or above '{witness_floor}' is witnessed "
        f"({len(must_witness)} checked)" if witness_floor
        else "no witness floor is set; approvals.require_witness_at_or_above turns this on",
    )

    verdict.metrics = {
        "approvals": len(scope),
        "witnessed": witnessed,
        "claimed": len(claimed),
        "named_approvers": sorted(humans),
        "witness_floor": witness_floor,
    }
    return verdict


if __name__ == "__main__":
    sys.exit(run(validate, base_parser(__doc__.splitlines()[0])))
