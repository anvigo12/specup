# SpecUP 0.1.3 — draft

> **Draft.** This file is written as the changes land. It is not complete, and 0.1.3 is not
> released. The section below is the part that changes what an existing project sees, and it
> must be in the notes when 0.1.3 is published.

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
