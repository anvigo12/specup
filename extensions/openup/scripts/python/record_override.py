#!/usr/bin/env python3
"""Record a human override of a failed gate, copied out of the verdict the human was shown.

A phase workflow offers `override` when a gate exits 1. Choosing it lets the run go on past a
failed milestone, and that is a person's authority and not an agent's. What makes it
acceptable is the record: an undocumented override is indistinguishable from a gate that never
ran. This command writes that record.

    record_override.py --gate GATE-X --verdict .specify/evidence/gates/x.json \\
                       --run-id <run> --out .specify/evidence/overrides/<run>.json

The record contains the verdict that the gate step wrote (REQ-GATE-0002), and names the run
and the time of the override (REQ-GATE-0003). It does NOT evaluate the gate again. An earlier
design re-ran the gate, so the record described the moment of the override and not the verdict
the person had seen. It also ran under `continue_on_error`, so an override that could not be
recorded went on to complete. The workflow step that calls this command has no
`continue_on_error`, so a failure to record stops the run (REQ-GATE-0004).

The command refuses, with exit 2, when it cannot honestly record: the verdict is missing or is
not JSON, it belongs to a different gate, or its status is not FAIL. An override of a gate that
did not fail is not an override. It never exits 1, because nothing here is a governance finding.
The record has no top-level `status`, so a reader cannot mistake it for a verdict that passed.
"""

from __future__ import annotations

import datetime
import hashlib
import json
import pathlib
import sys
from typing import Any

from openup_model import GraphError, base_parser, guarded, write_out


def _now() -> str:
    return f"{datetime.datetime.now(datetime.timezone.utc):%Y-%m-%dT%H:%M:%SZ}"


def _read_verdict(path: pathlib.Path, gate: str) -> tuple[dict[str, Any], str]:
    """Return the verdict and the SHA-256 of its bytes, or refuse with a GraphError.

    Does NOT repair a verdict. A file that is not a failed verdict for this gate is a reason to
    stop, never a reason to guess what the person was shown.
    """
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise GraphError(
            f"cannot record an override: the verdict {path} cannot be read ({exc}). "
            f"The gate step writes it with --out, so it is missing when that step did not run"
        ) from exc
    try:
        verdict = json.loads(raw)
    except ValueError as exc:
        raise GraphError(f"cannot record an override: {path} is not JSON ({exc})") from exc
    if not isinstance(verdict, dict):
        raise GraphError(f"cannot record an override: {path} is not a verdict object")
    if verdict.get("validator") != f"gate:{gate}":
        raise GraphError(
            f"cannot record an override: {path} is a verdict from "
            f"{verdict.get('validator')!r}, not from gate:{gate}"
        )
    if verdict.get("status") != "FAIL":
        raise GraphError(
            f"cannot record an override: the verdict in {path} has status "
            f"{verdict.get('status')!r}, and an override records a gate that failed"
        )
    return verdict, hashlib.sha256(raw).hexdigest()


def record_override(args: Any) -> int:
    """Write the override record to `args.out`. Return 0, or raise a GraphError.

    Does NOT write the record unless every check on the verdict has held, so a record on disk
    always describes an override that was made.
    """
    if not args.run_id.strip():
        raise GraphError("cannot record an override: --run-id is empty")
    verdict_path = pathlib.Path(args.root) / args.verdict
    verdict, digest = _read_verdict(verdict_path, args.gate)

    record = {
        "validator": "record-override",
        "kind": "override",
        "run_id": args.run_id,
        "overridden_at": _now(),
        "gate": args.gate,
        "verdict_file": args.verdict,
        "verdict_sha256": digest,
        "verdict": verdict,
    }
    try:
        write_out(args.out, record)
    except OSError as exc:
        raise GraphError(
            f"cannot record an override: {args.out} cannot be written ({exc})"
        ) from exc

    if args.json:
        print(json.dumps(record, indent=2))
    else:
        print(f"recorded the override of {args.gate} for run {args.run_id} at "
              f"{record['overridden_at']}\n  in {args.out}")
    return 0


def main() -> int:
    """Read the command line and record the override. Return 0, or 2 when it cannot be recorded.

    Does NOT run without `--out`, because a record with nowhere to go is not a record.
    """
    parser = base_parser(__doc__.splitlines()[0])
    parser.add_argument("--gate", required=True, metavar="GATE-ID",
                        help="the gate that failed and was overridden")
    parser.add_argument("--verdict", required=True, metavar="PATH",
                        help="the verdict the gate step wrote, relative to --root")
    parser.add_argument("--run-id", required=True, dest="run_id", metavar="ID",
                        help="the workflow run that is being overridden")
    args = parser.parse_args()
    if not args.out:
        parser.error("--out is required: it is the file the record is written to")
    return guarded(lambda: record_override(args), args, parser.prog)


if __name__ == "__main__":
    sys.exit(main())
