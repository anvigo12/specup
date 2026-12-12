#!/usr/bin/env python3
"""Evaluate an OpenUP lifecycle gate.

specup.md s30 names gate conditions but never implements them; s55 insists a gate must be
machine-checkable and evidence-producing rather than an assertion that "architecture looks
good". This module is where a condition name in openup-config.yml becomes a real check.

One rule governs every condition here: **absence of evidence is not evidence**. A missing
test report, review record, or architecture baseline FAILS the condition. A gate that passes
because a file was never written would be worse than no gate at all.

Usage (the form a workflow shell step uses):

    evaluate_gate.py --gate GATE-LIFECYCLE_ARCHITECTURE --json
"""

from __future__ import annotations

import json
import pathlib
import sys
from dataclasses import dataclass
from typing import Any, Callable

import validate_approvals
import validate_done
import validate_evidence
import validate_risk
import validate_trace
import validate_wbs
import validate_workflows
from openup_model import GitUnavailable, Verdict, base_parser, emit, guarded, load_graph

CONDITIONS: dict[str, Callable[["GateContext"], tuple[bool, str, list[str]]]] = {}

# What each condition actually checks, in one line. render_views.py renders
# .specify/governance/quality-gates.md from this, so the document describing a gate and the
# code deciding it are the same statement — a hand-written gate description that overstates
# what a check does is how a gate stops meaning what people think it means.
DESCRIPTIONS: dict[str, str] = {}


def condition(name: str, description: str):
    def register(fn):
        CONDITIONS[name] = fn
        DESCRIPTIONS[name] = description
        return fn
    return register


@dataclass
class _Args:
    root: str
    json: bool = False
    loaded: Any = None


@dataclass
class GateContext:
    root: pathlib.Path
    graph: Any
    config: dict[str, Any]
    wbs: Verdict
    risk: Verdict
    trace: Verdict
    done: Verdict
    # Optional so the two other construction sites (audit.py, the test fixture) keep working
    # unchanged. A condition reading it gets the fail-closed answer from ctx.check() when it
    # was not supplied, which is the right default: an unevaluated check is not a pass.
    approvals: Verdict | None = None
    _depth: int = 0

    def check(self, verdict: Verdict, check_id: str) -> tuple[bool, list[str]]:
        for item in verdict.checks:
            if item.id == check_id:
                return item.status != "FAIL", item.evidence
        return False, [f"{check_id} was not evaluated"]

    def doc(self, *candidates: str) -> pathlib.Path | None:
        for candidate in candidates:
            for match in sorted(self.root.glob(candidate)):
                if match.is_file():
                    return match
        return None

    def evidence(self, name: str) -> validate_evidence.Record:
        """One evidence record, read and judged. Raises GitUnavailable when git must answer."""
        return validate_evidence.read_record(self.graph, name)


# -- document presence -----------------------------------------------------


@condition("vision_present",
           'A vision document exists (.specify/lifecycle/vision.md).')
def _vision(ctx: GateContext):
    found = ctx.doc(".specify/lifecycle/vision.md", "docs/vision.md", "specs/*/vision.md")
    return bool(found), f"vision document {'found at ' + str(found.name) if found else 'not found'}", \
        [] if found else ["expected .specify/lifecycle/vision.md"]


@condition("stakeholders_identified",
           'A stakeholder document exists, naming who approves what.')
def _stakeholders(ctx: GateContext):
    found = ctx.doc(".specify/lifecycle/stakeholders.md", "docs/stakeholders.md")
    return bool(found), "stakeholders documented" if found else "no stakeholder document", \
        [] if found else ["expected .specify/lifecycle/stakeholders.md"]


@condition("architecture_baselined",
           'An architecture document exists and every registered ADR is APPROVED or beyond.')
def _architecture(ctx: GateContext):
    doc = ctx.doc(".specify/architecture/architecture.md", "docs/architecture.md", "specs/*/architecture.md")
    adrs = {aid: a for aid, a in ctx.graph.artifacts.items()
            if ctx.graph.grammar.type_of(aid) == "architecture-decision"}
    unapproved = [aid for aid, a in adrs.items()
                  if a.get("status") not in {"APPROVED", "BASELINED", "IMPLEMENTED", "VERIFIED", "ACCEPTED"}]
    problems = []
    if not doc:
        problems.append("no architecture document found")
    if not adrs:
        problems.append("no architecture decisions (ADR-nnnn) registered")
    problems += [f"{aid} is still {adrs[aid].get('status', 'DRAFT')}" for aid in unapproved]
    return not problems, f"{len(adrs)} ADR(s), {len(unapproved)} not yet approved", problems


@condition("human_approvals_witnessed",
           'Every approval names someone the approval matrix records, and the matrix names '
           'somebody. Signature verification of a declared commit is APV-002.')
def _human_approvals(ctx: GateContext):
    """s59 reserves this class of decision for a named human. This is where that binds.

    Reads APV-000 and APV-003 only, deliberately. APV-002 (does the signature verify) and
    APV-005 (is a witness required at this state) depend on a project having adopted signed
    approvals, which is a ratchet a project turns on rather than a bar every project must
    clear on upgrade. What every project must clear is weaker and still worth having: the
    matrix names somebody, and nobody approved under a name it does not record.
    """
    if ctx.approvals is None:
        return False, "approvals were not evaluated", [
            "the gate was evaluated without an approvals verdict — absence of evidence is "
            "not evidence"
        ]
    problems: list[str] = []
    for check_id in ("APV-000", "APV-003"):
        ok, evidence = ctx.check(ctx.approvals, check_id)
        if not ok:
            problems += evidence
    return not problems, \
        f"{ctx.approvals.metrics.get('approvals', 0)} approval(s), " \
        f"{len(ctx.approvals.metrics.get('named_approvers', []))} named approver(s)", \
        problems


@condition("enforcement_intact",
           'No installed OpenUP workflow has lost a step that stops a failed gate, and no overlay '
           'removes, replaces or reaches between those steps. A project with no installed OpenUP '
           'workflow passes. This does not make a workflow tamper-proof: it records the change.')
def _enforcement_intact(ctx: GateContext):
    """Fail when a workflow in this project would no longer stop on this gate (REQ-GATE-0005).

    Computed here and not carried in the context, because a problem with an overlay file must
    fail this one condition and leave the rest of the verdict readable. A condition that raises
    fails closed, which is the answer wanted when an overlay cannot be read at all.
    """
    verdict = validate_workflows.validate(_Args(root=str(ctx.root)))
    problems = [item for check in verdict.checks if check.status == "FAIL"
                for item in check.evidence]
    return (not problems,
            f"{len(verdict.metrics['workflows'])} installed OpenUP workflow(s) and "
            f"{verdict.metrics['overlays']} overlay(s) read",
            problems)


@condition("critical_contracts_defined",
           'At least one CONTRACT-* artifact is registered and its declared source file exists. NOTE: the OpenAPI/AsyncAPI document itself is never parsed.')
def _contracts(ctx: GateContext):
    contracts = {aid: a for aid, a in ctx.graph.artifacts.items()
                 if ctx.graph.grammar.type_of(aid) == "contract"}
    missing = [f"{aid}: declared source {a.get('source')} does not exist"
               for aid, a in contracts.items()
               if not a.get("source") or not (ctx.root / a["source"]).is_file()]
    if not contracts:
        return False, "no API contracts registered", ["expected at least one CONTRACT-<DOMAIN>-nnnn artifact"]
    return not missing, f"{len(contracts)} contract(s) registered", missing


@condition("release_evidence_complete",
           'All four release documents are present: release-readiness, deployment-plan, operations, acceptance-report.')
def _release_evidence(ctx: GateContext):
    required = ["release-readiness.md", "deployment-plan.md", "operations.md", "acceptance-report.md"]
    missing = [name for name in required
               if not ctx.doc(f".specify/lifecycle/{name}", f"docs/{name}")]
    return not missing, f"{len(required) - len(missing)}/{len(required)} release documents present", \
        [f"missing {name}" for name in missing]


# -- evidence-backed -------------------------------------------------------


def _rejected(record: validate_evidence.Record, subject: str) -> tuple[bool, str, list[str]] | None:
    """The condition's answer when its record cannot be scored, or None when it can be.

    A record that does not conform, or that is not current, FAILS the condition at once
    (REQ-GATE-0007, REQ-GATE-0008). Its own fields are not read. Does NOT cover a missing
    record, which each condition words for itself.
    """
    if record.conformity:
        return False, f"{subject} does not conform to evidence.schema.json", record.conformity
    if record.freshness:
        return False, f"{subject} is not current for the perimeter", record.freshness
    return None


@condition("security_review_complete",
           "A security review record exists, conforms to the evidence schema, is current for the "
           "perimeter, and its status is 'passed'. A missing record FAILS.")
def _security_review(ctx: GateContext):
    record = ctx.evidence("security-review.json")
    if not record.present:
        return False, "no security review evidence", [
            "expected .specify/evidence/security-review.json — absence of evidence is not evidence"
        ]
    rejected = _rejected(record, "security review evidence")
    if rejected:
        return rejected
    report = record.document
    ok = report.get("status") == "passed"
    return ok, f"security review status: {report.get('status', 'unknown')}", \
        [] if ok else [json.dumps(report)[:200]]


@condition("security_validation_passed",
           "A security validation record exists, conforms to the evidence schema, is current for "
           "the perimeter, passed, with zero critical findings.")
def _security_validation(ctx: GateContext):
    record = ctx.evidence("security-validation.json")
    if not record.present:
        return False, "no security validation evidence", [
            "expected .specify/evidence/security-validation.json"
        ]
    rejected = _rejected(record, "security validation evidence")
    if rejected:
        return rejected
    report = record.document
    findings = report["critical_findings"]
    ok = report.get("status") == "passed" and not findings
    return ok, f"security validation: {report.get('status')}, {findings} critical finding(s)", \
        [] if ok else [json.dumps(report)[:200]]


@condition("acceptance_scenarios_passing",
           "An acceptance test record exists, conforms to the evidence schema, is current for the "
           "perimeter, and has at least one scenario and zero failures.")
def _acceptance(ctx: GateContext):
    record = ctx.evidence("acceptance-results.json")
    if not record.present:
        return False, "no acceptance test evidence", [
            "expected .specify/evidence/acceptance-results.json"
        ]
    rejected = _rejected(record, "acceptance test evidence")
    if rejected:
        return rejected
    report = record.document
    failed, total = report["failed"], report["total"]
    return failed == 0 and total > 0, \
        f"{report['passed']}/{total} acceptance scenarios passing", \
        [] if failed == 0 else [f"{failed} failing scenario(s)"] + list(report.get("failures", []))[:10]


# -- graph-derived ---------------------------------------------------------


@condition("initial_risks_registered",
           'The risk register is not empty.')
def _initial_risks(ctx: GateContext):
    count = len(ctx.graph.risks)
    return count > 0, f"{count} risk(s) registered", [] if count else ["the risk register is empty"]


@condition("requirements_have_owners",
           'Every registered requirement names an owner.')
def _requirement_owners(ctx: GateContext):
    requirements = ctx.graph.requirements()
    missing = [f"{rid}: no owner" for rid, art in requirements.items() if not art.get("owner")]
    if not requirements:
        return False, "no requirements registered", ["expected at least one REQ-<DOMAIN>-nnnn"]
    return not missing, f"{len(requirements) - len(missing)}/{len(requirements)} requirements have owners", missing


@condition("wbs_levels_1_to_3_valid",
           'The WBS skeleton exists (Program, Phase, Iteration) and passes WBS-001..003.')
def _wbs_skeleton(ctx: GateContext):
    from openup_model import wbs_level
    levels = {level: sum(1 for nid in ctx.graph.wbs if wbs_level(nid) == level) for level in (1, 2, 3)}
    problems = [f"no L{level} ({name}) node" for level, name in
                ((1, "Program"), (2, "Phase"), (3, "Iteration")) if not levels[level]]
    for check_id in ("WBS-001", "WBS-002", "WBS-003"):
        ok, evidence = ctx.check(ctx.wbs, check_id)
        if not ok:
            problems += [f"{check_id}: {item}" for item in evidence[:5]]
    return not problems, f"WBS skeleton L1={levels[1]} L2={levels[2]} L3={levels[3]}", problems


@condition("wbs_valid",
           'validate_wbs.py reports no FAIL.')
def _wbs_valid(ctx: GateContext):
    ok = ctx.wbs.status != "FAIL"
    failures = [f"{c.id}: {c.message}" for c in ctx.wbs.checks if c.status == "FAIL"]
    return ok, f"WBS validation {ctx.wbs.status}", failures


@condition("all_high_risks_have_mitigation",
           'Every high-exposure risk has mitigation work and a verification reference (RISK-004, RISK-005).')
def _high_risks(ctx: GateContext):
    ok, evidence = ctx.check(ctx.risk, "RISK-004")
    ok2, evidence2 = ctx.check(ctx.risk, "RISK-005")
    return ok and ok2, "high-exposure risks are mitigated and verifiable", evidence + evidence2


def _still_open(ctx: GateContext, *bands: str) -> list[str]:
    """One line for each open risk of the bands. A count would hide which risks they are."""
    names = [f"{band}_exposure_threshold" for band in bands]
    # An empty register has no thresholds, and no risk to compare with one.
    threshold = min((ctx.risk.metrics[name] for name in names if name in ctx.risk.metrics), default=0)
    return [f"{identifier}: exposure {exposure:.2f} >= {threshold} and still open"
            for identifier, exposure in validate_risk.open_exposures(ctx.graph).items()
            if exposure >= threshold]


@condition("no_open_critical_risks",
           'No risk at or above the critical exposure threshold is still open.')
def _no_critical(ctx: GateContext):
    found = _still_open(ctx, "critical")
    return not found, f"{len(found)} open critical risk(s)", found


@condition("no_open_high_risks",
           'No risk at or above the high exposure threshold is still open.')
def _no_high(ctx: GateContext):
    high = ctx.risk.metrics.get("open_high", 0)
    critical = ctx.risk.metrics.get("open_critical", 0)
    return high + critical == 0, f"{high} open high, {critical} open critical", \
        _still_open(ctx, "high", "critical")


@condition("requirements_traceable",
           'Every requirement is both implemented and verified (TRC-005, TRC-006).')
def _traceable(ctx: GateContext):
    ok1, ev1 = ctx.check(ctx.trace, "TRC-005")
    ok2, ev2 = ctx.check(ctx.trace, "TRC-006")
    return ok1 and ok2, "every requirement is implemented and verified", ev1 + ev2


@condition("forward_coverage_met",
           'Requirement-to-implementation coverage meets its configured threshold.')
def _forward(ctx: GateContext):
    ok, evidence = ctx.check(ctx.trace, "TRC-005")
    return ok, f"forward coverage {ctx.trace.metrics.get('forward_coverage', 0):.0%}", evidence


@condition("backward_coverage_met",
           'Every in-perimeter source file is reachable from a requirement.')
def _backward(ctx: GateContext):
    ok, evidence = ctx.check(ctx.trace, "TRC-007")
    return ok, f"backward coverage {ctx.trace.metrics.get('backward_coverage', 0):.0%}", evidence


@condition("no_orphans",
           'No orphan artifacts (s54).')
def _no_orphans(ctx: GateContext):
    ok, evidence = ctx.check(ctx.trace, "TRC-008")
    return ok, f"{ctx.trace.metrics.get('orphans', 0)} orphan artifact(s)", evidence


@condition("traceability_final",
           'validate_trace.py reports no FAIL, AND at least half of all edges are independently verifiable — reproduced by a derivation rule, or approved with a signature that still matches its endpoints.')
def _trace_final(ctx: GateContext):
    ok = ctx.trace.status != "FAIL"
    failures = [f"{c.id}: {c.message}" for c in ctx.trace.checks if c.status == "FAIL"]
    metrics = ctx.trace.metrics
    edges = metrics.get("edges", 0)
    mix = metrics.get("provenance_mix", {})
    reproduced = metrics.get("derived_verified", 0)
    approved = metrics.get("approved_verified", 0)
    stale = metrics.get("approved_stale", 0)

    # What a third party could check without taking anyone's word for it: an edge a derivation
    # rule actually reproduces from the filesystem, or one a human signed off on whose signature
    # still matches the content it was given for. This used to measure the 'asserted' share
    # instead, which an agent could improve by relabelling its own claims 'derived' — the label
    # was free, and the metric moved. Counting only reproduced derivations closed that; counting
    # approved_verified rather than provenance_mix['approved'] closes the same hole one level up,
    # where 'approved' was a string anyone could type (TRC-013 owns the binding).
    verifiable = (reproduced + approved) / edges if edges else 0.0
    # Also when a check fails, or the first repair would bring up a failure that nobody saw.
    if verifiable < 0.5:
        # One fixed line, because a violation is compared by its text and each edge moves a count.
        failures.append("fewer than half of the edges are independently verifiable")
        ok = False
    return ok, (
        f"traceability {ctx.trace.status}, {verifiable:.0%} of edges independently verifiable: "
        f"{reproduced} reproduced by a derivation rule and {approved} human-approved, against "
        f"{mix.get('asserted', 0)} asserted, {metrics.get('derived_unverified', 0)} claiming a rule "
        f"that is not implemented, and {stale} approved for content that has since changed"
    ), failures


@condition("definition_of_done_met",
           'Every WBS node marked done survives the Definition of Done: evidence resolves, '
           'linked requirements are implemented and verified, acceptance criteria have '
           'scenarios, mitigated risks were reassessed with evidence.')
def _definition_of_done(ctx: GateContext):
    failures = [f"{c.id}: {c.message}" for c in ctx.done.checks if c.status == "FAIL"]
    evidence = [item for c in ctx.done.checks if c.status == "FAIL" for item in c.evidence]
    claimed = ctx.done.metrics.get("done_claimed", 0)
    verified = ctx.done.metrics.get("done_verified", 0)
    return not failures, f"{verified}/{claimed} node(s) marked done are actually done", \
        failures + evidence[:10]


@condition("all_gates_passed",
           'Every prior (non-TRANSITION) gate in openup-config.yml passes.')
def _all_gates(ctx: GateContext):
    if ctx._depth > 0:
        return True, "nested gate evaluation skipped", []
    # One line for each violation of the other gate. A line that said only that the gate fails would
    # hide the next violation behind the first one.
    failures: list[str] = []
    failed = 0
    for name, spec in ctx.config.get("gates", {}).items():
        if spec.get("phase") == "TRANSITION":
            continue
        nested = evaluate(name, ctx, depth=ctx._depth + 1)
        if nested.status == "FAIL":
            failed += 1
            failures += [f"{name}: {check.id}: {line}" for check in nested.checks
                         if check.status == "FAIL" for line in check.evidence or [check.message]]
    return not failed, f"{len(ctx.config.get('gates', {})) - 1 - failed} prior gate(s) passing", failures


# --------------------------------------------------------------------------


def evaluate(gate_name: str, ctx: GateContext, depth: int = 0) -> Verdict:
    spec = ctx.config.get("gates", {}).get(gate_name)
    verdict = Verdict(f"gate:{gate_name}")
    if spec is None:
        known = ", ".join(sorted(ctx.config.get("gates", {}))) or "none"
        verdict.fail("GATE-000", f"unknown gate '{gate_name}'", [f"configured gates: {known}"])
        return verdict
    # REQ-GATE-0006. A verdict is FAIL only when a check fails, so a gate with no checks would
    # pass. The conditions of a gate can be removed by one edit, and nothing else would notice.
    if not spec.get("conditions"):
        verdict.fail("GATE-000", f"gate '{gate_name}' has no conditions",
                     [f"list at least one condition under gates.{gate_name}.conditions"])
        return verdict

    ctx._depth = depth
    for name in spec.get("conditions", []):
        implementation = CONDITIONS.get(name)
        if implementation is None:
            verdict.fail(name, "condition is declared in openup-config.yml but not implemented",
                         [f"implement it in evaluate_gate.py, or remove it from {gate_name}"])
            continue
        try:
            ok, message, evidence = implementation(ctx)
        except GitUnavailable:
            # A condition that needs git and cannot have it has not evaluated, which is exit 2
            # (NON-FR-CORE-0002). Failing it instead would call a missing binary a failed gate.
            raise
        except Exception as exc:  # noqa: BLE001 — a broken check must fail closed, never pass
            verdict.fail(name, f"condition raised {type(exc).__name__}: {exc}")
            continue
        verdict.add(name, "PASS" if ok else "FAIL", message, evidence)

    verdict.metrics = {
        "gate": gate_name,
        "phase": spec.get("phase"),
        "conditions": len(spec.get("conditions", [])),
        "failed": sum(1 for c in verdict.checks if c.status == "FAIL"),
    }
    return verdict


def main() -> int:
    parser = base_parser("Evaluate an OpenUP lifecycle gate")
    parser.add_argument("--gate", required=True, help="gate id, e.g. GATE-LIFECYCLE_ARCHITECTURE")
    args = parser.parse_args()

    def evaluate_and_report() -> int:
        graph, config = load_graph(args.root)
        sub = _Args(root=args.root, loaded=(graph, config))
        ctx = GateContext(
            root=graph.root,
            graph=graph,
            config=config,
            wbs=validate_wbs.validate(sub),
            risk=validate_risk.validate(sub),
            trace=validate_trace.validate(sub),
            done=validate_done.validate(sub),
            approvals=validate_approvals.validate(sub),
        )
        return emit(evaluate(args.gate, ctx), args.json, args.out, args.root)

    return guarded(evaluate_and_report, args, f"gate:{args.gate}")


if __name__ == "__main__":
    sys.exit(main())
