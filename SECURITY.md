# Security policy

## Supported versions

Only the latest release gets a security fix. There is no fix for an earlier version: upgrade to the
latest release.

## Report a vulnerability

Use GitHub private vulnerability reporting: open the **Security** tab of this repository and select
**Report a vulnerability**. Only the maintainer can read the report.

Do not open a public issue, and do not open a pull request that shows the problem.

Include:

- the SpecUP version, which every script prints with `--version`;
- the command, or the workflow, and the smallest project that shows the problem;
- what you expected, and what occurred.

One person maintains SpecUP, so there is no fixed response time. The answer comes in the same
private report.

## What is a vulnerability here

SpecUP gives a verdict, and a person relies on it. So these are vulnerabilities:

- a project that a gate must refuse and does not refuse;
- a file of a change that decides how that change is evaluated, when
  [`evaluator-surface.yml`](extensions/openup/evaluator-surface.yml) says that the file is protected;
- an approval that counts as witnessed with no signature from a key in `allowed-signers`;
- a validator that runs a command which the governed project chose, or a change that makes one read
  a store outside the project;
- a published archive whose digest is not the one in `catalog/`.

These are known limits, and not vulnerabilities. The
[operating manual](docs/guide/using-specup.md#13-what-specup-does-not-do) lists them:

- a person with write access to a project can edit its gates, its workflows and its evidence;
- one person can write an approval and merge it.

An error in a sentence or in a count is an ordinary issue.

## After a report

[`docs/runbooks/security-advisory.md`](docs/runbooks/security-advisory.md) has the steps that the
maintainer does. A fix is a new release with a GitHub security advisory. The advisory names the
person who reported the problem, if that person agrees.
