# SpecUP 0.1.3

> **Not released.** This text is complete for the changes on the branch. Remove this note when the
> release is published.

0.1.2 could report a pass that nobody earned: a workflow went on after a gate that had crashed, an
empty gate passed, and any file with the right key was evidence. This release closes those cases. It
also gives you a check on what a change does, and an install that works on a current system.

## Upgrade from 0.1.2

Do these steps in this order. Commit your work first, and finish or stop each workflow run that is
paused. `specify workflow resume` uses the workflow that the run started with, so a run from 0.1.2 can
still pass a gate that gave no verdict, and no check reads that copy. Start it again after the update.

1. **Install [`uv`](https://docs.astral.sh/uv/getting-started/installation/) 0.5.25 or later.**
2. **Update the bundle in place.**

   ```bash
   specify bundle update specup
   ```

   Do not use `specify bundle remove specup` and then `install`, which the 0.1.2 notes gave. That
   route replaces `.specify/extensions/openup/openup-config.yml` with the defaults, and it does not
   say so: a threshold you set to `0.33` is `0.40` again. If you used it, get your file back with
   `git checkout -- .specify/extensions/openup/openup-config.yml`.
3. **Add `- enforcement_intact` to `conditions` of each of your four gates.** Your list replaces the
   shipped one, so the update does not add the condition.
4. **Change the old command in your own files.** The update does not edit a file that you wrote.

   ```bash
   git grep -lz 'python3 .specify/extensions/openup/scripts/python/' -- ':!.specify/extensions' |
     xargs -0 perl -pi -e 's{python3 \.specify/extensions/openup/scripts/python/}{sh .specify/extensions/openup/run.sh }g'
   ```
5. **Write the generated documents again, and read the audit.**

   ```bash
   sh .specify/extensions/openup/run.sh render_views.py --write
   sh .specify/extensions/openup/run.sh audit.py
   ```

A project that was green can be red after this. The sections below say why, for each check.

## Install and workflows

**The 0.1.2 workflows can pass a gate that gave no verdict. Step 2 replaces them.**
They stop a run only on exit code `2`. When the gate command timed out, was killed, or was not
found, the exit code was another number, and the run went on to `advance-phase`. The 0.1.3
workflows stop on every code except `0` and `1`. Until you have them, `WFL-003` fails each gate that
has the condition `enforcement_intact`, and names the workflow file.

**`WFL-003` compares the two conditions whole.** Before 0.1.3 it searched for a part of the text, so
`exit_code == 10` and `exit_code == 1 and false` also passed.

**The validators need [`uv`](https://docs.astral.sh/uv/getting-started/installation/) 0.5.25 or
later, and no `pip install`.** Every command is now
`sh .specify/extensions/openup/run.sh <script>.py`. The launcher gives the script the packages that
`uv.lock` names. It does not change the system Python, and it makes no virtual environment in the
project. The first run needs the network. The old command still works when its Python has the
packages.

**`requirements.txt` is gone.** `pyproject.toml` and `uv.lock` in the extension replace it.

**The lowest Python is 3.11.** Python 3.10 had its end of life in October 2026. `uv` gets a Python
when the machine has none in the range.

**The lowest Spec Kit is 1.0.6.** The manifests declared `>=1.0.0`, and nothing older than 1.0.6 was
ever tested. CI now runs the suite on the lowest and the highest version in the range.

**A workflow stops when it cannot record an override.** The record now holds the verdict that the gate
step wrote, the run and the time.

**An overlay cannot remove the enforcement in silence.** `validate_workflows.py` is new, with
`WFL-001` to `WFL-004`. The gate condition `enforcement_intact` runs it.

**Every command takes `--version`, and writes each file whole or not at all.**

## Exit codes and configuration

**Every run that cannot be evaluated exits `2`.** Some failures, such as a configuration that is not
valid YAML, ended with exit `1` before 0.1.3, and a workflow then offered `override`. Such a run also
replaces the `--out` file with an ERROR record.

**An unknown configuration key stops every command, with exit `2` and the id `CFG-001`.** A misspelt
threshold used to be one that nothing read. The message lists the keys that are allowed there.

**`openup-config.local.yml` is not read.** It could empty a gate on one machine with no change to a
tracked file. Move the values that you need into `openup-config.yml`.

**A gate with no conditions fails `GATE-000`.** Before 0.1.3 it passed.

## Evidence and the registry

**A gate rejects evidence that names no commit, or names one that is not current.** The three records
under `.specify/evidence/` need the envelope in `evidence.schema.json`. `EVD-000` checks the shape and
`EVD-001` the commit. `acceptance-results.json` also needs `total`, `passed` and `failed`, and
`security-validation.json` needs `critical_findings`. A missing count used to read as zero.

**Each registry entry must conform to `artifact.schema.json`.** `ART-000` is new, and it gives the id
of each entry that does not.

**Every JSON verdict states its origin:** the commit, whether the tree was dirty, the configuration
files and their digest, the SpecUP version and the time.

**Git 2.32 or later is necessary.** Every git command ignores the user and system settings of git.

## Approvals

**Only SSH signatures witness an approval.** Before 0.1.3, git checked an OpenPGP signature
against the keyring of the machine that ran the check, and not against `allowed-signers`. So any
key in that keyring could witness an approval, even with an empty `allowed-signers`. `APV-002`
now refuses an OpenPGP or an X.509 signature, and names the format. If an approval cites such a
commit, it fails `APV-002`. To witness it again, sign a new approval commit with an SSH key that
`allowed-signers` lists, and cite that commit.

**The comments in your `allowed-signers` are wrong, and the upgrade does not change them.** The
installer does not overwrite a file that exists, so a project from 0.1.2 or earlier keeps two
false comments: that a wrong principal "fails closed", and that a keyring can replace this file.
Copy the comment block from `.specify/extensions/openup/templates/allowed-signers-template.txt`
into `.specify/governance/allowed-signers`. Keep your key lines.

**`APV-002` checks each line of `allowed-signers`, also when no approval declares a commit.** A
line fails, and verifies no signature, when:

- its key type is not `ssh-ed25519`, `sk-ssh-ed25519@openssh.com`, `ecdsa-sha2-nistp256`,
  `ecdsa-sha2-nistp384`, `ecdsa-sha2-nistp521`, `sk-ecdsa-sha2-nistp256@openssh.com` or
  `ssh-rsa`. OpenSSH 10 does not read `ssh-dss`;
- a `valid-after` or `valid-before` time is not `YYYYMMDD[HHMM[SS]]` followed by `Z`.
  ssh-keygen reads a time without `Z` in the time zone of the machine;
- it holds a character that is not printable ASCII. A line that looks like a comment can be a
  key to ssh-keygen;
- an option value is not in double quotes, or the line is not
  `<principals> [<options>] <keytype> <key> [<comment>]`;
- the key is not of the type that the line names.

**`APV-005` needs a verified signature.** Before 0.1.3, an approval at the witness floor counted
as witnessed when its commit existed, signed or not.

**A witness floor that is not a governance state fails `APV-005`.** Before 0.1.3, a value such
as `review` or `BASELINE` made `APV-005` check no approval and pass.

## New: what a change does

`validate_change.py --base <target commit>` compares a change with its target, with seven checks,
`CHG-001` to `CHG-007`. One of them fails. `CHG-003` refuses an approval in the change that writes
the content it approves, and it refuses an edit of content that keeps its old approval. So a new
risk is registered in one change and accepted in the next, and a requirement is written in one and
approved in the next. The other six are warnings, for a person to read before the merge.

The `approved_endpoints_hash` of an edge is part of its approval, so a change that rewrites an
endpoint and refreshes the hash fails too. `CHG-002` names each configuration key that a change
edits, and says whether the new value is weaker or stricter.

`evaluation_tree.py` and `evaluator-surface.yml` are new too. They let a pipeline judge a change with
the evaluator of the branch that the change targets. The guide gives the commands in §7.

No gate and no audit calls these. An existing project sees nothing until it adds the command to its
own pipeline.

## Gates and stores

**A store path must be inside the project.** The run ends with exit `2` when `wbs.store`,
`risk.store`, `artifacts.stores`, `traceability.stores` or `gherkin.features_glob` is absolute or
holds `..`. Before 0.1.3 such a path was read, and no review of the project showed an edit to it.
Change such a path before the upgrade or in the same change. After it, the target itself cannot be
read, so the change that repairs the path ends with exit `2` too.

**`TRC-009` counts an approval only for the content it was given for.** Before 0.1.3 it read only the
label, so an edge whose endpoint changed after the approval still met `baseline_min_provenance:
approved`. Read the content again and run `approve_edge.py`.

**The `evidence` of a WBS node is not part of what an approval covers.** The Definition of Done needs it
on a node that is done, so the last step of a task would otherwise make its approvals void. An approval
that you gave before 0.1.3 to an edge of a node with the key `evidence`, also with an empty list, is void
once. So is an approval of an edge to an id that the registry also holds as a WBS node or a risk. Approve
such an edge again.

**`all_gates_passed` gives each violation of the other gates.** Before 0.1.3 it gave one line,
`<gate>: FAIL`, for any number of them. `wbs_valid`, `traceability_final`, `definition_of_done_met` and
`wbs_levels_1_to_3_valid` also give each violation, with the id of its check. Before 0.1.3 they gave a
count, or the first few.

**`no_open_critical_risks` and `no_open_high_risks` name each open risk.** Before 0.1.3 they gave
one line with a count. A script that reads that line must be updated.

**`traceability_final` always reports the share of edges that can be checked.** Before 0.1.3 it was
silent about that share while another traceability check failed. The verdict does not change.

**`derive_edges.py --write` and `render_views.py --write` obey `--json` and `--out`.** They write,
and then they give the verdict on what they wrote. Before 0.1.3 they printed text and left the
`--out` file as it was.

## What ships

| Component | Version | Changed |
|---|---|---|
| `openup` extension | 0.1.3 | `run.sh` and `uv.lock` in place of `requirements.txt`; `validate_workflows.py`, `validate_evidence.py`, `validate_change.py`, `evaluation_tree.py` and `record_override.py` are new |
| `openup-governance` preset | 0.1.3 | the command that its guidance gives |
| `specup` bundle | 0.1.3 | pins the above and the four workflows |
| the four `openup-*` workflows | 0.1.3 | stop on every exit code that is not a verdict; record an override from the verdict |

**83 named checks plus `GATE-000`**, up from 69. The new ones are `WFL-001` to `WFL-004`, `EVD-000` and
`EVD-001`, `CHG-001` to `CHG-007`, and `ART-000`. No check was removed and none has a new number. A test
now compares the manual with the code.

## What this release does not do

- **SpecUP's own audit still fails**, on `acceptance_scenarios_passing` only. There is no acceptance
  evidence, and nobody wrote the file by hand to change that.
- **No approval in this repository is witnessed.** There is one maintainer, and `allowed-signers` holds
  no key.
- **The upgrade was tested on Spec Kit 1.0.6, from the published 0.1.2 to the 0.1.3 archives.** It was not
  tested on a newer Spec Kit, which refuses a local catalog without HTTPS.
- A known limit has its own place in [§13 of the guide](../guide/using-specup.md#13-what-specup-does-not-do).
