# SpecUP 0.1.3 — draft

> **Draft.** This file is written as the changes land. It is not complete, and 0.1.3 is not
> released. The section below is the part that changes what an existing project sees, and it
> must be in the notes when 0.1.3 is published.

## Upgrading from 0.1.2: install and workflows

**Install the four workflows again. The 0.1.2 workflows can pass a gate that gave no verdict.**
They stop a run only on exit code `2`. When the gate command timed out, was killed, or was not
found, the exit code was another number, and the run went on to `advance-phase`. The 0.1.3
workflows stop on every code except `0` and `1`. Until you install them, `WFL-003` fails each gate
and names the workflow file.

**`WFL-003` compares the two conditions whole.** Before 0.1.3 it searched for a part of the text, so
`exit_code == 10` and `exit_code == 1 and false` also passed.

**The validators need [`uv`](https://docs.astral.sh/uv/getting-started/installation/) 0.4.30 or
later, and no `pip install`.** Every command is now
`sh .specify/extensions/openup/run.sh <script>.py`. The launcher gives the script the packages that
`uv.lock` names. It does not change the system Python, and it makes no virtual environment in the
project. The first run needs the network. Change `python3 .specify/extensions/openup/scripts/python/`
in your own pipelines, skills and `AGENTS.md` files: `init_openup.py` does not edit a file that
exists. The old command still works when its Python has the packages.

**`requirements.txt` is gone.** `pyproject.toml` and `uv.lock` in the extension replace it.

**The lowest Python is 3.11.** Python 3.10 had its end of life in October 2026. `uv` gets a Python
when the machine has none in the range.

**The lowest Spec Kit is 1.0.6.** The manifests declared `>=1.0.0`, and nothing older than 1.0.6 was
ever tested. CI now runs the suite on the lowest and the highest version in the range.

## Upgrading from 0.1.2: approvals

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

No gate and no audit calls it. An existing project sees nothing until it adds the command to its
own pipeline.

## Upgrading from 0.1.2: gates and stores

**A store path must be inside the project.** The run ends with exit `2` when `wbs.store`,
`risk.store`, `artifacts.stores`, `traceability.stores` or `gherkin.features_glob` is absolute or
holds `..`. Before 0.1.3 such a path was read, and no review of the project showed an edit to it.
Change such a path before the upgrade or in the same change. After it, the target itself cannot be
read, so the change that repairs the path ends with exit `2` too.

**`TRC-009` counts an approval only for the content it was given for.** Before 0.1.3 it read only the
label, so an edge whose endpoint changed after the approval still met `baseline_min_provenance:
approved`. Read the content again and run `approve_edge.py`.

**`all_gates_passed` gives each violation of the other gates.** Before 0.1.3 it gave one line,
`<gate>: FAIL`, for any number of them.

**`no_open_critical_risks` and `no_open_high_risks` name each open risk.** Before 0.1.3 they gave
one line with a count. A script that reads that line must be updated.

**`traceability_final` always reports the share of edges that can be checked.** Before 0.1.3 it was
silent about that share while another traceability check failed. The verdict does not change.

**`derive_edges.py --write` and `render_views.py --write` obey `--json` and `--out`.** They write,
and then they give the verdict on what they wrote. Before 0.1.3 they printed text and left the
`--out` file as it was.
