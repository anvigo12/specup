# Publish a security fix

Use this procedure when a report comes in through GitHub private vulnerability reporting, or when you
find a vulnerability yourself. [`SECURITY.md`](../../SECURITY.md) tells a reporter what to expect.

1. **Read the report and reproduce it.** Use a copy of `tests/fixtures/good` in an empty directory.
   Do not run a file from the report before you read it.
2. **Decide.** If it is not a vulnerability, tell the reporter why, and ask for a public issue. If
   it is one, accept the report. GitHub then keeps it as a draft advisory.
3. **Fix it in private.** Open the temporary private fork from the draft advisory. GitHub runs no
   workflow in that fork, so run `task test:both` on your machine. Write a test that fails without
   the fix.
4. **Find the versions.** The affected range starts at the first release that has the fault. Only
   the next release is fixed.
5. **Release.** Merge the fix, and do the steps in
   [`publishing-to-spec-kit.md`](publishing-to-spec-kit.md) immediately after. The merge makes the
   fault public, so do not leave time between the two.
6. **Publish the advisory.** Name the fixed version, what a person must do, and how to find out
   whether a project is affected. Ask GitHub for a CVE if people outside this project use an
   affected version. Name the reporter if that person agrees.
7. **Put it in the release notes**, with a link to the advisory.

A key or a password in the repository is not this procedure. Cancel it where it was made, first.

The European Cyber Resilience Act sets reporting times for a manufacturer. Whether it applies to
SpecUP is a legal question that the maintainer must ask, and this procedure does not answer it.
