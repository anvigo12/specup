"""The good fixture as a git repository, with evidence that names a commit of its own history.

A gate reads three evidence records, and each one must name the commit it describes
(REQ-GATE-0007) and be current for the perimeter (REQ-GATE-0008). The committed records in
`tests/fixtures/good/.specify/evidence/` name a placeholder, the commit of all zeros, because the
commit a copy gets is not known until the copy is made. This module makes the copy:

    1. copy the fixture, `git init`, and commit it;
    2. write that commit into the three records;
    3. commit the records.

The records then name the first commit, and `HEAD` is the second. The diff between them touches
only `.specify/evidence/`, which is outside the perimeter, so the records are current. That is the
rule a real project meets after it commits its test results.

The repository is built once for the whole run, and each test copies it. The copy keeps the `.git`
directory, so the commit the records name exists in the copy. Git reads no configuration of the
developer's: `conftest.py` points the global file at nothing and ignores the system file, so that
a signing key or an `init.defaultBranch` of the developer's own cannot change a test.

Does NOT stamp a record that is not one of the three. Does NOT touch the fixture itself.
"""

from __future__ import annotations

import atexit
import json
import pathlib
import shutil
import subprocess
import tempfile

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
GOOD_FIXTURE = REPO_ROOT / "tests" / "fixtures" / "good"
EVIDENCE_DIR = ".specify/evidence"
RECORDS = ("acceptance-results.json", "security-review.json", "security-validation.json")
PLACEHOLDER = "0" * 40

_IDENTITY = ("-c", "user.name=SpecUP Tests", "-c", "user.email=tests@specup.invalid",
             "-c", "commit.gpgsign=false", "-c", "init.defaultBranch=main")
_template: pathlib.Path | None = None


def git(root: pathlib.Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    """Run git in `root` with a fixed identity and no signing. Raises when `check` and it fails."""
    return subprocess.run(["git", "-C", str(root), *_IDENTITY, *args], capture_output=True,
                          text=True, check=check)


def head(root: pathlib.Path) -> str:
    """The commit at HEAD."""
    return git(root, "rev-parse", "HEAD").stdout.strip()


def commit_all(root: pathlib.Path, message: str) -> str:
    """Stage every change, commit it, and return the new HEAD."""
    git(root, "add", "-A")
    git(root, "commit", "-q", "--allow-empty", "-m", message)
    return head(root)


def stamp_evidence(root: pathlib.Path, commit: str) -> None:
    """Write `commit` into the three evidence records that exist in `root`."""
    for name in RECORDS:
        path = root / EVIDENCE_DIR / name
        if path.is_file():
            document = json.loads(path.read_text())
            document["subject"]["git_commit"] = commit
            path.write_text(json.dumps(document, indent=2) + "\n")


def make_repository(root: pathlib.Path) -> pathlib.Path:
    """Make `root` a repository whose evidence names the first of its two commits.

    Works on a directory that holds the fixture already, or that holds a project built from it.
    A directory that is a repository already is committed as it stands.
    """
    if not (root / ".git").exists():
        git(root, "init", "-q")
    first = commit_all(root, "the project as built")
    stamp_evidence(root, first)
    commit_all(root, "stamp the evidence with the commit it describes")
    return root


def _build_template() -> pathlib.Path:
    workdir = pathlib.Path(tempfile.mkdtemp(prefix="specup-good-"))
    atexit.register(shutil.rmtree, workdir, ignore_errors=True)
    template = workdir / "good"
    shutil.copytree(GOOD_FIXTURE, template)
    return make_repository(template)


def copy_good_repository(destination: pathlib.Path) -> pathlib.Path:
    """Copy the good fixture, as a repository with current evidence, to `destination`."""
    global _template
    if _template is None:
        _template = _build_template()
    shutil.copytree(_template, destination, symlinks=True)
    return destination
