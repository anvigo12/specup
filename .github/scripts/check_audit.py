#!/usr/bin/env python3
"""Compare the violations the audit reports with the ones this repository is known to have.

The self-audit fails today for documented reasons, so "the audit must pass" cannot be the gate, and
a threshold must not move to make it pass. The two sets must be equal, line by line: a check id
and the violation. A new violation is red, also under a check that already fails. A known one that
no longer happens is red too, unless the change also removes its line from the list.

The list is the target branch's. With `--with-change-list`, the list of the evaluated commit is
read as data: HEAD of the tree, which is the change merged into its target. It counts where it
removes lines from the target's list. So a change that repairs a violation and removes its line
is green, and the run names the line as `repaired`. Nothing checks that the repair is a real one:
a person reads that line. A removed line whose violation still happens is red.

A line that the list adds is red, with one exception. A risk that nobody has accepted yet fails
the audit, and CHG-003 refuses an acceptance in the change that writes the risk. So a change may
add the lines that its own newly open risks cause, and the run names each one as `DECLARED`. The
audit runs a second time as if those risks were accepted, and only a line that is then gone may
be added. A record that breaks its schema fails both times, so its line may not.

The exposure of a risk, the threshold beside it and the count of violations are not compared. A risk
that is assessed again is the same violation. The gates of Construction and Transition have a line of
their own for a risk that becomes critical. In Inception and Elaboration, nothing here reports that a
listed risk grew.

Run the copy that belongs to the base branch. Exit 0 when the sets are equal, 1 when they differ,
and 2 when the audit or the evaluated list could not be read.
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import re
import subprocess
import sys

BASE = pathlib.Path(__file__).resolve().parent.parent.parent
SCRIPTS = BASE / "extensions" / "openup" / "scripts" / "python"
AUDIT = SCRIPTS / "audit.py"
LIST = ".github/known-audit-failures.txt"
KNOWN = BASE / LIST
# The list is a few lines. A larger one is not a list, and is not read.
LIMIT = 1 << 20
REGULAR = {"100644", "100755"}

# The engine's git call, from the base branch: no user or system settings, no GIT_* variable and
# no replacement refs (NON-FR-CORE-0014).
sys.path.insert(0, str(SCRIPTS))
import audit  # noqa: E402
from openup_model import GitUnavailable, GraphError, git as engine_git, load_graph  # noqa: E402

NUMBERS = re.compile(r"(?<=exposure )\d+\.\d+|(?<= >= )\d+(?:\.\d+)?|(?<=current )\d+\.\d+"
                     r"|(?<=impact = )\d+\.\d+|(?<=computed )\d+\.\d+|\d+(?= violation\(s\))")


class Unreadable(Exception):
    """The evaluated list could not be read as a list."""


def parse(text: str) -> set[str]:
    """The lines of a list, as the log shows them, so a line copied from the log matches."""
    lines = (line.strip() for line in text.splitlines())
    return {compared(line) for line in lines if line and not line.startswith("#")}


def known_failures(path: pathlib.Path = KNOWN) -> set[str]:
    """The lines of the target's list. A file that does not exist lists nothing."""
    return parse(path.read_text()) if path.is_file() else set()


def evaluated_list(tree: str) -> set[str]:
    """The lines of the list in the commit the tree evaluates, read from git and not from disk.

    The file on disk is the target's, because the list is protected. A list that the commit does
    not hold lists nothing.
    """
    def git(*args: str) -> bytes:
        try:
            done = engine_git(tree, *args, needed_for="the evaluated list is read", text=False)
        except GitUnavailable as error:
            raise Unreadable(str(error)) from None
        if done.returncode != 0:
            raise Unreadable(f"git {args[0]} failed: {done.stderr.decode(errors='replace')}")
        return done.stdout

    entry = git("ls-tree", "-z", "--full-tree", "HEAD", "--", LIST).rstrip(b"\0")
    if not entry:
        return set()
    mode, _kind, oid = entry.split(b"\t", 1)[0].decode().split()
    if mode not in REGULAR:
        raise Unreadable(f"{LIST} in the evaluated commit is not a regular file (mode {mode})")
    if int(git("cat-file", "-s", oid)) > LIMIT:
        raise Unreadable(f"{LIST} in the evaluated commit is larger than {LIMIT} bytes")
    try:
        return parse(git("cat-file", "blob", oid).decode("utf-8"))
    except UnicodeDecodeError as error:
        raise Unreadable(f"{LIST} in the evaluated commit is not UTF-8: {error}") from None


def shown(text: str) -> str:
    """The text as the log can show it safely.

    The runner reads a line that starts with `::`, or that holds `##[`, as a command. A path can
    hold a line break, so a violation could start a line of its own. Each character that is not
    printable is escaped, and the marker is broken. Applying it twice changes nothing more, so
    the lists and the violations are compared in this form.
    """
    escaped = "".join(c if c.isprintable() else repr(c)[1:-1] for c in text)
    return escaped.replace("##[", "## [")


def compared(line: str) -> str:
    """The line as the log shows it, with `N` for a number that does not name a violation."""
    return NUMBERS.sub("N", shown(line))


def violations(sections: dict) -> set[str]:
    """Each violation as `<check id> <line of evidence>`, or the id alone when there is none."""
    found: set[str] = set()
    for section in sections.values():
        for check in section["checks"]:
            if check["status"] == "FAIL":
                lines = check.get("evidence") or [""]
                found |= {compared(f"{check['id']} {line}".strip()) for line in lines}
    return found


def newly_open(tree: str) -> set[str]:
    """The risks that the tree holds as `open` and the target does not hold, or holds accepted."""
    before, after = (load_graph(str(root))[0].risks for root in (BASE, tree))
    return {identifier for identifier, risk in after.items() if risk.get("status") == "open"
            and before.get(identifier, {"status": "accepted"}).get("status") == "accepted"}


def when_accepted(tree: str, risks: set[str]) -> set[str]:
    """The violations that the tree would still have if somebody accepted `risks`."""
    graph, config = load_graph(tree)
    for identifier in risks:
        graph.risks[identifier]["status"] = "accepted"
    report, _code = audit.audit(argparse.Namespace(root=tree, loaded=(graph, config)))
    return violations(report["sections"])


def summarize(title: str, advice: str, lines: list[str]) -> None:
    """Name the edited lines on the run's summary page, where a person sees them."""
    page = os.environ.get("GITHUB_STEP_SUMMARY")
    if not (page and lines):
        return
    with open(page, "a", encoding="utf-8") as out:
        out.write(f"### {title}\n\n{advice}\n\n")
        out.writelines(f"    {line}\n" for line in lines)
        out.write("\n")


def main() -> int:
    # A path that is not UTF-8 reaches the report as an escaped character, and not as a crash.
    sys.stdout.reconfigure(errors="backslashreplace")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", required=True, help="the evaluation tree")
    parser.add_argument("--with-change-list", action="store_true",
                        help="read the list of the evaluated commit as data")
    args = parser.parse_args()

    done = subprocess.run([sys.executable, "-E", "-s", "-B", str(AUDIT), "--root", args.root,
                           "--json"], capture_output=True, text=True)
    try:
        sections = json.loads(done.stdout)["sections"]
    except (ValueError, KeyError):
        said = "\n".join(f"  | {shown(line)}" for line in (done.stdout + done.stderr).splitlines())
        print(f"the audit could not be evaluated (exit {done.returncode}):\n{said}",
              file=sys.stderr)
        return 2
    failed, known = violations(sections), known_failures()
    try:
        proposed = evaluated_list(args.root) if args.with_change_list else known
    except Unreadable as error:
        print(shown(str(error)), file=sys.stderr)
        return 2
    added, expected = proposed - known, proposed & known
    remains = failed
    if added:
        # The second audit is slow, so it waits for a line that asks for it.
        try:
            if risks := newly_open(args.root):
                remains = when_accepted(args.root, risks)
        except GraphError as error:
            print(shown(str(error)), file=sys.stderr)
            return 2
    declared = added & (failed - remains)
    added, expected = added - declared, expected | declared
    repaired = sorted(known - proposed - failed)
    for line in sorted(failed):
        label = ("DECLARED" if line in declared else "known" if line in expected
                 else "STILL FAILS" if line in known else "NEW")
        print(f"{label}: {line}")
    for line in sorted(expected - failed):
        print(f"GONE: {line}")
    for line in repaired:
        print(f"repaired: {line}")
    for line in sorted(added):
        print(f"ADDED: {line}")
    summarize("Known audit failures that this change removes", "No check confirms that each one is "
              "repaired. Read the change for each line.", repaired)
    summarize("Known audit failures that this change adds", "A risk that this change opens causes "
              "each one. Read the risk. Nobody has accepted it yet.", sorted(declared))
    return 0 if failed == expected and not added else 1


if __name__ == "__main__":
    sys.exit(main())
