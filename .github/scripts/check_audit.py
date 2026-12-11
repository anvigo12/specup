#!/usr/bin/env python3
"""Compare the violations the audit reports with the ones this repository is known to have.

The self-audit fails today for documented reasons, so "the audit must pass" cannot be the gate, and
a threshold must not move to make it pass. The two sets must be equal, line by line: a check id
and the violation. A new violation is red, also under a check that already fails. A known one that
no longer happens is red too, until a person removes it from the file, so a number cannot be
repaired in silence.

Run the copy that belongs to the base branch. Exit 0 when the sets are equal, 1 when they differ,
and 2 when the audit could not be evaluated.
"""

from __future__ import annotations

import argparse
import json
import pathlib
import subprocess
import sys

BASE = pathlib.Path(__file__).resolve().parent.parent.parent
AUDIT = BASE / "extensions" / "openup" / "scripts" / "python" / "audit.py"
KNOWN = BASE / ".github" / "known-audit-failures.txt"


def known_failures() -> set[str]:
    lines = (line.strip() for line in KNOWN.read_text().splitlines())
    return {line for line in lines if line and not line.startswith("#")}


def violations(sections: dict) -> set[str]:
    """Each violation as `<check id> <line of evidence>`, or the id alone when there is none."""
    found: set[str] = set()
    for section in sections.values():
        for check in section["checks"]:
            if check["status"] == "FAIL":
                lines = check.get("evidence") or [""]
                found |= {f"{check['id']} {line}".strip() for line in lines}
    return found


def main() -> int:
    # A path that is not UTF-8 reaches the report as an escaped character, and not as a crash.
    sys.stdout.reconfigure(errors="backslashreplace")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", required=True, help="the evaluation tree")
    args = parser.parse_args()

    done = subprocess.run([sys.executable, "-E", "-s", "-B", str(AUDIT), "--root", args.root,
                           "--json"], capture_output=True, text=True)
    try:
        sections = json.loads(done.stdout)["sections"]
    except (ValueError, KeyError):
        print(f"the audit could not be evaluated (exit {done.returncode}):\n"
              f"{done.stdout}{done.stderr}", file=sys.stderr)
        return 2
    failed, expected = violations(sections), known_failures()
    for line in sorted(failed):
        print(f"{'known' if line in expected else 'NEW'}: {line}")
    for line in sorted(expected - failed):
        print(f"GONE: {line}")
    return 0 if failed == expected else 1


if __name__ == "__main__":
    sys.exit(main())
