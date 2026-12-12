# Traceability — SpecUP's own graph

> **Answers** — what is in this directory, what the graph currently reports, and which of
> those numbers can be trusted without taking anyone's word for it.
>
> **Does not answer** — what the rules are. That is `.specify/AGENTS.md`.
>
> **Filled in badly when** — the figures below are updated without re-running the commands
> that produce them. Every number here came from a run on 2026-09-16 and is reproducible in
> one command; a hand-edited figure in a document about honesty would be the whole problem in
> one line. Re-run on 2026-09-17 after the BUSL-1.1 relicence, which added a requirement, a
> node, two risks and four edges. Re-run on 2026-12-08 after ITER-C-04 began, which added an
> iteration, two nodes, four requirements, four test artifacts, one module and 23 edges.
> Re-run on 2026-12-09 after PR-02, which added one requirement, one node, one test artifact,
> one module and seven edges. Re-run on 2026-12-09 after PR-17, which added two requirements,
> one node, two test artifacts and nine edges. Re-run on 2026-12-09 after PR-03, which added
> seven requirements, one node, one module, two test artifacts and 25 edges. Re-run on
> 2026-12-09 after PR-08, which added two requirements, one node, two test artifacts and
> eight edges. Re-run on 2026-12-09 after PR-13, which added two requirements, one node, three
> test artifacts, one module and 17 edges. Re-run on 2026-12-10 after PR-06, which added one
> requirement, two nodes, two test artifacts and seven edges. Re-run on 2026-12-10 after PR-19,
> which added one requirement, one node, one test artifact and four edges. Re-run on 2026-12-10
> after PR-05, which added five requirements, one node, two modules, three test artifacts and 19
> edges. Re-run on 2026-12-11 after three nodes moved to ITER-C-05, which added an iteration, one
> node and one edge. Re-run on 2026-12-11 after WBS-1.1.5.4, which added one node and two edges.
> Re-run on 2026-12-12 after PR-18, which added two requirements, one node, one module, one test
> artifact and eight edges. Re-run on 2026-12-12 after PR-16, which added one node, one test
> artifact and three edges, and gave `NON-FR-DOCS-0001` a verifier. Re-run on 2026-12-12 after PR-04
> and PR-07, which added two requirements, two nodes, one test artifact and nine edges.
>
> **Checked by** — `CTX-002` fails an id here that resolves to nothing. **Nothing checks what
> this map leaves out**, and nothing checks that the commentary matches the run.
>
> **Authority** — the maintainer.

## Purpose

SpecUP governs itself with SpecUP. This directory holds the graph that does it, and this file
records what governing itself actually produced — including the parts that do not flatter it.

## What the graph reports

Reproduce with:

```bash
python3 extensions/openup/scripts/python/validate_trace.py --json
python3 extensions/openup/scripts/python/audit.py
```

| Metric | Value | What it means here |
|---|---|---|
| `edges` | 222 | 45 `refines`, 66 `implements`, 61 `verifies`, 1 `mitigates`, 9 `evidences`, 11 `tests`, 29 `belongs-to` |
| `perimeter_files` | 24 | the Python modules under `extensions/openup/scripts/python/` |
| `forward_coverage` | 100% | every requirement reaches an implementer |
| `backward_coverage` | 100% | every in-perimeter file reaches a requirement |
| `verification_coverage` | 100% | 48 of 48 requirements have a verifier, and each `verifies` edge is `asserted` |
| `orphans` | 0 | |
| `derived_verified` | 40 | reproduced from the filesystem this run |
| `asserted_share` | **82%** | one person's judgement, unchecked |
| `approved_verified` | 0 | nothing is signed; see `RISK-0001` |

## The number that matters, and it is not the coverage

**82% of this graph is `asserted`, and 18% is machine-reproducible.** Backward coverage of
100% over 24 files is a true statement about a perimeter chosen by the same person who wrote
the edges. `existing-project.md` says an existing project reporting 100% on day one "has not
been governed; it has been decorated" — the defence against that reading is not a lower
number, it is this one printed beside it.

Forty derived edges come from two rules:

- `wbs-iteration-field` — 29 `belongs-to` edges, one per WBS node carrying an `iteration:`.
  A restatement of a field, which is exactly why it is derivable.
- `test-file-naming-convention` — **11** edges. `UNIT-DRV-0001 --tests--> derivers.py` exists
  by coincidence: `tests/test_derivers.py` was named after its module. `UNIT-GATE-0001
  --tests--> record_override.py`, `UNIT-GATE-0002 --tests--> validate_workflows.py`,
  `UNIT-GATE-0003 --tests--> evaluate_gate.py`, `UNIT-GATE-0004 --tests--> validate_evidence.py`,
  `UNIT-CORE-0004 --tests--> openup_model.py`, `UNIT-TRACE-0001 --tests--> validate_trace.py`
  `UNIT-CORE-0007 --tests--> bootstrap.py`, `UNIT-GATE-0005 --tests--> evaluator_surface.py`,
  `UNIT-GATE-0006 --tests--> evaluation_tree.py` and `UNIT-GATE-0007 --tests--> validate_change.py`
  exist because their test files were named after
  the module on purpose. Those are the only eleven test files here whose names match the module
  they exercise. The rule reports the other eighteen by name:

  ```
  INTG-CORE-0001: no in-perimeter file named 'engine_scenarios.py'            for tests/test_engine_scenarios.py
  UNIT-CI-0001:   no in-perimeter file named 'ci_workflows.py'                for tests/test_ci_workflows.py
  UNIT-APV-0001:  no in-perimeter file named 'approvals.py'                   for tests/test_approvals.py
  UNIT-CORE-0001: no in-perimeter file named 'validators.py'                  for tests/test_validators.py
  UNIT-CORE-0002: no in-perimeter file named 'exit_contract.py'               for tests/test_exit_contract.py
  UNIT-CORE-0003: no in-perimeter file named 'exit_contract_properties.py'    for tests/test_exit_contract_properties.py
  UNIT-CORE-0005: no in-perimeter file named 'verdict_envelope.py'             for tests/test_verdict_envelope.py
  UNIT-CORE-0006: no in-perimeter file named 'config_schema.py'                for tests/test_config_schema.py
  UNIT-CORE-0008: no in-perimeter file named 'atomic_commands.py'              for tests/test_atomic_commands.py
  UNIT-CORE-0009: no in-perimeter file named 'version_flag.py'                 for tests/test_version_flag.py
  UNIT-CORE-0010: no in-perimeter file named 'single_graph_load.py'           for tests/test_single_graph_load.py
  UNIT-CORE-0011: no in-perimeter file named 'perimeter_listing.py'           for tests/test_perimeter_listing.py
  UNIT-CORE-0012: no in-perimeter file named 'git_settings.py'                for tests/test_git_settings.py
  UNIT-DIST-0001: no in-perimeter file named 'launcher.py'                    for tests/test_launcher.py
  UNIT-DOC-0001:  no in-perimeter file named 'docs.py'                        for tests/test_docs.py
  UNIT-DOC-0002:  no in-perimeter file named 'manual.py'                      for tests/test_manual.py
  UNIT-INIT-0001: no in-perimeter file named 'init.py'                        for tests/test_init.py
  UNIT-LIC-0001:  no in-perimeter file named 'license.py'                     for tests/test_license.py
  ```

  `UNIT-LIC-0001` arrived with the relicence. `tests/test_license.py` checks manifests and licence
  files, none of which is a module, so no naming convention could have earned that edge — a
  reminder that the rule's reach is bounded by more than this repository's naming habit.

SpecUP names its test files after the behaviour under test rather than after the module. That
is a defensible naming choice and it costs the project its own machine-checkable provenance.
`RISK-0003` records it; `WBS-1.1.3.1` is the work; the ADR has not been written, and the two
candidate fixes are not equivalent.

## The requirement that nothing verified until 0.1.3

`NON-FR-DOCS-0001` — every check named in the manual exists in the code, and the reverse.
Until 0.1.3 a person read both sides at release time (`WBS-1.1.2.6`), and `TRC-006` failed on the
requirement. `UNIT-DOC-0002` now compares the two in both directions. On its first run it found
two gate tables that left out a condition, and two sections of the configuration reference that
did not exist.

It compares names, counts and defaults. It does not read a sentence, so a wrong description of the
right check still passes. `RISK-0002` stays open for that reason.

## What the Construction gate fails on

`GATE-INITIAL_OPERATIONAL_CAPABILITY`, evaluated because `lifecycle.phase` is `CONSTRUCTION`:

| Condition | Verdict | |
|---|---|---|
| `wbs_valid` | PASS | |
| `forward_coverage_met` | PASS | |
| `backward_coverage_met` | PASS | |
| `definition_of_done_met` | PASS | 6 of 6 nodes claiming `done` survive `DOD-001`..`006` |
| `no_open_critical_risks` | PASS | nothing at or above 0.65 |
| `no_orphans` | PASS | |
| `enforcement_intact` | PASS | no OpenUP workflow is installed in this repository, so there is nothing that could have lost a step |
| `acceptance_scenarios_passing` | **FAIL** | there is no `.specify/evidence/acceptance-results.json` |

The failure is correct and is not being repaired. That condition asks for executed Gherkin
scenarios; SpecUP has no `.feature` files, and its acceptance is a pytest suite that the model
expresses as `UNIT-*` artifacts verifying requirements. Writing an `acceptance-results.json`
by hand from a pytest run would satisfy the condition with a document nothing produced.

## What governing itself found

Eight things, none of which were visible before the tree existed. All are fixed or
registered. Seven came from the self-governance exercise; the eighth came from the relicence
that followed it, and is listed here because it is the same kind of hole.

| Finding | Where it landed |
|---|---|
| Three docstrings carried an example requirement id that resolves to nothing — `DOC-002` caught all three on the first run | fixed in `approve_edge.py`, `impact.py`, `validate_docs.py` |
| `approve_edge.py` still said the signed-commit binding "is not implemented" after 0.1.2 implemented it | fixed; the README bullet had been rewritten in the same release and the docstring had not |
| `CTX-002` globbed every `index.md` under the root, so `examples/` and `tests/fixtures/` reported 28 dangling ids from graphs this run never loads | `in_a_nested_project()` in `validate_context.py`, with a test |
| A risk accepted by a human is an approval under `acceptance_approval`, and no `APV-*` check collected it — the one approval in this repository was the one nothing verified | `approvals_in_scope()` now reads all three shapes, with a test |
| `perimeter_files()` walks the working tree, so every `.pyc` under `__pycache__/` was an in-perimeter source file | `**/__pycache__/**` added to the shipped default exclude list |
| Both YAML examples in `docs/guide/existing-project.md` were invalid — wrong top-level key, `state` for `status`, and an `acceptance_approval` shape the risk schema rejects outright | both corrected |
| `init_openup.py` seeds `src/AGENTS.md` into a repository whose code is not in `src/` | `RISK-0004`, deferred |
| Nothing read the `license:` field in any of the seven published manifests — `build_catalog.py` republishes it verbatim as display-only, so a stale one would have restated withdrawn terms in a public catalog with every test green | `NON-FR-DIST-0001` and `tests/test_license.py`, which reads `LICENSE` rather than hardcoding a licence name |

The first four were found by running the tool, not by reading the code. That is the argument
for doing this at all, and it is worth being precise about what it cost: **one sitting, and an
output of 74 edges, 18 requirements, 13 WBS nodes and 4 risks** over a 17-file perimeter.
`README.md` quotes those figures as the one measurement of governance overhead SpecUP has, and
says plainly that one project measured by its own author is not a measurement.

**The graph is larger than that now, and the difference is not part of the measurement.** The table
at the start of this file has its size. Six of the extra edges came from the relicence
(`NON-FR-DIST-0001`, `WBS-1.1.2.7`, `RISK-0005`, `RISK-0006`) and from the two runtime research
artifacts, `EVID-0008` and `EVID-0009`. The others came from ITER-C-04 and ITER-C-05.
Quoting the current total as the cost of the sitting would inflate the one number this project
has about its own overhead, which is the direction that flatters it.

**And notice which direction the last two went.** Both are documents, both attach to the same
iteration node, and **neither adds anything a check can confirm** — so the graph grew by two
edges and its `asserted` share stayed at 84%, the figure at that time. That is the honest
reading of registering research as evidence: it makes the work traversable from the WBS, and
it buys no verification at all.

## Key identifiers in this scope

- Business objective: `BUS-OBJ-0001`
- Requirements: `REQ-WBS-0001`, `REQ-RISK-0001`, `REQ-TRACE-0001`, `REQ-TRACE-0002`,
  `REQ-TRACE-0003`, `REQ-DONE-0001`, `REQ-READY-0001`, `REQ-GATE-0001`, `REQ-AUDIT-0001`,
  `REQ-VIEW-0001`, `REQ-CTX-0001`, `REQ-APV-0001`, `REQ-IMPACT-0001`, `REQ-INIT-0001`,
  `REQ-DOC-0001`, `REQ-GATE-0002`, `REQ-GATE-0003`, `REQ-GATE-0004`, `REQ-GATE-0005`,
  `REQ-GATE-0006`, `REQ-GATE-0007`, `REQ-GATE-0008`, `REQ-GATE-0009`, `REQ-GATE-0010`, `REQ-GATE-0011`, `REQ-TRACE-0004`,
  `REQ-GATE-0012`, `REQ-APV-0002`
- Quality attributes: `NON-FR-CORE-0001`, `NON-FR-CORE-0002`, `NON-FR-CORE-0003`,
  `NON-FR-CORE-0004`, `NON-FR-CORE-0005`, `NON-FR-CORE-0006`, `NON-FR-CORE-0007`,
  `NON-FR-CORE-0008`, `NON-FR-CORE-0009`, `NON-FR-CORE-0010`, `NON-FR-CORE-0011`,
  `NON-FR-CORE-0012`, `NON-FR-CORE-0013`, `NON-FR-CORE-0014`, `NON-FR-CI-0001`, `NON-FR-CI-0002`,
  `NON-FR-CI-0003`, `NON-FR-DOCS-0001`, `NON-FR-DIST-0001`, `NON-FR-DIST-0002`
- Test artifacts: `UNIT-CORE-0001`, `UNIT-DRV-0001`, `UNIT-APV-0001`, `UNIT-DOC-0001`,
  `UNIT-INIT-0001`, `UNIT-LIC-0001`, `UNIT-CORE-0002`, `UNIT-CORE-0003`, `INTG-CORE-0001`,
  `UNIT-GATE-0001`, `UNIT-GATE-0002`, `UNIT-GATE-0003`, `UNIT-CORE-0004`, `UNIT-GATE-0004`,
  `UNIT-CORE-0005`, `UNIT-CORE-0006`, `UNIT-TRACE-0001`, `UNIT-CORE-0007`, `UNIT-CORE-0008`,
  `UNIT-CORE-0009`, `UNIT-CORE-0010`, `UNIT-CORE-0011`, `UNIT-GATE-0005`, `UNIT-GATE-0006`, `UNIT-CORE-0012`,
  `UNIT-CI-0001`, `UNIT-GATE-0007`, `UNIT-DOC-0002`, `UNIT-DIST-0001`
- Evidence: `EVID-0001` to `EVID-0009` — the last two are the runtime research documents,
  `EVID-0008` the component reading and `EVID-0009` the runtime shape synthesised from it
- Iterations: `ITER-C-01`, `ITER-C-02`, `ITER-C-03`, `ITER-C-04`, `ITER-C-05`

## Canonical stores

| Artifact | File | Generated view |
|---|---|---|
| Artifacts | `.specify/traceability/requirements.yaml` | — |
| Relations, asserted | `.specify/traceability/traceability.yaml` | `traceability.md`, `coverage.md` |
| Relations, derived | `.specify/traceability/derived.yaml` | machine-owned; never hand-edit |

```bash
python3 extensions/openup/scripts/python/derive_edges.py --write
python3 extensions/openup/scripts/python/render_views.py --write
```
