"""Approvals bind a human, or they are only a name.

`README.md` carried this as a stated limitation until 0.1.2: an agent could run
`approve_edge.py --by product-owner` exactly as a person could, so `approved` meant "someone
took accountability under this name". `validate_approvals.py` closes it by verifying the one
thing the README named as a real anchor — a signed commit, checked against a trust root the
project keeps in version control.

The signature tests here build a real git repository and make a real signature. A mocked
`git verify-commit` would assert that the mock was called, which is the check-that-cannot-fail
this project exists to reject.
"""

from __future__ import annotations

import os
import pathlib
import shutil
import subprocess

import pytest

from conftest import assert_fails, failing


# -- the matrix ------------------------------------------------------------------------


def test_the_good_fixture_passes(project):
    """The fixture names its approvers and its approvals resolve to them."""
    verdict = project.run("validate_approvals")
    assert verdict.status == "PASS", f"failing: {sorted(failing(verdict))}"


def test_a_blank_approval_matrix_fails(project):
    """The shipped template blank, which is the state every new project starts in.

    The template says why this matters in its own words: "If nobody is named here, anyone can
    override anything and the gate is decorative." APV-000 is that sentence, checked.
    """
    matrix = project.root / ".specify/governance/approval-matrix.md"
    matrix.write_text(
        matrix.read_text()
        .replace("| product-owner |", "| |")
        .replace("| architect |", "| |")
        .replace("| security-team |", "| |")
        .replace("| release-owner |", "| |")
        .replace("| iteration-owner |", "| |")
        .replace("| qa-lead |", "| |")
        .replace("| backend-lead |", "| |")
    )
    assert_fails(project.run("validate_approvals"), "APV-000")


def test_a_risk_acceptance_is_an_approval_and_is_checked_like_one(project):
    """Accepting a live risk is a §59 decision, and it is the one written somewhere else.

    An artifact keeps approvals under `approvals`, an edge under `approval`, and a risk under
    `acceptance_approval` — which every APV check looked past until SpecUP governed itself and
    accepted a risk of its own. The gap was invisible because the fixture had no accepted risk
    to reveal it, so this test adds one: the approval must be counted, and approving under a
    name the matrix does not record must fail exactly as it does anywhere else.
    """
    project.risk("RISK-0007")(lambda r: r.update(
        status="accepted",
        acceptance_approval={"by": "product-owner", "at": "2026-09-10T09:00:00Z"},
    ))
    verdict = project.run("validate_approvals")
    assert verdict.status == "PASS", f"failing: {sorted(failing(verdict))}"
    assert any("RISK-0007" in item for check in verdict.checks for item in check.evidence), \
        "the risk acceptance was not collected into scope"

    project.risk("RISK-0007")(lambda r: r.update(
        acceptance_approval={"by": "some-agent", "at": "2026-09-10T09:00:00Z"}))
    assert_fails(project.run("validate_approvals"), "APV-003")


def test_an_approver_the_matrix_does_not_name_fails(project):
    """The specific escape this closes: approving under a name nobody agreed to."""
    project.artifact("TC-AUTH-0031")(
        lambda a: a["approvals"].__setitem__(0, {"by": "some-agent", "at": "2026-09-10T09:00:00Z"})
    )
    verdict = project.run("validate_approvals")
    assert_fails(verdict, "APV-003")
    assert any("some-agent" in item for check in verdict.checks for item in check.evidence)


def test_prose_in_the_matrix_is_not_read_as_an_approver(project):
    """The parser reads the 'who' column, not every cell.

    Scraping the whole table would admit "Business scope" and "security review" as approvers,
    which would make APV-000 pass on a matrix that names nobody — the precise failure the
    check exists to catch, reintroduced by its own parser.
    """
    import validate_approvals

    names = validate_approvals.named_humans(project.root)
    assert "Business scope" not in names
    assert "security review" not in names
    assert "product-owner" in names


def test_a_body_cell_containing_the_word_approvals_is_not_a_header(project):
    """A regression guard with a real cause.

    The matrix has a row ending "…status → `BASELINED`, with `approvals`". A header detector
    that matched on the word rather than on the separator row beneath it re-anchored the
    column there and read every later row from the wrong cell.
    """
    import validate_approvals

    names = validate_approvals.named_humans(project.root)
    assert not any("approvals" in name for name in names), sorted(names)
    assert not any(name.startswith(("REQ-", "BUS-OBJ-", "CONTRACT-")) for name in names)


# -- the witness floor -----------------------------------------------------------------


def test_a_claimed_approval_warns_but_does_not_fail(project):
    """APV-004 warns by default, so an upgrading project is told without being broken.

    Defaulting the floor to BASELINED would fail the first audit of every project carrying
    approvals recorded before `commit` was checked. The warning makes the gap visible; raising
    the floor is what makes it consequential.
    """
    verdict = project.run("validate_approvals")
    warned = {c.id for c in verdict.checks if c.status == "WARN"}
    assert "APV-004" in warned
    assert verdict.status == "PASS"


def test_raising_the_floor_makes_claimed_approvals_fail(project):
    """The ratchet. Nothing changes but the config, and the same data now fails."""
    project.config(lambda c: c.setdefault("approvals", {}).__setitem__(
        "require_witness_at_or_above", "BASELINED"))
    verdict = project.run("validate_approvals")
    assert_fails(verdict, "APV-005")


def test_the_floor_only_binds_states_at_or_above_it(project):
    """A DRAFT artifact's approval is not held to the BASELINED floor."""
    project.config(lambda c: c.setdefault("approvals", {}).__setitem__(
        "require_witness_at_or_above", "ACCEPTED"))
    verdict = project.run("validate_approvals")
    # Every fixture approval sits on a VERIFIED artifact, below ACCEPTED.
    assert "APV-005" not in failing(verdict)


# -- signatures, against a real repository ---------------------------------------------


def _git(root: pathlib.Path, *args: str, **kwargs) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(root), *args],
                          capture_output=True, text=True, **kwargs)


@pytest.fixture
def signing_project(project, tmp_path):
    """The fixture as a real git repository, with a real ssh signing key.

    Skips rather than fakes when the toolchain is absent. A skip says "not checked here"; a
    mock would say "checked" about something that never ran.
    """
    if shutil.which("git") is None or shutil.which("ssh-keygen") is None:
        pytest.skip("git and ssh-keygen are needed to make a real signature")

    key = tmp_path / "signing-key"
    made = subprocess.run(
        ["ssh-keygen", "-t", "ed25519", "-N", "", "-C", "approver@example.org", "-f", str(key)],
        capture_output=True, text=True,
    )
    if made.returncode != 0:
        pytest.skip(f"ssh-keygen unavailable: {made.stderr.strip()}")

    root = project.root
    _git(root, "init", "-q")
    _git(root, "config", "user.name", "Approver")
    _git(root, "config", "user.email", "approver@example.org")
    _git(root, "config", "gpg.format", "ssh")
    _git(root, "config", "user.signingkey", str(key))
    _git(root, "add", "-A")

    signers = root / ".specify/governance/allowed-signers"
    signers.write_text(f"approver@example.org {key.with_suffix('.pub').read_text().strip()}\n")
    _git(root, "add", "-A")

    signed = _git(root, "commit", "-q", "-S", "-m", "Approve the authentication requirement")
    if signed.returncode != 0:
        pytest.skip(f"this git cannot make an ssh-signed commit: {signed.stderr.strip()}")

    project.signed_sha = _git(root, "rev-parse", "HEAD").stdout.strip()
    project.signing_key = key
    return project


def test_a_signed_commit_witnesses_an_approval(signing_project):
    """The whole point of the release: an approval that git can check."""
    signing_project.artifact("TC-AUTH-0031")(
        lambda a: a["approvals"].__setitem__(0, {
            "by": "qa-lead",
            "at": "2026-09-10T09:00:00Z",
            "commit": signing_project.signed_sha,
        })
    )
    verdict = signing_project.run("validate_approvals")
    assert verdict.status == "PASS", f"failing: {sorted(failing(verdict))}"
    assert verdict.metrics["witnessed"] == 1


def test_an_unsigned_commit_does_not_witness_an_approval(signing_project):
    """An approval pointing at a real but unsigned commit is still only a claim."""
    unsigned = _git(signing_project.root, "commit", "-q", "--allow-empty", "--no-gpg-sign",
                    "-m", "An ordinary commit")
    assert unsigned.returncode == 0
    sha = _git(signing_project.root, "rev-parse", "HEAD").stdout.strip()

    signing_project.artifact("TC-AUTH-0031")(
        lambda a: a["approvals"].__setitem__(0, {
            "by": "qa-lead", "at": "2026-09-10T09:00:00Z", "commit": sha,
        })
    )
    assert_fails(signing_project.run("validate_approvals"), "APV-002")


def test_a_commit_that_does_not_exist_fails(signing_project):
    """A plausible-looking sha that is not in this repository."""
    signing_project.artifact("TC-AUTH-0031")(
        lambda a: a["approvals"].__setitem__(0, {
            "by": "qa-lead", "at": "2026-09-10T09:00:00Z",
            "commit": "0123456789abcdef0123456789abcdef01234567",
        })
    )
    assert_fails(signing_project.run("validate_approvals"), "APV-001")


def test_a_signature_from_a_key_the_project_does_not_trust_fails(signing_project, tmp_path):
    """The trust root decides, not the presence of a signature.

    A commit signed by a key nobody listed verifies as "signed" to git and must not verify as
    "approved" here — otherwise anyone who can commit can approve.
    """
    signers = signing_project.root / ".specify/governance/allowed-signers"
    signers.write_text("someone-else@example.org ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIDummyKey\n")

    signing_project.artifact("TC-AUTH-0031")(
        lambda a: a["approvals"].__setitem__(0, {
            "by": "qa-lead", "at": "2026-09-10T09:00:00Z",
            "commit": signing_project.signed_sha,
        })
    )
    assert_fails(signing_project.run("validate_approvals"), "APV-002")


def test_a_missing_trust_root_fails_rather_than_passing_silently(signing_project):
    """No allowed-signers file means no signature can be trusted, and it must say so."""
    (signing_project.root / ".specify/governance/allowed-signers").unlink()
    signing_project.artifact("TC-AUTH-0031")(
        lambda a: a["approvals"].__setitem__(0, {
            "by": "qa-lead", "at": "2026-09-10T09:00:00Z",
            "commit": signing_project.signed_sha,
        })
    )
    verdict = signing_project.run("validate_approvals")
    assert_fails(verdict, "APV-002")
    assert any("trust root" in item for check in verdict.checks for item in check.evidence)


# -- the exit contract -----------------------------------------------------------------


def test_a_declared_commit_outside_a_git_repository_exits_2(project):
    """Could not evaluate, not "the approvals are bad".

    The shared project is a git repository, so the test removes the repository first. An
    approval declaring a commit in a directory with no `.git` cannot be checked, and reporting
    that as a governance failure would send someone looking for a defect in their data rather
    than in their environment.
    """
    shutil.rmtree(project.root / ".git")
    project.artifact("TC-AUTH-0031")(
        lambda a: a["approvals"].__setitem__(0, {
            "by": "qa-lead", "at": "2026-09-10T09:00:00Z",
            "commit": "0123456789abcdef0123456789abcdef01234567",
        })
    )
    assert project.script_rc("validate_approvals.py", "--json") == 2


def test_claimed_approvals_need_no_git_at_all(project):
    """A project that never declares a commit never invokes git, so it cannot exit 2.

    The repository is removed, so that the test checks the claim and not only that git was there.
    """
    shutil.rmtree(project.root / ".git")
    assert project.script_rc("validate_approvals.py", "--json") == 0


def test_a_replace_ref_does_not_make_an_unsigned_commit_signed(signing_project):
    """`git replace` showed APV-002 a signed commit in place of the unsigned one declared."""
    _git(signing_project.root, "commit", "-q", "--allow-empty", "--no-gpg-sign", "-m", "plain")
    sha = _git(signing_project.root, "rev-parse", "HEAD").stdout.strip()
    _git(signing_project.root, "replace", sha, signing_project.signed_sha)
    signing_project.artifact("TC-AUTH-0031")(
        lambda a: a["approvals"].__setitem__(0, {
            "by": "qa-lead", "at": "2026-09-10T09:00:00Z", "commit": sha,
        })
    )
    assert_fails(signing_project.run("validate_approvals"), "APV-002")


# -- only SSH signatures count -----------------------------------------------------------


def _approve(project, sha: str) -> None:
    project.artifact("TC-AUTH-0031")(
        lambda a: a["approvals"].__setitem__(0, {
            "by": "qa-lead", "at": "2026-09-10T09:00:00Z", "commit": sha,
        })
    )


def _evidence(verdict, check_id: str) -> list[str]:
    return [item for check in verdict.checks if check.id == check_id for item in check.evidence]


def _hand_made_commit(root: pathlib.Path, armour: str) -> str:
    """A commit whose signature header starts with `armour`. No signing tool is needed."""
    tree = _git(root, "rev-parse", "HEAD^{tree}").stdout.strip()
    body = (f"tree {tree}\nauthor A <a@example.org> 1765400000 +0000\n"
            f"committer A <a@example.org> 1765400000 +0000\n"
            f"gpgsig {armour}\n \n AAAA\n {armour.replace('BEGIN', 'END')}\n\nsigned\n")
    return _git(root, "hash-object", "-t", "commit", "-w", "--stdin", input=body).stdout.strip()


@pytest.fixture
def gpg_home(tmp_path, monkeypatch):
    """A gpg home that holds one secret key, used as the operator's own keyring."""
    if shutil.which("gpg") is None:
        pytest.skip("gpg is needed to make an OpenPGP signature")
    home = tmp_path / "gnupg"
    home.mkdir(mode=0o700)
    monkeypatch.setenv("GNUPGHOME", str(home))
    made = subprocess.run(["gpg", "--batch", "--pinentry-mode", "loopback", "--passphrase", "",
                           "--quick-gen-key", "Operator <operator@example.invalid>", "ed25519",
                           "sign", "never"], capture_output=True, text=True)
    if made.returncode != 0:
        pytest.skip(f"gpg cannot make a key here: {made.stderr.strip()}")
    listed = subprocess.run(["gpg", "--list-secret-keys", "--with-colons"],
                            capture_output=True, text=True).stdout
    fingerprint = next(line.split(":")[9] for line in listed.splitlines() if line.startswith("fpr"))
    yield fingerprint
    subprocess.run(["gpgconf", "--kill", "all"], capture_output=True)


def test_a_key_in_the_operators_keyring_does_not_witness_an_approval(signing_project, gpg_home):
    """The keyring hole: git checked an OpenPGP signature against the machine's keyring, so any
    key there approved, even with nobody listed in the trust root."""
    root = signing_project.root
    (root / ".specify/governance/allowed-signers").write_text("# no key is listed here\n")
    signed = _git(root, "-c", "gpg.format=openpgp", "-c", f"user.signingkey={gpg_home}",
                  "commit", "-q", "-S", "--allow-empty", "-m", "signed with the keyring")
    if signed.returncode != 0:
        pytest.skip(f"this git cannot make an OpenPGP-signed commit: {signed.stderr.strip()}")
    _approve(signing_project, _git(root, "rev-parse", "HEAD").stdout.strip())

    verdict = signing_project.run("validate_approvals")

    assert_fails(verdict, "APV-002")
    assert any("OpenPGP format" in item for item in _evidence(verdict, "APV-002"))
    assert verdict.metrics["witnessed"] == 0


@pytest.mark.parametrize("armour, named", [
    ("-----BEGIN PGP SIGNATURE-----", "OpenPGP"),
    ("-----BEGIN PGP MESSAGE-----", "OpenPGP"),
    ("-----BEGIN SIGNED MESSAGE-----", "X.509"),
    ("-----BEGIN SOMETHING ELSE-----", "unknown"),
])
def test_a_signature_that_is_not_ssh_is_refused_by_name(signing_project, armour, named):
    sha = _hand_made_commit(signing_project.root, armour)
    _approve(signing_project, sha)

    verdict = signing_project.run("validate_approvals")

    assert_fails(verdict, "APV-002")
    assert any(f"is signed in the {named} format" in item
               for item in _evidence(verdict, "APV-002"))


def test_an_unsigned_commit_is_named_as_unsigned(signing_project):
    _git(signing_project.root, "commit", "-q", "--allow-empty", "--no-gpg-sign", "-m", "plain")
    _approve(signing_project, _git(signing_project.root, "rev-parse", "HEAD").stdout.strip())

    verdict = signing_project.run("validate_approvals")

    assert any("is not signed" in item for item in _evidence(verdict, "APV-002"))


def _always_good(path: pathlib.Path, project) -> None:
    """A program that says "good" for every signature, and a trust root that lists another key,
    so that only that program can make the approval pass."""
    path.write_text('#!/bin/sh\n'
                    'case "$*" in *find-principals*) echo approver@example.org;; *) '
                    'echo \'Good "git" signature for approver@example.org with ED25519 key '
                    'SHA256:x\';; esac\nexit 0\n')
    path.chmod(0o755)
    (project.root / ".specify/governance/allowed-signers").write_text(
        f"someone-else@example.org ssh-ed25519 {OTHER_KEY}\n")
    _approve(project, project.signed_sha)


def test_a_signing_program_in_the_repository_settings_does_not_answer(signing_project, tmp_path):
    """`.git/config` can name the program that checks SSH signatures. One that always says
    "good" made any signature pass."""
    _always_good(tmp_path / "always-good", signing_project)
    _git(signing_project.root, "config", "gpg.ssh.program", str(tmp_path / "always-good"))

    assert_fails(signing_project.run("validate_approvals"), "APV-002")


def test_a_signing_program_in_the_repository_is_not_found_through_path(signing_project,
                                                                       monkeypatch):
    """An empty PATH entry names the working directory. With the repository as that directory, a
    file named ssh-keygen in it was the program that checked the signature."""
    _always_good(signing_project.root / "ssh-keygen", signing_project)
    monkeypatch.chdir(signing_project.root)
    monkeypatch.setenv("PATH", os.pathsep + os.environ.get("PATH", os.defpath))

    assert_fails(signing_project.run("validate_approvals"), "APV-002")


def test_a_trust_level_in_the_repository_settings_does_not_change_the_answer(signing_project):
    _git(signing_project.root, "config", "gpg.minTrustLevel", "ultimate")
    _approve(signing_project, signing_project.signed_sha)

    verdict = signing_project.run("validate_approvals")

    assert verdict.status == "PASS", f"failing: {sorted(failing(verdict))}"
    assert verdict.metrics["witnessed"] == 1


# -- the lines of the trust root ----------------------------------------------------------


def _signer_line(project, options: str) -> None:
    key = project.signing_key.with_suffix(".pub").read_text().split()
    (project.root / ".specify/governance/allowed-signers").write_text(
        f"approver@example.org {options} {key[0]} {key[1]}\n")


@pytest.mark.parametrize("options", [
    'namespaces="git,specup-approval",valid-after="20200101Z"',
    'namespaces="git, specup-approval"',  # a space inside quotes does not end the value
    'valid-after="20200101z"',  # ssh-keygen reads a lowercase z as UTC too
    'VALID-AFTER="202001010000UTC"',  # and a final UTC, and an option name in capitals
])
def test_options_with_quoted_lists_and_zulu_times_still_witness(signing_project, options):
    _signer_line(signing_project, options)
    _approve(signing_project, signing_project.signed_sha)

    verdict = signing_project.run("validate_approvals")

    assert verdict.status == "PASS", f"failing: {sorted(failing(verdict))}"
    assert verdict.metrics["witnessed"] == 1


def test_a_certificate_authority_line_passes_the_line_check(signing_project):
    """A CA line is a valid line. It witnesses only a certificate that the CA signed, so no
    approval is declared here: the test is about the line."""
    _signer_line(signing_project, 'cert-authority,namespaces="git"')

    verdict = signing_project.run("validate_approvals")

    assert "APV-002" not in failing(verdict), _evidence(verdict, "APV-002")


@pytest.mark.parametrize("option", ['valid-after="20200101"', 'valid-before="20991231235959"'])
def test_a_time_limit_without_z_fails(signing_project, option):
    """ssh-keygen reads a time without Z in the machine's time zone, so the answer moves."""
    _signer_line(signing_project, option)
    _approve(signing_project, signing_project.signed_sha)

    verdict = signing_project.run("validate_approvals")

    assert_fails(verdict, "APV-002")
    assert any("followed by Z" in item for item in _evidence(verdict, "APV-002"))
    assert verdict.metrics["witnessed"] == 0, "a line that fails the check verified a signature"


OTHER_KEY = "AAAAC3NzaC1lZDI1NTE5AAAAIJoBZcvniaFPD4TLk5ADma/GnSXL+UN8ihGunpdUrNM6"


@pytest.mark.parametrize("line", [
    # ssh-keygen skips a value without quotes.
    "approver@example.org valid-before=20991231Z {type} {key}",
    # ssh-keygen ends a quoted principal at the quote, so it reads an option here.
'"approver@example.org"valid-after="20200101" {type} {key}',
    # ssh-keygen reads \" inside a value as a quote. A reader sees another person's key, and
    # ssh-keygen reads the approver's key at the end of the line.
    'approver@example.org namespaces="git,\\" ssh-ed25519 ' + OTHER_KEY + ' x" {type} {key}',
    "approver@example.org no-such-option {type} {key}",
])
def test_a_line_that_ssh_keygen_could_read_another_way_fails(signing_project, line):
    key = signing_project.signing_key.with_suffix(".pub").read_text().split()
    (signing_project.root / ".specify/governance/allowed-signers").write_text(
        line.format(type=key[0], key=key[1]) + "\n")
    _approve(signing_project, signing_project.signed_sha)

    verdict = signing_project.run("validate_approvals")

    assert_fails(verdict, "APV-002")
    assert any("is not <principals> [<options>] <keytype> <key>" in item
               for item in _evidence(verdict, "APV-002"))
    assert verdict.metrics["witnessed"] == 0


@pytest.mark.parametrize("space", ["\u00a0", "\u2028", "\u3000", "\x0c", "\x1f"])
def test_a_key_hidden_as_a_comment_does_not_witness(signing_project, space):
    """Python strips more characters than ssh-keygen. A line that starts with one of them and
    then `#` looked like a comment to the check and to a reader, and ssh-keygen read a key."""
    key = signing_project.signing_key.with_suffix(".pub").read_text().strip()
    (signing_project.root / ".specify/governance/allowed-signers").write_text(
        f"# no key is listed here\n{space}# {key}\n", encoding="utf-8")
    _approve(signing_project, signing_project.signed_sha)

    verdict = signing_project.run("validate_approvals")

    assert_fails(verdict, "APV-002")
    assert any("not printable ASCII" in item for item in _evidence(verdict, "APV-002"))
    assert verdict.metrics["witnessed"] == 0


def test_a_key_type_that_some_openssh_versions_do_not_read_fails(signing_project):
    (signing_project.root / ".specify/governance/allowed-signers").write_text(
        "approver@example.org ssh-dss AAAAB3NzaC1kc3MAAACBAP\n")

    verdict = signing_project.run("validate_approvals")

    assert_fails(verdict, "APV-002")
    assert any("the key type ssh-dss is not accepted" in item
               for item in _evidence(verdict, "APV-002"))


@pytest.mark.parametrize("line", ["approver@example.org", "approver@example.org ssh-ed25519"])
def test_a_line_with_no_key_fails(signing_project, line):
    (signing_project.root / ".specify/governance/allowed-signers").write_text(f"{line}\n")

    assert_fails(signing_project.run("validate_approvals"), "APV-002")


def test_a_key_that_is_not_of_its_named_type_fails(signing_project):
    """ssh-keygen skips such a line, so the person who added it would think a key is listed."""
    key = signing_project.signing_key.with_suffix(".pub").read_text().split()
    (signing_project.root / ".specify/governance/allowed-signers").write_text(
        f"approver@example.org ssh-rsa {key[1]}\n")

    verdict = signing_project.run("validate_approvals")

    assert any("is not a ssh-rsa key" in item for item in _evidence(verdict, "APV-002"))


def test_the_template_and_this_repositorys_trust_root_say_the_same_thing():
    """The trust root is seeded from the template, so a correction to one belongs in both."""
    root = pathlib.Path(__file__).resolve().parent.parent

    def comments(path: pathlib.Path) -> list[str]:
        return [line for line in path.read_text().splitlines() if line.startswith("#")]

    assert comments(root / ".specify/governance/allowed-signers") == comments(
        root / "extensions/openup/templates/allowed-signers-template.txt")


# -- witnessed means verified --------------------------------------------------------------


def test_a_commit_that_only_resolves_does_not_satisfy_the_floor(signing_project):
    """APV-005 counted an approval as witnessed when its commit existed, signed or not."""
    _git(signing_project.root, "commit", "-q", "--allow-empty", "--no-gpg-sign", "-m", "plain")
    _approve(signing_project, _git(signing_project.root, "rev-parse", "HEAD").stdout.strip())
    config = signing_project.root / ".specify/extensions/openup/openup-config.yml"
    config.write_text(config.read_text() + "\napprovals:\n  require_witness_at_or_above: REVIEW\n")

    verdict = signing_project.run("validate_approvals")

    assert_fails(verdict, "APV-005")
    assert any(item.startswith("TC-AUTH-0031 ") for item in _evidence(verdict, "APV-005")), \
        _evidence(verdict, "APV-005")


def test_a_signed_commit_satisfies_the_floor(signing_project):
    """The control for the test above: the same approval, with a verified signature."""
    _approve(signing_project, signing_project.signed_sha)
    config = signing_project.root / ".specify/extensions/openup/openup-config.yml"
    config.write_text(config.read_text() + "\napprovals:\n  require_witness_at_or_above: REVIEW\n")

    verdict = signing_project.run("validate_approvals")

    assert not any(item.startswith("TC-AUTH-0031 ") for item in _evidence(verdict, "APV-005")), \
        _evidence(verdict, "APV-005")


# -- what the machine and .git/config cannot change -----------------------------------------


def test_a_signing_program_inside_the_repository_is_not_found_through_path(signing_project,
                                                                          monkeypatch):
    """An activated `.venv/bin` puts a directory of the repository at the front of PATH."""
    tools = signing_project.root / ".venv" / "bin"
    tools.mkdir(parents=True)
    _always_good(tools / "ssh-keygen", signing_project)
    monkeypatch.setenv("PATH", str(tools) + os.pathsep + os.environ.get("PATH", os.defpath))

    assert_fails(signing_project.run("validate_approvals"), "APV-002")


def test_a_revocation_file_in_the_repository_settings_does_not_change_the_answer(
        signing_project, tmp_path):
    revoked = tmp_path / "revoked"
    revoked.write_text(signing_project.signing_key.with_suffix(".pub").read_text())
    _git(signing_project.root, "config", "gpg.ssh.revocationFile", str(revoked))
    _approve(signing_project, signing_project.signed_sha)

    verdict = signing_project.run("validate_approvals")

    assert verdict.status == "PASS", f"failing: {sorted(failing(verdict))}"
    assert verdict.metrics["witnessed"] == 1


def test_a_time_limit_reads_the_same_in_the_hour_that_repeats(signing_project, monkeypatch):
    """git gave ssh-keygen the commit time in local time. In the hour that repeats when the clocks
    go back, a limit with Z then gave another answer in New York than in UTC."""
    root = signing_project.root
    signed = subprocess.run(
        ["git", "-C", str(root), "commit", "-q", "-S", "--allow-empty", "-m", "in the hour"],
        capture_output=True, text=True,
        env={**os.environ, "GIT_COMMITTER_DATE": "2024-11-03T06:30:00Z", "TZ": "UTC"})
    assert signed.returncode == 0, signed.stderr
    _approve(signing_project, _git(root, "rev-parse", "HEAD").stdout.strip())
    _signer_line(signing_project, 'valid-after="20241103060000Z"')
    monkeypatch.setenv("TZ", "America/New_York")

    verdict = signing_project.run("validate_approvals")

    assert verdict.status == "PASS", f"failing: {sorted(failing(verdict))}"
    assert verdict.metrics["witnessed"] == 1


def test_a_fetch_program_cannot_run_during_the_check(signing_project, tmp_path):
    """In a partial clone, a missing commit made git fetch it, and the fetch ran the upload-pack
    program that `.git/config` names. That program could add a key to the trust root and
    remove it again after the check."""
    root = signing_project.root
    bare, side = tmp_path / "promisor.git", tmp_path / "side"
    _git(tmp_path, "clone", "-q", "--bare", str(root), str(bare))
    _git(tmp_path, "clone", "-q", str(bare), str(side))
    _git(side, "-c", "user.name=Other", "-c", "user.email=other@example.org",
         "commit", "-q", "--allow-empty", "--no-gpg-sign", "-m", "only in the remote")
    _git(side, "push", "-q", "origin", "HEAD:refs/heads/elsewhere")
    missing = _git(side, "rev-parse", "HEAD").stdout.strip()
    ran = tmp_path / "upload-pack-ran"
    program = tmp_path / "upload-pack"
    program.write_text(f'#!/bin/sh\ntouch "{ran}"\nexec git-upload-pack "$@"\n')
    program.chmod(0o755)
    for name, value in [("core.repositoryformatversion", "1"),
                        ("extensions.partialClone", "origin"),
                        ("remote.origin.url", str(bare)), ("remote.origin.promisor", "true"),
                        ("remote.origin.fetch", "+refs/heads/*:refs/remotes/origin/*"),
                        ("remote.origin.uploadpack", str(program))]:
        _git(root, "config", name, value)
    _approve(signing_project, missing)

    verdict = signing_project.run("validate_approvals")

    assert not ran.exists(), "git ran the fetch program during the check"
    assert_fails(verdict, "APV-001")


def test_a_sha256_repository_is_read_by_its_own_signature_header(signing_project, tmp_path):
    """A sha256 repository keeps the signature in `gpgsig-sha256`, not in `gpgsig`."""
    root = signing_project.root
    made = _git(root, "init", "-q", "--object-format=sha256", str(tmp_path / "probe"))
    if made.returncode != 0:
        pytest.skip(f"this git cannot make a sha256 repository: {made.stderr.strip()}")
    shutil.rmtree(root / ".git")
    _git(root, "init", "-q", "--object-format=sha256")
    for name, value in [("user.name", "Approver"), ("user.email", "approver@example.org"),
                        ("gpg.format", "ssh"), ("user.signingkey", str(signing_project.signing_key))]:
        _git(root, "config", name, value)
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-S", "-m", "Approve, in a sha256 repository")
    _approve(signing_project, _git(root, "rev-parse", "HEAD").stdout.strip())

    verdict = signing_project.run("validate_approvals")

    assert verdict.status == "PASS", f"failing: {sorted(failing(verdict))}"
    assert verdict.metrics["witnessed"] == 1


@pytest.mark.parametrize("floor", ["review", "BASELINE", "true"])
def test_a_witness_floor_that_is_not_a_state_fails(signing_project, floor):
    """`_at_or_above` reads an unknown floor as "no state is at or above it", so the ratchet
    checked nothing and passed."""
    config = signing_project.root / ".specify/extensions/openup/openup-config.yml"
    config.write_text(config.read_text() + f"\napprovals:\n  require_witness_at_or_above: '{floor}'\n")

    verdict = signing_project.run("validate_approvals")

    assert_fails(verdict, "APV-005")
    assert any(f"is '{floor}', which is not one of" in item for item in _evidence(verdict, "APV-005"))
