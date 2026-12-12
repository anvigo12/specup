# Work Breakdown — SpecUP

> **Answers** — what work exists, which iteration it sits in, and where to look for the one
> node you need.
>
> **Does not answer** — whether a node is done. That is computed by `validate_done.py` from
> the graph, not read from the `status` field. A node says `done`; the validator decides.
>
> **Filled in badly when** — it duplicates `wbs.yaml`. This is a map; the store is the store.
>
> **Checked by** — `CTX-002` fails an id here that resolves to nothing. **Nothing checks what
> this map omits.**
>
> **Authority** — the maintainer. Structure at levels 1 to 3 goes through `change-control.md`.

## Purpose

SpecUP's own plan. Thirty-one nodes, one phase, five iterations, every leaf terminating at
level 4 with a recorded reason.

## Shape

```
WBS-1                 SpecUP                                   L1  in-progress
└── WBS-1.1           Construction                             L2  in-progress
    ├── WBS-1.1.1     ITER-C-01 — 0.1.1                        L3  done
    │   └── WBS-1.1.1.1   released                             L4  done
    ├── WBS-1.1.2     ITER-C-02 — 0.1.2                        L3  in-progress
    │   ├── WBS-1.1.2.1   human approval, made mechanical      L4  done
    │   ├── WBS-1.1.2.2   the docstring contract               L4  done
    │   ├── WBS-1.1.2.3   templates that explain themselves    L4  done
    │   ├── WBS-1.1.2.4   the worked example                   L4  done
    │   ├── WBS-1.1.2.5   SpecUP governs itself                L4  in-progress
    │   ├── WBS-1.1.2.6   documentation sweep and release      L4  in-progress
    │   └── WBS-1.1.2.7   relicense to BUSL-1.1                L4  done
    ├── WBS-1.1.3     ITER-C-03 — the agent runtime            L3  planned
    │   └── WBS-1.1.3.1   make the test suite derivable        L4  planned
    ├── WBS-1.1.4     ITER-C-04 — verdicts you can trust       L3  in-progress
    │   ├── WBS-1.1.4.1   every unevaluated run exits 2        L4  in-progress
    │   ├── WBS-1.1.4.2   workflow enforcement is checked      L4  in-progress
    │   ├── WBS-1.1.4.3   an empty gate and a local file       L4  in-progress
    │   ├── WBS-1.1.4.4   evidence and verdicts name a commit  L4  in-progress
    │   ├── WBS-1.1.4.5   schemas refuse a key and an entry    L4  in-progress
    │   ├── WBS-1.1.4.6   whole writes, and --version          L4  in-progress
    │   └── WBS-1.1.4.7   one graph per gate and audit         L4  in-progress
    └── WBS-1.1.5     ITER-C-05 — an evaluator out of reach    L3  in-progress
        ├── WBS-1.1.5.1   the perimeter listed by git          L4  in-progress
        ├── WBS-1.1.5.2   the paths that decide a verdict      L4  in-progress
        ├── WBS-1.1.5.3   evaluate a change in CI              L4  in-progress
        ├── WBS-1.1.5.4   only SSH signatures witness          L4  in-progress
        ├── WBS-1.1.5.5   report what a change does            L4  in-progress
        ├── WBS-1.1.5.6   compare the manual with the code     L4  in-progress
        ├── WBS-1.1.5.7   locked packages, and no silent pass  L4  in-progress
        └── WBS-1.1.5.8   both ends of the Spec Kit range      L4  in-progress
```

## Two things a reader should not have to discover

**No node reaches level 7, and that is declared rather than omitted.** `depth_policy` is
`semantic`, so a leaf above level 7 must carry a `terminal_reason`, and all twenty-four do.
`specup.md` §18 read literally wants every leaf at level 7; §65 says not to write seven levels
of narrative. Decomposing "write one validator" into a task tree would produce six levels of
restatement, and the reason is on the node rather than in a commit message.

**The runtime iteration is deliberately almost empty.** Its main content is a runtime whose intent is in a
plan file and in no registered requirement. A node for work whose requirement does not exist
puts the plan ahead of the decision, which is the order `specup.md` §39 exists to prevent. The
one node there mitigates `RISK-0003`, which is live now.

**ITER-C-04 is named for its scope and not for a version.** It holds the work that makes a
verdict one a person can rely on. Its first release is 0.1.3, which also carries ITER-C-05.
`WBS-1.1.3` stays the runtime iteration, and its release is not decided.

## Where to look

| Question | File |
|---|---|
| What is the plan | `.specify/wbs/wbs.yaml` |
| What does it look like | `.specify/wbs/wbs.md` — generated, never edit |
| Is a `done` claim true | `python3 extensions/openup/scripts/python/validate_done.py` |
| What is ready to start | `python3 extensions/openup/scripts/python/select_work.py` |
