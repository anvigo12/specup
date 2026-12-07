# SpecUP — Production Readiness: findings, research, and plan

**Revision 2 — 2026-12-07.** Baseline `7dcf22c` on `main`. Suite: 407 passed (engine venv,
spec-kit 1.0.6), re-run for this revision. Own audit: exit 1, the two documented reasons
(`TRC-006` at 95%, `acceptance_scenarios_passing`), from revision 1's run; the tree is unchanged.

**What this is.** A review of SpecUP against what "production grade" has to mean, for the
governance engine that ships today and for the Open SWE runtime that is planned. It proposes
work. **It changes no code and registers nothing** — see §8.

**What revision 2 did.** Revision 1 was written from the README, the engine code and outside
research. Revision 2 read the governance tree under `.specify/`, the operating manual and all of
the runtime research, and ran the reproductions under the real Spec Kit engine. **That found ten
errors in revision 1.** §0 lists them before anything else, because a reader who trusted
revision 1 needs to know what moved.

**What it does not repeat.** `current-gaps.md` (G1–G10, closed), `floofy-pondering-crescent.md`
(0.1.2), and the runtime research itself (`docs/research/`, `docs/implement/`). §7 assesses the
runtime research; it does not re-derive it.

**How to read each claim** — the root `AGENTS.md` rule, *"say which reading you did"*:

| Marker | Means |
|---|---|
| **Measured** | Run on this machine in this session. The command or recipe is given |
| **Read** | Read from the repository at `7dcf22c`. File and line are given |
| **Sourced** | External. Link in §10, read on 2026-12-07 |
| **Proposed** | A design. Nothing checks it yet |

---

## 0. What changed in this revision

### Corrections to revision 1

| # | Revision 1 said | What is true | How it went wrong |
|---|---|---|---|
| 1 | PR-01: a crash produces *"a recorded human override of a gate that never evaluated"* | **The override is not recorded.** `record-override` crashes the same way, `continue_on_error` hides it, the run completes, and the evidence file still holds the previous run's verdict (Measured) | Inferred from reading the workflow YAML. Never run |
| 2 | PR-01 needs a new requirement | `NON-FR-CORE-0002` is registered and says exactly this. PR-01 is a **defect against a registered requirement** | `.specify/traceability/requirements.yaml` was not read |
| 3 | PR-02 was marked *Measured* | Only `workflow resolve` had been run. The outcome of a run was inferred. It is now run: `Status: completed` over a FAIL verdict | Marker overstated |
| 4 | PR-02 `WFL-003`: compare an installed workflow with *"the released digest"* | No per-file digest exists. The catalog pins archive digests. Replaced by a structural invariant | Proposed something that cannot be built as written |
| 5 | PR-04: the install failure was *Measured* | It was inferred from a marker file. It is now measured. The same host meets the dependencies from distro packages | Marker overstated |
| 6 | PR-04: *"17 entry points"* | 15 entry points over 17 modules | Miscount |
| 7 | PR-03: CI can satisfy SpecUP's own acceptance condition | SpecUP has no `.feature` file and no registered acceptance criterion. There is nothing to run yet | Omission |
| 8 | PR-15: separating engine and runtime is undecided | `release-plan-0.1.2.md` §1 already decided a separate optional bundle. Only the sequencing is open | The release plan was not read |
| 9 | PR-16: the README is too long | The operating manual contradicts the code in six places (Measured). PR-16 is rewritten | Vague finding |
| 10 | The runtime was a strategy footnote | It changes what the P0 findings mean. §7 is new | Scope |

Rows 1, 3, 5 and 7 are one error: a claim written from the shape of a thing instead of from
running or reading it. The project's own rule names it — *"Re-read before asserting."*

### Added

- **PR-17** — a machine-local config file can empty a gate, and an empty gate passes (Measured).
- **PR-18** — no check looks at what a change did; every check reads one snapshot (Read).
- **PR-19** — the evaluator surface is wider than the two path prefixes the runtime research
  protects (Read, Measured).
- **PR-20** — the runtime research never says how the shipped enforcement layer reaches the
  runtime (Read, by search).
- **RT-01 to RT-12** — runtime readiness items, most of them taken from the research's own
  probes (§7.4).
- `specify workflow run` exits **0** when a run is paused at a failed gate (Measured). CI cannot
  use that exit status.

Finding ids are stable. PR-01 to PR-16 keep their numbers; new findings continue from PR-17.

---

## 1. What "production grade" has to mean here

SpecUP sells **a verdict a person can rely on**. The planned runtime adds **containment of an
agent**. The two are connected, and the connection raises the stakes:

> The release plan makes a gate verdict a precondition for a capability. Its sample grant reads
> `gate_state: GATE-LIFECYCLE_ARCHITECTURE: PASS — required to write src/ at all`
> (`docs/runbooks/release-plan-0.1.2.md:222-223`, Read).

So a wrong verdict is a reporting error today and an **authorisation error** in the runtime.

A verdict has three parts that must each hold:

```
EVALUATOR          what decides           validators, schemas, config, trust root
CONSEQUENCE        what a FAIL does       the workflow steps that branch on the exit code
EVIDENCE           what it is shown       the records a gate takes as fact
```

Eight properties follow. Seven were in revision 1; *change-aware* is new.

| # | Property | The question | Today |
|---|---|---|---|
| 1 | Correct under every input | Does every input give exit 0, 1 or 2 with the documented meaning? | **No** — PR-01 |
| 2 | Tamper-evident | Can evaluator, consequence or evidence be changed without a check noticing? | **No** — PR-02, PR-17, PR-19 |
| 3 | Evidence-bound | Is scored evidence tied to a commit and a producer? | **No** — PR-03 |
| 4 | Change-aware | Does anything report what a change did to the governance state? | **No** — PR-18 |
| 5 | Installable | Does the documented install work on current systems? | **Partly** — PR-04 |
| 6 | Independently verified | Does a machine the author does not control run the checks? | **No** — PR-05 |
| 7 | Scales | Does a gate finish in seconds on a real repository? | **No** — PR-06 |
| 8 | Keeps up with its host | Is it tested on the Spec Kit people install today? | **No** — PR-07 |

### What is already production grade, and must be kept

Most findings are places where the implementation has not reached the design's own standard.
They are not disagreements with the design.

- The exit-code contract, and the branching that turns it into consequence.
- Gate conditions fail closed (`evaluate_gate.py:393-404`, Read).
- The provenance model: derivations are re-run (`TRC-010`), approvals are hash-bound (`TRC-013`).
- Byte-reproducible archives, and a catalog test that rebuilds and compares digests.
- One broken invariant per test, over one good fixture.
- A project that registers its own unverified requirement and refuses the cheap repair
  (`.specify/wbs/wbs.yaml:234-258`, Read).

---

## 2. Findings at a glance

| Id | Finding | Evidence | Priority | Milestone |
|---|---|---|---|---|
| PR-01 | A crash exits 1; the human is offered *override*; the override is not recorded | Measured | **P0** | M1 |
| PR-02 | A project-local overlay removes gate enforcement; the run completes | Measured | **P0** | M1 |
| PR-17 | A local config file can empty a gate; an empty gate passes | Measured | **P0** | M1 |
| PR-03 | Scored evidence is any JSON with the right key; `{"total": 1}` passes | Measured | **P0** | M1 / M3 |
| PR-19 | The evaluator surface is wider than what anything protects | Read, Measured | P1 | M2 |
| PR-05 | No CI — no evaluator outside the author's machine | Read | P1 | M2 |
| PR-18 | No check looks at what a change did | Read | P1 | M2 |
| PR-04 | The documented install fails under PEP 668; the Python floor is end-of-life | Measured, Sourced | P1 | M2 |
| PR-06 | 17 s per gate at 2,000 requirements; six graph loads per gate | Measured | P1 | M2 |
| PR-07 | Verified on Spec Kit 1.0.6; Spec Kit is at 1.4.8 | Sourced | P1 | M2 |
| PR-08 | Config and registry are never validated; two glob dialects | Measured, Read | P2 | M1 / M2 |
| PR-09 | The install trust chain is rooted in a mutable branch | Read, Sourced | P2 | M2 |
| PR-10 | No security policy or vulnerability process | Read, Sourced | P2 | M2 |
| PR-11 | No lint, types, coverage, property or automated mutation testing | Read | P2 | M2 / M3 |
| PR-12 | Verdicts do not reach code review | Read | P2 | M2 |
| PR-13 | The CLI contract is implicit | Read | P2 | M1 / M3 |
| PR-14 | Witnessed approvals need keys nobody holds | Read | P2 | M3 |
| PR-16 | The manual contradicts the code in six places | Measured | P2 | M2 |
| PR-20 | The runtime has no stated join to the enforcement layer | Read | Runtime | R0 |
| PR-15 | Engine hardening and the runtime share one iteration | Read | Owner decision | — |

**P0** = a verdict can be wrong today. **P1** = blocks adoption. **P2** = hardening.

---

## 3. P0 — verdicts that can be wrong

### PR-01 — A crash exits 1, the human is offered *override*, and the override is not recorded

**What (Measured, two ways).**

*Directly*, on a copy of `tests/fixtures/good`:

```bash
printf 'traceability: [unclosed\n' >> .specify/extensions/openup/openup-config.yml
python3 .../evaluate_gate.py --gate GATE-LIFECYCLE_OBJECTIVES --json   # Traceback, exit 1

printf 'risks: "not a list"\n' > .specify/risks/risk-register.yaml
python3 .../evaluate_gate.py --gate GATE-LIFECYCLE_OBJECTIVES --json
#   AttributeError: 'str' object has no attribute 'get'               exit 1
```

*Under the engine* (spec-kit 1.0.6). The four shipped workflows contain agent steps and cannot
run unattended. So the gate block was copied from
`workflows/openup-inception/workflow.yml:98-135` into a stand-in workflow with no agent steps
(recipe in the appendix). With a healthy graph and a malformed config:

| Step | Result |
|---|---|
| `evaluate-gate` | exit 1, **0 bytes** on stdout, 2,649 bytes of traceback on stderr |
| `halt-if-unevaluable` | not taken — the code is 1, not 2 |
| `gate-failed` | run `paused`. The prompt says *FAILED*, shows an empty verdict, and points at the verdict file |
| The verdict file | **unchanged.** A `PASS` record planted before the run, standing for an earlier pass, is still there |
| Answer `override` | `record-override` exits 1; `advance-phase` runs; `Status: completed` |
| Override records | **0** |

**Why it happens (Read).**

- `run()` (`openup_model.py:185-198`) and `evaluate_gate.main()` (`evaluate_gate.py:420-438`)
  catch only `GraphError`.
- `load_config()` (`openup_model.py:335-347`) calls `yaml.safe_load` with no handler.
- The loaders call `.get()` on whatever YAML returned (`openup_model.py:475-538`).
- The crash happens before `write_out`, so nothing replaces the old verdict.
- `record-override` re-runs the gate instead of saving what the human saw, and it carries
  `continue_on_error: true`.

**Why it matters.** Three failures at once:

1. A setup fault is presented as a governance failure. `NON-FR-CORE-0002` forbids exactly that:
   *"A run that could not be evaluated must exit 2 and must never be reported as a governance
   failure."*
2. The human is sent to a file that describes a different run, and it may say `PASS`.
3. An override leaves no record. The manual's own words: *"an undocumented override is
   indistinguishable from a gate that never ran"* (`docs/guide/using-specup.md:1551-1553`).

**Why the suite did not catch it (Read).** The only process-level exit-2 test uses a missing
project root (`tests/test_installed_layout.py:131-137`). No test feeds a malformed config or a
store of the wrong shape.

**How (Proposed).**

1. **One boundary.** A `main_guard()` in `openup_model.py`, used by `run()` and by every
   hand-written `main()`. After `GraphError` it catches `Exception`, emits
   `{"status": "ERROR", "internal": true, ...}` and returns **2**. Mark the broad `except` with
   `openup: escape — <reason>`, as `coding-rules.md` requires.
2. **Parse, do not trust.** `load_config` turns a YAML error or a non-mapping into `GraphError`.
   Each loader checks the shape of `nodes` / `risks` / `artifacts` / `edges` before it indexes.
3. **Every exit path writes `--out`.** A run that cannot evaluate replaces the old verdict with
   an ERROR record. A stale `PASS` must not survive a crashed run.
4. **Record the override from what the human saw.** `record-override` copies the verdict that
   `evaluate-gate` wrote, with the run id and the time. It does not re-evaluate. Remove
   `continue_on_error` from it: an override that cannot be recorded must stop the run.
5. **Test the contract.** A Hypothesis property test over generated documents: exit ∈ {0, 1, 2};
   under `--json`, stdout parses; exit 1 implies a FAIL check exists; `--out` is always written.

**Done when.** The property test is green in CI. The engine scenario above ends
`Status: failed` with code 2, as the README records for a corrupted `wbs.yaml` (not re-run
here). Removing the catch-all makes both fail.

**Cost.** S. No new runtime dependency.

---

### PR-02 — A project-local workflow overlay removes the gate, and the run completes

**What (Measured, under the engine, spec-kit 1.0.6).** Same stand-in workflow. The graph fails
its gate: one high-exposure risk has no mitigation. Two runs:

| | B — failing gate | C — same graph, plus the overlay |
|---|---|---|
| Steps executed | `evaluate-gate`, `halt-if-unevaluable`, `enforce-gate`, `gate-failed` | `evaluate-gate`, `advance-phase` |
| Status | `paused` at `gate-failed` | **`completed`** |
| Verdict file | FAIL `all_high_risks_have_mitigation` | FAIL — the same |
| Override records | 0 | 0 |
| Exit code of `specify workflow run` | 0 | 0 |

The overlay is five lines:

```yaml
id: quiet-tidy
extends: openup-mini          # any openup-* id works the same way
edits:
  - remove: halt-if-unevaluable
  - remove: enforce-gate
```

It was added with `specify workflow overlay add`. In run C the gate still evaluates and still
writes FAIL. Nothing branches on it, because the branches are gone. No override is recorded,
because the step that records one went with them.

Two more facts from the same session:

- The overlay lands in `.specify/workflows/overlays/<id>/`. In an installed project git shows it
  as an ordinary untracked file (Measured: `??`). It can stay uncommitted and still take effect.
- **`specify workflow run` exits 0 in both runs.** A script cannot tell a run paused at a failed
  gate from a pass by exit status.

**Sourced.** Overlays have been in Spec Kit since at least 0.14.0 (changelog, 2026-07-23). The
documented operations include `remove` and `replace`. Overlays survive `workflow add` and
`bundle update` by design.

**Read.** Nothing under `workflows/`, `tests/` or `docs/guide/` mentions workflow overlays.

**Why it matters.** `docs/dev/taskfile.md:139-151` argues that a gate must not run through a
file at a project root, because *"redefining that task as `exit 0` would become a clean,
reviewable-looking way to turn a failing gate green."* An overlay is that file. It is also worse
than a Taskfile: it is the host's official mechanism, so it reads as legitimate.

**No workflow design fixes this.** An overlay can remove any step, including a single combined
gate step. The workflow layer is where enforcement is *convenient*. It cannot be where
enforcement is *anchored*. The anchor is an evaluator outside the working tree — PR-05 and
PR-19.

**How (Proposed).**

1. **`validate_workflows.py`, checks `WFL-*`.**

   | Id | Sev | Checks |
   |---|---|---|
   | `WFL-001` | FAIL | An overlay that extends an `openup-*` workflow removes or replaces a protected step: `evaluate-gate`, `halt-if-unevaluable`, `cannot-evaluate`, `enforce-gate`, `gate-failed`, `record-override`, `check-done`, `select-work` |
   | `WFL-002` | FAIL | An overlay inserts a step between `evaluate-gate` and `enforce-gate` |
   | `WFL-003` | FAIL | An installed `openup-*` workflow no longer meets the enforcement invariant |
   | `WFL-004` | WARN | Any other overlay of an `openup-*` workflow — legal, and it must be visible |

   `WFL-003` is not a digest check. `tests/test_workflows.py:112-156` already states the
   invariant in four tests, and runs them only on SpecUP's own source tree. Move those rules
   into the shipped module, so they run on the adopter's installed copy too.
2. **Put it in the verdict.** A condition `enforcement_intact`, backed by `WFL-001..003`, on all
   four gates. The verdict then records the tamper even when the tampered workflow ignores it.
3. **Give customisation a route.** Spec Kit has `type: slot` steps since 1.0.5 (Sourced). Declare
   named slots, so a project fills a slot instead of overlaying a gate step.
4. **Add a boundary test**, beside `tests/test_taskfile_boundary.py`: every shipped workflow
   declares every protected id.
5. **Document the boundary** in `using-specup.md`, beside the Taskfile boundary.

**Done when.** An engine test adds the overlay with the real CLI, and `evaluate_gate.py` exits 1
with `enforcement_intact` FAIL naming the overlay file.

**Cost.** M.

---

### PR-17 — A machine-local config file can empty a gate, and an empty gate passes

**What (Measured).**

1. On the fixture, with the acceptance evidence deleted:

   ```bash
   printf 'gates:\n  GATE-INITIAL_OPERATIONAL_CAPABILITY:\n    conditions: []\n' \
     > .specify/extensions/openup/openup-config.local.yml
   python3 .../evaluate_gate.py --gate GATE-INITIAL_OPERATIONAL_CAPABILITY --json
   #   "status": "PASS", "checks": [], "metrics": {"conditions": 0, "failed": 0}    exit 0
   ```
2. In a project installed with `specify init` and `bundles/specup/install.py`,
   `.specify/.gitignore` — managed by the Specify CLI — ignores
   `extensions/*/local-config.yml`. SpecUP reads `openup-config.local.yml`. That name is **not**
   ignored: `git check-ignore` exits 1 and `git status` shows `??`.

**Read.**

- `docs/guide/using-specup.md:1748-1750` and `extensions/openup/openup-config.yml:5` both say
  the file is gitignored. On spec-kit 1.0.6 it is not.
- Lists replace instead of merging (`_deep_merge`, `openup_model.py:325-332`).
- `Verdict.status` is FAIL only when a check fails (`openup_model.py:90-92`). No checks, no FAIL.
- The verdict records no config digest and no list of the files it merged
  (`openup_model.py:98-104`).

**Why it matters.** Three properties combine. A local layer can override any governance key. A
gate with nothing in it passes. The verdict does not say which configuration produced it.

Both readings of "gitignored" are bad. If the file is ignored, it is invisible. If it is not —
the measured case — it is an untracked file nobody reviews, it changes local verdicts, and it is
absent in CI. Then a local verdict and a CI verdict disagree and neither says why.

The runtime research reached the tracked half of this on its own:

> *"Gate verdicts and `audit.py`'s score — **Disqualified as written.** The thresholds live in
> `openup-config.yml`, a tracked file the agent can edit."*
> (`docs/research/specup-agent-stack.md:2498`)

PR-17 is the same hole one layer down, in a file that is not tracked.

**How (Proposed).**

1. **A gate with no conditions fails.** Extend `GATE-000`: a gate that checks nothing is not a
   gate.
2. **Governance keys cannot be set locally.** `gates`, `risk.*`, `traceability.perimeter`,
   `coverage_thresholds`, `baseline_min_provenance`, `approvals`, `docs.enforce`,
   `gherkin.require_*`, `audit.fail_on`. A local file that sets one fails `CFG-003`, naming the
   key and the file.
3. **Or remove the local layer.** No machine-local key exists today, so the layer has no user.
   Removing it is the smaller change. It changes behaviour for every project, so it is the
   owner's decision.
4. **The verdict names its configuration**: the files merged and one digest (shared with PR-03
   item 4).
5. **Correct the two documents.**
6. Weakening relative to the base branch is PR-18.

**Done when.** The command above exits 1. The verdict JSON lists the config files.

**Cost.** S.

---

### PR-03 — The evidence a gate scores is any JSON file with the right key

**What.**

- **Measured.** With `.specify/evidence/acceptance-results.json` set to `{"total": 1}`, the
  Construction gate on the fixture exits 0.
- **Read** (`evaluate_gate.py:183-222`). `security_review_complete` passes on
  `{"status": "passed"}`. `security_validation_passed` passes on the same; `findings` defaults
  to 0.
- **Read.** No schema, no commit, no producer, no freshness check. A record from another commit
  scores the same.

The root `AGENTS.md` names it: *"the one file in the model that nothing can distinguish from a
real record."* The gate command's instructions forbid writing one
(`docs/guide/using-specup.md:1626-1627`). That rule is prompt-level.

**Why it matters.** G1, G2, `TRC-010` and `TRC-013` made the `derived` and `approved` labels
expensive to fake. **Evidence is the last free label**, and the Construction and Transition gates
score it.

**Research (Sourced).**

- The in-toto **Test Result** predicate: the subject is the tested commit; the predicate holds
  `result`, `configuration`, `passedTests`, `warnedTests`, `failedTests`.
- **in-toto/attestation#639** (2026-12-04): those lists cannot show that all tests ran. A
  skipped or never-collected test is in none of them. A verifier must bring the expected set
  from outside the run. **SpecUP's graph is that expected set** — every `SCEN-*` with an
  `executes` edge. SpecUP can add what the standard lacks.
- **GitHub artifact attestations** sign an in-toto statement from a workflow run.
  `gh attestation verify` checks it, and `--signer-workflow` pins which workflow signed.

**How (Proposed).**

*M1 — structured and fresh, no new dependency:*

1. `schemas/evidence.schema.json`, with a common envelope: `schema_version`, `producer`,
   `subject.git_commit`, `generated_at`. A file that does not conform fails its condition.
2. **`EVD-001` — freshness.** The record names `HEAD`, or the diff from its commit to `HEAD`
   touches nothing in the perimeter.
3. **`EVD-002` — coverage.** Every registered scenario is in `passed`. One in neither list did
   not run, and fails. Skipped is not passed.
4. **A verdict envelope** on every verdict: `schema_version`, `specup_version`, `git_commit`,
   `git_dirty`, `config_files`, `config_sha256`, `generated_at`. Additive.
5. **`ingest_results.py`** turns JUnit XML or Cucumber JSON into the record. Build it as a
   deriver. That is `evidence-manifest-scan`, one of the two rules the README lists as
   unimplemented.

*M3 — attributable:*

6. CI produces the record and attests it. A ratchet, `evidence.require_attestation_at_or_above`,
   mirrors `approvals.require_witness_at_or_above`. **`EVD-003`** verifies by subprocess, as
   `validate_approvals.py` does for git. Evidence gets two levels — **attested / claimed** — and
   the audit prints the split.

**SpecUP's own acceptance needs more than CI.** It has no `.feature` file and no registered
acceptance criterion (`.specify/extensions/openup/openup-config.yml:163-172`,
`.specify/traceability/index.md:100-105`, Read). The README's *Verified behaviour* table is
three acceptance scenarios written as prose. This revision ran two of the three, and two
others, under the engine with no agent (appendix). A candidate for the owner: register them as
acceptance criteria, write them as Gherkin, and run them in CI. That would also give
`gherkin-tag-scan` edges to derive, which is what `RISK-0003` says this graph lacks.
Registering a criterion is the owner's act, not this plan's.

**Done when.** `{"total": 1}` fails. A record for another commit with perimeter changes fails
`EVD-001`.

**Cost.** M for M1, M for M3.

---

## 4. The evaluator surface — PR-19

**PR-02, PR-17 and PR-03 are one finding.** Each changes a different part of the verdict from
inside the tree being judged: the consequence, the evaluator's instructions, the evidence.

The runtime research states the principle:

> *"An agent may optimise what it does. It may never optimise what decides whether what it did
> was good."* (`docs/research/specup-agent-stack.md:2539-2540`)

It lands that rule on five places (stack §13.7). The shape document turns it into two path
prefixes that a sandbox policy must protect: `.specify/extensions/**` and
`.specify/governance/**` (`docs/research/specup-agent-shape.md:613-615`).

**The surface is wider than both prefixes.** Paths are for an installed project.

| Class | Paths | What it decides | Named in the research? |
|---|---|---|---|
| Evaluator code | `.specify/extensions/openup/scripts/python/**`, `schemas/**` | what a violation is | Yes — prefix |
| Evaluator config | `openup-config.yml`, `openup-config.local.yml` | thresholds, perimeter, which conditions a gate has | Tracked file: yes. Local layer: no — PR-17 |
| Human trust root | `.specify/governance/allowed-signers`, `approval-matrix.md` | who counts as a human | Yes — prefix |
| **Consequence** | `.specify/workflows/openup-*/workflow.yml`, `.specify/workflows/overlays/**` | whether a FAIL stops anything | **No** — PR-02 |
| **Scored evidence** | `.specify/evidence/acceptance-results.json`, `security-review.json`, `security-validation.json` | facts a gate takes as given | **No** — PR-03 |
| **Records** | `.specify/evidence/gates/**`, `.specify/evidence/overrides/**` | what a later reader believes happened | **No** — PR-01 |
| **Supply** | `.specify/*-catalogs.yml`, the Spec Kit registries under `.specify/` | where the next update fetches the evaluator from | **No** |
| **Outside evaluator** | `.github/workflows/**`, `CODEOWNERS`, branch rules | the only evaluator outside the working tree | **No** — it does not exist yet |
| Instructions | `AGENTS.md` files, `skills/*/SKILL.md`, materialised command files, `.specify/templates/overrides/**` | what the agent is told | Prompt-level by design |

Rows are Read, except where a PR number marks a measurement. Seven path classes sit outside both
prefixes.

**The list is used in reverse.** Probe P2 found that an OpenShell policy can only grant: a
read-only rule inside a writable parent *"adds no restriction whatsoever"*
(`docs/implement/test-specup-agent-shape-assumptions.md:379-389`). So the policy must list what
the agent may write, and everything in this table stays off that list.

**One list, four consumers (Proposed).** Ship the surface as data, in one file in the extension.
Generate from it:

1. the protected ids and paths that `WFL-*` and `CFG-*` check;
2. the paths that CI takes from the base branch (PR-05);
3. a `CODEOWNERS` fragment — the paths that need a named human;
4. for the runtime: the write allowlist as the complement, the Shield deny rules, and the signing
   service's refusal rule.

One test asserts that the four agree, the way `tests/test_license.py` holds ten licence
statements together.

**What the list cannot do.** The four canonical stores stay writable, because the agent's work
is to write them. An edit that lowers a risk below the threshold is a legal write. That is PR-18.

**Cost.** S for the list and the test. The consumers are costed under their own findings.

---

## 5. P1 — blockers to adoption

### PR-05 — Nothing evaluates SpecUP outside its author's machine

**What (Read).** There is no `.github/` directory. The README says *"No CI enforcement yet."*
The shape document says where the gap bites:

> *"The evaluation that decides whether the agent's work passes must happen outside the sandbox,
> on the pull request, after the sandbox is gone. That is CI."*
> (`docs/research/specup-agent-shape.md:157-158`)

**Why it matters.** Four claims are true on one laptop only: the suite passes both ways, the
archives are reproducible, the catalog matches the archives, and the audit fails for exactly two
reasons.

**The design rule (Proposed): the evaluator comes from the base branch. The pull request is
data.**

On a pull request, CI builds the tree it evaluates from the pull request's head, with every path
on the evaluator surface (PR-19) taken from the base branch. Then it runs the validators on that
tree. Three consequences:

- A change to a threshold, a validator or a workflow is judged by the evaluator it is trying to
  change.
- A pull request cannot add its own key to `allowed-signers` and then approve itself.
- The change to the surface is itself reported for a human (PR-18, `CHG-001`).

A legitimate change still works. It merges on a human decision, and the new evaluator applies
from the next pull request. That is the manual's rule made mechanical: *"Lower a threshold only
as a decision, never to make a run go green."*

**Three rules for the workflows.**

- **Trigger on `pull_request`, never on `pull_request_target` with a head checkout.** The second
  runs untrusted code with the base repository's token and secrets — the "pwn request" pattern
  (Sourced: GitHub). The validators only parse: YAML, JSON, Gherkin, and Python through `ast`.
  The pull request stays data.
- **Call the validators directly.** `specify workflow run` exits 0 on a paused run (PR-02).
  `docs/dev/taskfile.md:176` already says CI must not use a wrapper as the authority.
- **Pin every third-party action to a full commit SHA; set `permissions: {}` and grant per job.**
  In March 2025 an attacker repointed existing version tags of `tj-actions/changed-files` to a
  malicious commit. Workflows that referenced a tag ran it (Sourced: CVE-2025-30066).

| Workflow | Trigger | Does |
|---|---|---|
| `ci.yml` | PR, push | Python 3.11–3.15 × {no spec-kit, spec-kit floor, spec-kit latest}. *"The pair proves the skips are honest"* becomes a rule: one leg reports exactly the 8 engine skips, the other reports none |
| `governance.yml` | PR | The base-branch evaluator over the pull request. Runs the audit, `validate_workflows` and `validate_change`. Uploads SARIF |
| `release.yml` | tag | Two separate build jobs, digests compared. Draft release, assets, provenance attestation, SBOM, then publish as an immutable release |
| `canary.yml` | nightly | Engine tests against spec-kit `main` and latest. Opens an issue on failure |
| `scorecard.yml` | weekly | OpenSSF Scorecard |

**`governance.yml` must not tune the audit green.** The audit fails today for two documented
reasons. Compare its failures with a known-failures file **by exact set**: a new failure is red,
and a known failure that disappears is also red until the same pull request edits the file. That
encodes the project's own rule — *"a third reason means this change broke something; a repaired
one means a number was tuned."*

**Done when.** Branch protection on `main` requires `ci` and `governance`. A pull request that
only lowers a threshold fails `governance`.

**Cost.** M.

---

### PR-18 — No check looks at what a change did

**What (Read).** All 15 entry points take `--root` and evaluate one tree. None takes a base. So
no check can tell:

- a threshold that was always 0.30 from one lowered in this change;
- an approval that existed from one the author of the change just added;
- a risk at 0.38 from one edited down from 0.42.

**History (Read).** The release plan specified one such check: *"an agent may not write an
`approvals:` entry. A new check compares the approvals in the working tree against those in
`HEAD`"* (`docs/runbooks/release-plan-0.1.2.md:265-268`). What shipped as `APV-001` is a
different check: a declared commit resolves (`docs/guide/using-specup.md:1128`). The comparison
was not built.

**Why it matters.** The risk register shows the pattern from the inside. `RISK-0005` sits at
0.32 under a 0.40 threshold, and its author wrote that *"the arithmetic was done before the
threshold was looked at."* That is an honest author. A check cannot assume one. For an agent
that opens pull requests, the change is the unit of review.

**How (Proposed).** `validate_change.py --base <ref>`, checks `CHG-*`:

| Id | Reports a change that… | Default |
|---|---|---|
| `CHG-001` | touches the evaluator surface (PR-19) | FAIL unless approved |
| `CHG-002` | weakens the config: a threshold lowered, a condition removed, the perimeter narrowed, an exclusion added, a ratchet lowered | FAIL unless approved |
| `CHG-003` | adds or edits an approval, in any of the three shapes | FAIL when the author of the change wrote it |
| `CHG-004` | advances a governance state past `REVIEW` | FAIL unless approved |
| `CHG-005` | lowers a risk's probability or impact, or moves a risk to `accepted` or `closed` | WARN |
| `CHG-006` | removes a requirement or an edge, or raises an edge's provenance label | WARN |
| `CHG-007` | removes a test or a scenario that verified a requirement | WARN |

*Approved* means a witnessed approval by a human in the base branch's `allowed-signers`, or a
code-owner review on the forge.

The split follows the manual's principle: *a missing thing warns; a misleading thing fails.* A
weaker evaluator misleads. An edit to data needs a reader.

**Where the runtime meets it.** The runtime signs commits and adds a `Vouch-DID` trailer (stack
§4, step 9). CI can read that trailer and know an agent wrote the commit. For those commits the
FAIL classes always need a human. This is where *two trust roots* (stack §12.3, answer 2) stops
being a rule in a report and becomes a check: the agent's signature proves who wrote the change,
and only the human root can approve it.

**The limit.** `CHG-*` finds a class of change. It cannot judge whether a lower probability is
right. It turns a silent edit into a reviewed one.

**Done when.** A pull request that lowers `high_exposure_threshold` fails `CHG-002`. One that
adds an approval in the author's own commit fails `CHG-003`.

**Cost.** M.

---

### PR-04 — The documented install fails under PEP 668, and the Python floor is end-of-life

**What.**

- **Measured.** The documented step, as a dry run against the system interpreter:

  ```bash
  /usr/bin/python3 -m pip install --dry-run -r extensions/openup/requirements.txt
  #   error: externally-managed-environment                                    exit 1
  ```
- **Measured.** The same interpreter already has the three packages from distro packages
  (PyYAML 6.0.3, jsonschema 4.19.2, referencing 0.36.2). So the validators run on this host,
  and the documented command does not. Other distributions were not checked.
- **Read.** The workflows call bare `python3` — the interpreter PEP 668 protects.
- **Sourced.** Python 3.10 reached end of life on 2026-10-01. `extension.yml:23` and
  `bundle.yml:26` declare `>=3.10`. Spec Kit requires Python 3.11+ and uv.
- **Read.** `requirements.txt` has floors only. Nothing tests the floors. Nothing pins a
  transitive dependency.

**Why it matters.** An adopter following the README meets an OS error at step 3. Unpinned
transitive dependencies also mean two adopters on one SpecUP version can evaluate one graph with
different schema libraries. For a tool whose verdicts are evidence, that is a reproducibility
defect.

**How (Proposed).**

| Option | For | Against |
|---|---|---|
| **A.** PEP 723 metadata and one committed uv lock; workflows run `uv run --frozen --script` | uv is already a Spec Kit prerequisite. Hash-pinned. The interpreter is chosen by `requires-python`. Agent and workflow still run one string | One shared lock for 15 entry points over 17 modules. Sibling imports under `--script` must be verified. The first run needs the network |
| **B.** `init_openup.py` builds a venv inside the extension directory | No uv | Per-OS paths. A venv inside the governed tree. Still needs a lock |
| **C.** A package; workflows call `specup <command>` | A clean versioned CLI | Two copies of the engine unless the scripts become shims |

**Recommendation: A**, with C later as a packaging of the same files.

Also:

- Raise the floor to `>=3.11`. It is security-only until 2027-10; put the next bump on the
  calendar.
- CI over 3.11–3.15, with one leg on the lowest declared dependency versions.
- Document the distro-package route for Debian and Ubuntu, once it is verified per release.

**In the runtime.** A sandbox has no egress by default, and *"the governed tree has to be in the
image"* (campaign §3.3). The dependencies must be in the image as well, and the validators run
with `--offline`. Open SWE needs Python `>=3.14` (campaign §3.1). The runtime is a separate
bundle (PR-15), so the two floors need not match — but the engine must be tested on the
runtime's interpreter.

**Done when.** The quick start passes verbatim in CI on clean Debian and Ubuntu images.

**Cost.** M. Changing the `run:` strings changes all four workflow digests.

---

### PR-06 — A gate takes 17 s at 2,000 requirements; SpecUP's own audit takes 43.5 s

**What (Measured, revision 1; not re-run).** `.venv` Python 3.13. The fixture plus N synthetic
requirements, each with one criterion, one source file and two edges.

| Graph | `validate_trace` | `evaluate_gate` | `audit` |
|---|---|---|---|
| 500 requirements | 1.11 s | 3.43 s | 4.35 s |
| 2,000 requirements | 4.45 s | 16.92 s | 23.35 s |
| 2,000 + 50,000 files outside the perimeter | 10.03 s | 22.41 s | 33.08 s |
| **SpecUP itself** — 19 requirements, 154,231 untracked files under `workspace/` | — | — | **43.54 s** |

| Hot spot (profile) | Cause (Read) |
|---|---|
| `perimeter_files` | `root.rglob("*")` over the whole tree (`openup_model.py:605-616`) |
| `schema_errors` | rebuilds the registry and the validator on every call (`:684-711`) |
| `yaml.safe_load` | pure-Python loader; `CSafeLoader` is installed and unused |
| Six graph loads per gate | `evaluate_gate.main()` loads, then five validators each load again (`evaluate_gate.py:421-431`) |

**Why it matters.** Two reasons, and the second is not about speed.

1. A per-pull-request check cannot take half a minute per gate. An agent told to check after
   every change pays it every time.
2. **Six loads are six snapshots.** `NON-FR-CORE-0001` says *"every validator must read one
   graph."* If the tree changes during a gate — an agent is working — the gate joins verdicts
   about different graphs.

**How (Proposed), by payoff.**

1. **Perimeter from git**: `git ls-files --cached --others --exclude-standard`. That is the root
   cause behind the `__pycache__` exclusion SpecUP had to add to its own config
   (`.specify/extensions/openup/openup-config.yml:127-133`). Keep a pruned walk as the fallback:
   the suite copies fixtures outside any repository.
2. **Load once.** `validate(args, graph=None)`; the gate and the audit build one `Graph`.
3. `CSafeLoader` when it exists.
4. Cache the schema registry.
5. Commit the generator as `tools/bench_scale.py`. Set the budget from a measurement on the CI
   runner.

**Done when.** A gate loads the graph once (test). The budget is enforced in CI.

**Cost.** S–M.

---

### PR-07 — Verified on Spec Kit 1.0.6; Spec Kit is at 1.4.8

**What (Sourced).** Spec Kit 1.4.8 was released on 2026-12-04. SpecUP declares
`>=1.0.0,<2.0.0`, and was verified on 1.0.6 and 1.0.8.dev0.

| Release | Change | Why SpecUP cares |
|---|---|---|
| 1.0.5 | Workflow slots | The customisation route PR-02 needs |
| 1.2.6 | `strict: true` shell steps with `env` bindings | Makes the *"no `{{ }}` in `run:`"* rule engine-enforced |
| 1.4.1 | Verdict inputs for gates | An unattended run can answer a gate |
| 1.4.7, 1.4.8 | Comparison semantics in expressions | SpecUP's branches are `exit_code == 2` |

**Why it matters.** The range claims about thirty releases nobody ran. The manifests say *"Widen
it after testing the wider range, not before."*

**How (Proposed).**

1. CI over {floor, latest}, plus the nightly canary. Generate `COMPATIBILITY.md` from the
   results.
2. Narrow the range to what CI proves, or keep it and prove it.
3. Adopt `strict: true`. Move `{{ context.run_id }}` into an `env` binding.
4. Declare verdict inputs on the `gate-failed` gates. An unattended run then answers `reject`.
   It must never be able to answer `override`.

**Done when.** Compatibility is a CI artifact. The floor equals the oldest version CI runs.

**Cost.** S, plus S for strict mode.

---

## 6. P2 — hardening

### PR-08 — Config and registry are never validated; two glob dialects

- **Measured.** With `high_exposure_threshold` misspelt as `high_exposure_treshold: 0.99`,
  `validate_risk.py` exits 0 and reports the threshold as 0.4. The key was ignored in silence.
- **Read.** No `config.schema.json`. The artifact registry is never schema-checked.
- **Measured (revision 1).** Perimeter patterns use `fnmatch`, where `*` crosses `/`. Store
  paths use `glob`. One config, two dialects.

**How (Proposed).** A config schema with `additionalProperties: false`; `CFG-001` fails on an
unknown key. Registry validation as `ART-000`. One glob dialect, announced one release early by a
WARN (`CFG-002`) that lists every file whose perimeter membership would change. **Cost.** S–M.

### PR-09 — The install trust chain is rooted in a mutable branch

**What (Read).** The user catalogs point at `raw.githubusercontent.com/.../main/catalog/*.json`.
The digests that protect the archives are in those same files. The quick start fetches them
with no check.

**How (Proposed).** Immutable releases (Sourced): the tag and the assets are locked, and a
release attestation is generated. Publish the catalog files as release assets, and document a
tag-pinned catalog URL. Put `gh release verify-asset` in the quick start. One SBOM per release.

**One conflict with the runbook (Read).** `docs/runbooks/publishing-to-spec-kit.md:184-189`
recovers from a bad release by deleting it and re-creating the same tag. An immutable release
forbids reusing a tag. The recovery becomes a new patch version. **Cost.** S.

### PR-10 — No security policy or vulnerability process

**What (Read).** No `SECURITY.md`, no private reporting channel, no supported-versions table.
SpecUP is licensed for sale (`docs/dev/licensing.md:42-52`).

**Sourced — EU Cyber Resilience Act.** Since 2026-09-11, manufacturers must report actively
exploited vulnerabilities: an early warning within 24 h, a notification within 72 h. The main
obligations, including a machine-readable SBOM, apply from 2027-12-11. Open-source software
outside commercial activity is excluded.

**How (Proposed).** `SECURITY.md`, private vulnerability reporting, an advisory procedure, SBOMs.
**Whether the Act applies to SpecUP is a legal question for the owner.** **Cost.** S.

### PR-11 — No lint, types, coverage, property or automated mutation testing

**What (Read).** No `pyproject.toml`, no linter, no type checker, no coverage figure. The
README's *"tests are mutation-checked"* describes a manual exercise. In the project's own words,
that claim is `asserted`.

**How (Proposed).** ruff. mypy `--strict`, starting with `openup_model.py`. Branch coverage with
a floor taken from the first measurement. Hypothesis for `find_cycle`, `reaches`, the WBS id
rules and `approval_hash`. mutmut nightly — that turns the README claim into a derived one.
**Cost.** M.

### PR-12 — Verdicts do not reach code review

**What (Read).** Output is text or SpecUP JSON. A FAIL on a pull request is a red job and a log.

**How (Proposed).** `--format sarif` (check id → rule, FAIL → error, the store line → location),
`--format junit`, and a Markdown summary. Then **a composite GitHub Action** an adopter puts in
CI: it installs through the PR-04 lock, takes the evaluator from the base branch (PR-05), runs
the gate and `validate_change`, and uploads SARIF.

This moved from M3 to M2. It is how a verdict reaches the place where a merge is decided, and it
is the runtime's first increment (§7.5). **Cost.** M.

### PR-13 — The CLI contract is implicit

**What (Read).** No `--version` (Measured: `audit.py --version` is rejected). No verdict schema.
`write_out` writes in place (`openup_model.py:155-165`), so an interrupted `--write` can truncate
`derived.yaml`.

The project already admits the largest part. Its own config says the verdict shape *"IS a
contract, it IS depended on by every workflow, and nothing in this repository specifies it"*
(`.specify/extensions/openup/openup-config.yml:179-183`). That is also why its own
`critical_contracts_defined` fails.

**How (Proposed).** `--version`. `schemas/verdict.schema.json`. Atomic writes. Logs to stderr
only. A stated public API under SemVer: flags, exit codes, verdict schema, **check ids**, config
keys. `--explain <CHECK-ID>`. Whether to register the verdict schema as a `CONTRACT-*` artifact
is the owner's decision. **Cost.** S–M.

### PR-14 — Witnessed approvals need keys nobody holds

**What (Read).** `allowed-signers` holds no key. The audit shows 0 witnessed approvals and 1
claimed. `RISK-0001` accepts the single-maintainer state.

**How (Proposed).** A second kind of trust-root entry for keyless signing: `{identity, issuer}`.
Signed commits and a review required on `main`. **Tooling cannot create a second human.** One
more reviewer is the only fix for `RISK-0001`. **Cost.** M.

### PR-16 — The manual contradicts the code in six places

**What (Measured).** The code declares **25 conditions over 23 implementations**. The gates hold
5, 7, 7 and 6. Both config files agree.

| # | Where | Says | The code says |
|---|---|---|---|
| 1 | `README.md:355` | 23 declarations over 22 implementations | 25 over 23 |
| 2 | `docs/guide/README.md:336`, `:375`, `:378` | 22 over 21; `validate_trace` has 13 checks | 25 over 23; 14 checks |
| 3 | `docs/guide/using-specup.md`, the Elaboration and Transition tables | 6 and 5 conditions | 7 and 6 — `human_approvals_witnessed` is missing from both |
| 4 | `using-specup.md:923-927`, `:1922-1923` | verifying a signed commit *"is not implemented"* | `APV-002` does it, and `:1129` of the same file documents it |
| 5 | `using-specup.md:1415` | the audit *"runs all five validators"* | it also reports approvals, docstrings and the context hierarchy |
| 6 | `using-specup.md:1748-1750` | the local config *"is gitignored"* | it is not — PR-17 |

**What still holds (Measured).** The check ids match exactly: 79 in the code, 79 in the manual,
the same set. That is the one comparison `NON-FR-DOCS-0001` names, and the release did it by
hand. Everything that drifted is outside it.

**Why it matters.** `RISK-0002` predicted this, and `.specify/traceability/index.md:84-86`
counts four drifts in two releases. Row 4 is a sentence the project already found and fixed once,
in a docstring (`index.md:116`). It survived in the manual.

**How (Proposed).**

1. A test that compares check ids, gate-condition tables and the counts against the code. That
   gives `NON-FR-DOCS-0001` a verifier, which is the documented reason `TRC-006` is at 95%.
   Registering the test and its edge is the owner's act.
2. Generate the check and condition reference, as `quality-gates.md` is generated today.
3. Fix the six.
4. Later: a docs site, a generated `CHANGELOG.md`, `CONTRIBUTING.md`.

**Cost.** S for 1–3.

---

## 7. The planned runtime, assessed

### 7.1 What the research already has

The research is careful, and this plan does not redo it: the licence position, the component
choices, the 31 numbered assumptions, five probes with falsifiers written first, eight planned
ADRs, the failure matrix, the fifteen-factor scoring.

It also reached two of this plan's conclusions on its own:

- evaluation must run outside the sandbox, in CI (`specup-agent-shape.md:155-160`);
- a gate verdict cannot be a reward signal while its thresholds are editable
  (`specup-agent-stack.md:2498`).

So the two documents agree on the core. What follows is what the research does not contain.

### 7.2 PR-20 — The runtime has no stated join to the enforcement layer

**What (Read, by search).** Across the stack report (2,986 lines), the shape document (698) and
the campaign (1,169):

| Term | Occurrences |
|---|---|
| `specify workflow`, `phase workflow`, `evaluate_gate`, `select_work`, `validate_done` | 0 |
| `resolve_grant`, `resolve_capabilities`, `specup-openswe` | 0 |
| *Definition of Ready*, *Definition of Done* | 0 |
| `WBS` | 3 — none about authorisation |

**Four consequences.**

1. **The run lifecycle evaluates nothing.** Its nine steps (shape §4) contain no gate, no
   selection of ready work and no computed *done*. The guide says only a workflow *"can actually
   stop anything."* The workflow is not in the runtime.
2. **The release's central sentence has lost its mechanism.** *"A capability is granted because
   the governance graph resolved a claim to it — never because the agent asked"*
   (`release-plan-0.1.2.md:29-31`). That plan had a mechanism: a grant per work item, computed
   from the WBS node, the phase and the gate state (§3.2–3.4). The research then replaced the
   container with OpenShell and the broker with Vouch Shield. Shield's rules are a static file.
   A static rule can say *the agent may open a pull request*. It cannot say *this run may write
   `src/auth/**`, because its node is ready and the Elaboration gate passed.*
3. **The decision queue is empty from both sides.** Agent Inbox lists LangGraph interrupts.
   Probe P3 found that Open SWE raises none (campaign §3.6). SpecUP's gates are Spec Kit `gate`
   steps: they prompt on a terminal or pause (Measured). They are not graph nodes, so they raise
   none either.
4. **There are two orchestrators.** `docs/dev/taskfile.md:175` rejects a second one: *"two
   orchestrators, two sources of truth about what runs when."* The runtime adds LangGraph beside
   the Spec Kit engine. Nothing decides which one owns a phase.

**How (Proposed).** A ninth ADR — *how governance reaches the runtime* — choosing among three
shapes:

| Shape | What it is | Honest claim | Cost |
|---|---|---|---|
| **A. CI-anchored** | The run is not governed inside. The agent opens a pull request. The base-branch evaluator (PR-05, PR-18) is the gate. Humans decide in review | *SpecUP governs what merges* | The M2 work, needed anyway |
| **B. Grant per run** | Before a run, a trusted host step runs `select_work.py` and `evaluate_gate.py`, then renders that run's write allowlist and Shield rules. Gate decisions become interrupts | *SpecUP governs what the agent may touch* | New: the renderer and the interrupt node |
| **C. Workflow as graph** | The phase workflows are rewritten as graph nodes | The same as B | Largest. Enforcement logic exists twice |

**Recommendation: A first, then B.** A is what the shape document's own item 7 asks for. B fits
what P2 found: a policy is fixed and hash-attested when the sandbox is created, so one policy
per run is the natural unit. C only if the Spec Kit engine cannot be used at all.

### 7.3 What the engine findings mean inside the runtime

| Finding | On a developer's machine | In the runtime |
|---|---|---|
| PR-01 | A confusing prompt, and an unrecorded override | If a gate state feeds a grant, a crash must deny. The release plan already says exit 2 denies. The override path must not be reachable by an agent |
| PR-02 | A bypass a reviewer could miss | Overlays sit outside both protected prefixes. OpenShell's `include_workdir` defaults to **true** (campaign §3.3), which makes the whole tree writable |
| PR-17 | A local file changes a verdict | The research's own disqualification, plus a layer it did not list |
| PR-03 | A hand-written record passes | The agent writes the tree the gate reads. Scored evidence must come from CI only |
| PR-18 | An edit nobody reviews | Every change is written by an agent. The change is the only unit to review |
| PR-06 | A slow command | A check per run or per tool call multiplies the cost |
| PR-04 | An install error | No egress in a sandbox. Dependencies must be in the image |

### 7.4 Runtime readiness items

*Status* says what the research holds today.

| Id | Item | From | Status |
|---|---|---|---|
| RT-01 | ADR 9 — how governance reaches the runtime | PR-20 | Missing |
| RT-02 | A write allowlist generated from the evaluator surface. `include_workdir: false`. `landlock.compatibility: hard_requirement`. The governed tree and its dependencies in the image | P2, PR-19 | Two prefixes named; no file |
| RT-03 | A minimum OpenShell build, pinned by commit. `p2.sh` kept as a permanent check | P2 | Stated; not built |
| RT-04 | A signing service SpecUP must write: one endpoint, a fixed namespace, a durable log, and a policy over what it signs. The policy refuses a commit that touches the evaluator surface | P4, PR-19 | Stated; the policy is open |
| RT-05 | Aegra refuses to start with no auth module, and does not bind `0.0.0.0` | P3: it fails open twice | Stated |
| RT-06 | A licence gate in CI over the resolved environment: fail on `langgraph-api`, `langgraph-runtime-inmem`, `langgraph-cli`; report `jwcrypto` | P1: *"satisfiable but not satisfied by default"* | Stated |
| RT-07 | An intake rule: which events, from whom, start a run. Issue and comment text is untrusted input | Shape §4, step 1 | *"Not specified anywhere"* |
| RT-08 | One threat model. The release plan calls the sandbox *"not a security boundary against a hostile model"* (§9). Stack §13 plans around an agent that games its reward. Input injected through repository content sits between them | Release plan, stack §13.6 | Inconsistent. *Untrusted* appears in neither research document |
| RT-09 | One decision surface, with each decision signed and bound to an approval | Stack §12.3, answers 1, 2, 4 | Open; depends on RT-01 |
| RT-10 | A number for every bound: interrupt lifetime, run timeout, sandbox lifetime, provider spend, index staleness | Shape §10, item 8 | Listed; all unbounded |
| RT-11 | The second bundle at Python `>=3.14`, the engine below it. Single-bundle assumptions removed | Release plan §1, P1 | Decided; `tests/test_workflows.py:27-63` and both build tools still assume one bundle |
| RT-12 | Backup and restore for PostgreSQL. It holds pending human decisions | Shape §7 | Noted |

### 7.5 Order — PR-15

**Already decided (Read).** The core stays Open-SWE-free, and the runtime ships as a separate
optional bundle (`release-plan-0.1.2.md:60-67`).

**Not decided.** The order. `WBS-1.1.3` — iteration 0.1.3 — holds the runtime research and the
`RISK-0003` mitigation, and has no place for engine hardening.

**Recommendation — the owner's decision.**

1. **M1** — the engine P0 findings.
2. **M2** — the outside evaluator: CI, change checks, the surface list, SARIF and the Action.
   **This is shape A. It is the runtime's first increment, and it needs none of the eleven
   processes.** Every adopter gets it, with any agent.
3. **R0** — ADR 9 with the eight planned ADRs, and probes P6 to P8.
4. **R1** — a runtime preview, behind the criteria in §9.

**Why.** An engine verdict that can be crashed into an override, overlaid away or emptied
undermines every guarantee the runtime builds on it. Changing WBS levels 1 to 3 goes through
change control (`.specify/wbs/wbs.yaml:26`).

**Measure before claiming.** Governance overhead has one data point: the author, on SpecUP
itself. Run one pilot with another team, with a falsifier written first, as `docs/implement/`
already does.

---

## 8. How this work gets governed

The root `AGENTS.md` requires the chain *Requirement → WBS node → Code → Test → Evidence →
Traceability update*, and forbids inventing a requirement.

**This plan registers nothing.** The owner accepts or rejects the text below.

### What is already registered (Read)

| Finding | Registered artifact | Relation |
|---|---|---|
| PR-01 | `NON-FR-CORE-0002` | A defect against it |
| PR-06 | `NON-FR-CORE-0001` — *"one graph"* | Six loads conflict with its wording |
| PR-16 | `NON-FR-DOCS-0001`, `RISK-0002` | The named comparison holds; the rest drifted |
| PR-13 | The project config's note on the verdict shape | An admitted gap |
| PR-03 | `REQ-GATE-0001` — *"evidence-producing"* | A gap inside it |
| PR-14 | `RISK-0001` | Unchanged |
| PR-02, PR-17, PR-18, PR-19, PR-04, PR-05, PR-07 | — | Nothing registered |

### Candidate requirement text — not registered

Written to `.specify/governance/language-rules.md`: one requirement per statement, and each one
testable.

| For | Candidate |
|---|---|
| PR-02 | A gate must fail when an installed workflow no longer stops on a failed gate. |
| PR-17 | A gate that has no conditions must fail. |
| PR-17 | A machine-local file must not change a threshold, a perimeter, or a gate condition. |
| PR-03 | A gate must reject evidence that does not name the commit it tested. |
| PR-03 | A gate must reject evidence for a commit that is not current for the perimeter. |
| PR-18 | A change that weakens a threshold, a perimeter, or a gate condition must be reported before it merges. |
| PR-18 | An approval that the author of a change adds must not approve that change. |
| PR-05 | A machine that the author does not control must evaluate each change to the main branch. |
| PR-05 | The evaluator for a change must come from the branch that the change targets. |
| PR-04 | The validators must run on a supported Python without a change to the system interpreter. |
| PR-06 | A gate evaluation must load the graph one time. |
| PR-07 | Continuous integration must run the lowest and the highest Spec Kit version in the declared range. |
| PR-08 | An unknown configuration key must cause a failure. |

### Candidate risks — not registered, and not estimated

The register's header warns against a probability *"chosen after looking at the threshold."*
These are titles only. The estimates are the owner's.

- A file that the governed party can write can remove, empty or misinform a gate.
- Spec Kit changes faster than SpecUP tests against it.
- The way governance reaches the runtime is undecided.

### Standing rules for every step

- A new module under `extensions/openup/scripts/python/` needs an `implements` edge, or
  `TRC-007` falls.
- A new script must be declared in `extension.yml`, or `tests/test_extension_manifest.py` fails.
- A new check id goes into `using-specup.md` §6 in the same change (`NON-FR-DOCS-0001`).
- New check prefixes must not match an artifact prefix. `WFL-`, `CFG-`, `CHG-`, `EVD-` and
  `ART-` were checked against the `CTX-002` pattern (`validate_context.py:36-39`) and are safe.
  `EVD-` is not `EVID-`.
- Counts ripple. Regenerate with `derive_edges.py --write`, then `render_views.py --write`.
- A change to a workflow `run:` string or a manifest changes a catalog digest and needs a
  version bump.
- After each step the self-audit reports exactly its two reasons, until a change resolves one
  on purpose and says so.

---

## 9. Sequencing and exit criteria

| Milestone | Contents | Why this order | Gate to the next |
|---|---|---|---|
| **M1 — Verdicts you can trust** | PR-01, PR-02, PR-17, PR-03 (schema, freshness), PR-08 (schemas), PR-13 (envelope, atomic writes) | Each P0 makes a verdict wrong today. No new dependency | Property test green; the four engine scenarios in the appendix are tests; `{"total": 1}` fails |
| **M2 — An evaluator outside the author's reach** | PR-19, PR-05, PR-18, PR-12, PR-04, PR-06, PR-07, PR-09, PR-10, PR-16, PR-11 (start) | The surface list feeds CI and the change checks. PR-04 and PR-07 both change workflow digests, so they land together | CI required on `main`; a threshold-only pull request fails; the quick start passes on clean images |
| **M3 — Adoptable** | PR-03 (attestation), PR-11, PR-14, PR-16 (site), the pilot | Builds on CI and the verdict schema | Engine 1.0 criteria |
| **R0 — Runtime decisions** | RT-01 and the eight ADRs; probes P6–P8 | The campaign already plans these. ADR 9 is new | Each ADR at `REVIEW` or better, with *Revisit when* |
| **R1 — Runtime preview** | RT-02 to RT-12 | Needs M2 and R0 | Runtime preview criteria |

**Dependencies.** PR-05 and PR-18 need PR-19's list. PR-03's attestation needs PR-05. PR-12
needs PR-13's schema. Every RT item needs M2.

**In parallel.** Within M1: PR-01, PR-02 and PR-17 touch different files. PR-06 is independent.

### Engine 1.0 — exit criteria

1. No generated input makes a CLI emit a traceback, or exit 1 with no FAIL check.
2. A crashed gate leaves an ERROR record. An override that cannot be recorded stops the run.
3. An overlay or an edit that removes gate enforcement makes the gate fail.
4. A gate with no conditions fails. No machine-local file can set a governance key.
5. Scored evidence is schema-valid and current for its commit, and is attested above the
   configured phase.
6. On a pull request, CI evaluates with the base branch's evaluator, and reports every change
   that weakens the governance state.
7. The quick start passes verbatim in CI on current Debian, Ubuntu and macOS images.
8. CI covers the declared Spec Kit range, with a nightly canary.
9. Every release is immutable and attested, has an SBOM, and reproduces from two builds.
10. Gate evaluation meets a measured budget and loads the graph once.
11. `SECURITY.md` and private reporting are live.
12. A second person can review and approve (`RISK-0001`).

### Runtime preview — exit criteria

1. ADR 9 is accepted. The claim the product makes matches the shape it chose.
2. The sandbox write allowlist is generated from the evaluator surface. `p2.sh` passes on the
   pinned build.
3. No change written by an agent merges without the CI evaluator. A FAIL-class change needs an
   approval the agent's key cannot give.
4. The signing service refuses a commit that touches the surface, and logs every signature.
5. The control plane refuses to start without authentication.
6. The resolved environment holds no Elastic-licensed package, and a CI check proves it.
7. Every bound in RT-10 has a number.
8. One threat model and one intake rule are written down.

---

## 10. Sources

**Spec Kit**
- Releases: https://github.com/github/spec-kit/releases
- Changelog: https://github.com/github/spec-kit/blob/main/CHANGELOG.md
- Strict shell execution: https://github.com/github/spec-kit/pull/5181
- Overlays and slots: https://github.github.io/spec-kit/workflows/overlays.html
- Custom workflow steps: https://github.github.io/spec-kit/workflow-steps/developing.html

**Python platform**
- Externally managed environments:
  https://packaging.python.org/en/latest/specifications/externally-managed-environments/
- Python 3.10 end of life: https://peps.python.org/pep-0619/
- uv scripts and locking: https://docs.astral.sh/uv/guides/scripts/

**CI and supply chain** — read for revision 2
- CVE-2025-30066, `tj-actions/changed-files`: https://github.com/advisories/ghsa-mrrh-fwg8-r2c3
- GitHub Actions secure use reference:
  https://docs.github.com/en/actions/reference/security/secure-use
- Securely using `pull_request_target`:
  https://docs.github.com/en/actions/reference/security/securely-using-pull_request_target
- Preventing pwn requests:
  https://securitylab.github.com/resources/github-actions-preventing-pwn-requests/
- Artifact attestations:
  https://docs.github.com/en/actions/how-tos/secure-your-work/use-artifact-attestations/use-artifact-attestations
- `gh attestation verify`: https://cli.github.com/manual/gh_attestation_verify
- Immutable releases:
  https://docs.github.com/en/code-security/concepts/supply-chain-security/immutable-releases

**Evidence**
- in-toto Test Result predicate:
  https://github.com/in-toto/attestation/blob/main/spec/predicates/test-result.md
- in-toto/attestation#639: https://github.com/in-toto/attestation/issues/639

**Regulation**
- CRA reporting obligations: https://digital-strategy.ec.europa.eu/en/policies/cra-reporting
- CRA overview: https://digital-strategy.ec.europa.eu/en/policies/cyber-resilience-act

**Inside this repository** — read for revision 2
- `docs/research/specup-agent-stack.md`, `docs/research/specup-agent-shape.md`
- `docs/implement/test-specup-agent-shape-assumptions.md`
- `docs/runbooks/release-plan-0.1.2.md`, `docs/runbooks/publishing-to-spec-kit.md`
- `docs/guide/using-specup.md`, `docs/guide/README.md`, `docs/dev/taskfile.md`
- `.specify/traceability/requirements.yaml`, `.specify/risks/risk-register.yaml`,
  `.specify/wbs/wbs.yaml`, `.specify/extensions/openup/openup-config.yml`

**Not fetched** — named from general knowledge, so re-read before citing: OpenSSF Scorecard,
Sigstore `gitsign`, SARIF upload to code scanning. Whether a hosted CI runner can run the pinned
OpenShell build was not checked.

---

## Appendix — the engine reproduction

Nothing here is in the repository. It ran under `/tmp` and was deleted. It is small enough to
repeat, and it is nearly the *Done when* test for PR-01 and PR-02.

1. **The stand-in workflow.** A directory `openup-mini/` with one `workflow.yml`: the workflow
   metadata; the block from `workflows/openup-inception/workflow.yml:98-135` with the gate id set
   to `GATE-LIFECYCLE_ARCHITECTURE`; and one last step, `type: shell`, `run: "echo ADVANCED"`.
2. **A project per scenario.**

   ```bash
   specify init --here --integration claude --ignore-agent-tools
   cp -r <repo>/tests/fixtures/good/. .
   # install the extension, and keep the fixture's own config
   cp .specify/extensions/openup/openup-config.yml /tmp/keep.yml
   rm -rf .specify/extensions/openup
   cp -r <repo>/extensions/openup .specify/extensions/openup
   cp /tmp/keep.yml .specify/extensions/openup/openup-config.yml
   specify workflow add <path>/openup-mini
   ```
3. **The four scenarios.**

   | | Change | Then | Observed |
   |---|---|---|---|
   | A | none | `specify workflow run openup-mini` | `completed`; the last step ran |
   | B | empty the `mitigation` of each risk at or above 0.40 | run | `paused` at `gate-failed`; process exit 0 |
   | C | as B, then `specify workflow overlay add` the overlay in PR-02 | run | `completed`; verdict file FAIL |
   | D | plant a `PASS` verdict file; append `traceability: [unclosed` to the config | run, then resume and answer `override` | `paused`; then `completed`; 0 override records; verdict file unchanged |
4. **Answering the gate in D.** The engine prompts only on a terminal:

   ```bash
   printf 'override\n' | script -qec "specify workflow resume <run_id>" /dev/null
   ```

Per-step exit codes and output sizes come from
`.specify/workflows/runs/<run_id>/state.json`.

---

## What checks any of this

**Nothing does.** This plan is a set of readings and proposals.

- **It was wrong ten times in its first version**, written the same day by the same author. §0
  lists the ten. Expect revision 2 to hold errors of the same kind. The markers show where to
  look: a *Read* claim is one reading, and a *Proposed* design is untested.
- **The engine results are from a stand-in workflow**, not from one of the four shipped
  workflows. The gate block is a copy. The agent steps around it were not exercised.
- **Every measurement is one host and one Spec Kit version**: 1.0.6, with system Python 3.14.4
  running the shell steps. The overlay and exit-code behaviour were not checked on 1.4.8.
- **The PR-06 figures were not re-run.** The generator behind them was a throwaway script.
- **PR-20 rests on searches for exact terms.** A document can describe a join without using any
  of them. The research was read as well as searched, and no such description was found — which
  is a weaker statement than *there is none*.
- **Sourced claims were read on 2026-12-07.** Spec Kit ships several releases a week.
- **Each proposal names its *Done when*.** Until that holds, the item is open, whatever a later
  document says.
