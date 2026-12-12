#!/usr/bin/env python3
"""Build the tree that a change is evaluated on, from the change and the branch it targets.

Implements REQ-GATE-0011. A gate reads thresholds, validators, a trust root and evidence from the tree it judges, so a
change could write what judged it. This command makes a clean clone, checks out the base commit,
and writes onto it only the changed paths that `evaluator-surface.yml` does not protect, and the
engine's Python source files. Which paths are protected is decided by the BASE commit's
configuration and registry, so a change cannot widen what it may write.

The engine's Python source files are `extensions/openup/scripts/python/**/*.py`, which only a
repository that develops SpecUP holds. There the engine is the work under review, and the audit
must trace it as the change wrote it. The evaluator runs from outside the tree, so in the tree
those files are data. An installed engine under `.specify/` stays protected, and so does every
other file of `extensions/openup/`.

What is judged is what a merge would give. When the base holds commits that the change does not,
the two are merged first, and a conflict stops the run. HEAD of the tree is that commit, so
evidence is judged against it. The tree reports itself dirty, because the base versions of the
protected paths are not committed.

Run the copy of this script that belongs to the base branch, and run the gate or the audit from
that copy too. Never run a file of the tree: its engine source is the change's. The script cannot
check either rule.

Does NOT run any file of the tree, and does NOT judge the change. It stops, with exit 2, on a
submodule or a symbolic link that differs, and on a writable path that would replace a protected
file with a directory or the reverse.
"""

from __future__ import annotations

import json
import pathlib
import sys
from fnmatch import fnmatchcase
from typing import Any, Iterator

from evaluator_surface import Surface
from openup_model import (
    GraphError, base_parser, envelope, git, guarded, load_graph, write_out,
)

SYMLINK, GITLINK = "120000", "160000"
# git takes the paths as arguments, and a command line has a length limit.
CHUNK = 200
# The engine's Python source, in the class that protects it. A class before that one, such as a
# nested `.specify` marker, still wins. `*` also matches `/`, as it does in the surface.
ENGINE_SOURCE, ENGINE_CLASS = "extensions/openup/scripts/python/*.py", "evaluator-code"


def git_bytes(root: pathlib.Path, *args: str) -> bytes:
    """Run git and return its output, or raise a GraphError with what git said."""
    done = git(root, *args, needed_for="the evaluation tree is built from commits", text=False)
    if done.returncode != 0:
        said = done.stderr.decode(errors="replace").strip().splitlines()
        raise GraphError(f"git {args[0]} failed: {said[-1] if said else done.returncode}")
    return done.stdout


def commit_of(root: pathlib.Path, ref: str) -> str:
    return git_bytes(root, "rev-parse", "--verify", "--end-of-options", f"{ref}^{{commit}}") \
        .decode().strip()


def clone(repository: pathlib.Path, directory: pathlib.Path) -> None:
    """Clone without a checkout. A clone carries no hooks, replace refs or local settings.

    A plain local clone copies every object, which a base commit held only by a remote-tracking
    ref needs.
    """
    git_bytes(repository, "clone", "--quiet", "--no-checkout", "--no-hardlinks",
              str(repository), str(directory))


def differences(tree: pathlib.Path, base: str, head: str) -> Iterator[tuple[str, str]]:
    """Each path that differs, as (path, status letter)."""
    fields = git_bytes(tree, "diff", "--raw", "-z", "--no-renames", "--no-abbrev",
                       "--ignore-submodules=none", base, head, "--").split(b"\0")
    for meta, name in zip(fields[0::2], fields[1::2]):
        old_mode, new_mode, _old, _new, status = meta.decode().lstrip(":").split()
        path = name.decode("utf-8", errors="surrogateescape")
        if GITLINK in (old_mode, new_mode):
            raise GraphError(f"{shown(path)}: a submodule differs, and submodules are not supported")
        if SYMLINK in (old_mode, new_mode):
            raise GraphError(f"{shown(path)}: a symbolic link differs, and links are not followed")
        yield path, status


def merged(tree: pathlib.Path, base: str, head: str) -> str:
    """The commit a merge of `head` into `base` would hold."""
    if git_bytes(tree, "merge-base", base, head).decode().strip() == base:
        return head
    done = git(tree, "merge-tree", "--write-tree", base, head,
               needed_for="the change is merged into its target", text=False)
    if done.returncode != 0:
        raise GraphError("the change does not merge into its target without a conflict")
    content = done.stdout.decode().split()[0]
    return git_bytes(tree, "-c", "user.name=specup", "-c", "user.email=specup@invalid",
                     "commit-tree", content, "-p", base, "-p", head, "-m", "evaluation merge") \
        .decode().strip()


def _chunks(paths: list[str]) -> Iterator[list[str]]:
    for start in range(0, len(paths), CHUNK):
        yield paths[start:start + CHUNK]


def _refuse_a_collision(tree: pathlib.Path, path: str) -> None:
    """Stop when writing `path` would remove a file or a directory that is still there.

    The writable removals are already done, so what is left in the way is protected, and git
    would delete it to make room.
    """
    target = tree / path
    in_the_way = [parent for parent in target.parents
                  if parent != tree and tree in parent.parents
                  and (parent.is_symlink() or parent.is_file())]
    if in_the_way or (target.is_dir() and not target.is_symlink()):
        raise GraphError(f"{shown(path)}: the change would replace a protected file or directory")


def shown(path: str) -> str:
    """The path as the log can show it safely.

    The runner reads a line that starts with `::`, or that holds `##[`, as a command, and a path
    can hold a line break. Each character that is not printable is escaped, and the marker is
    broken.
    """
    escaped = "".join(c if c.isprintable() else repr(c)[1:-1] for c in path)
    return escaped.replace("##[", "## [")


def _from_base(surface: Surface, path: str) -> bool:
    """True when the tree keeps the base version of `path`."""
    match = surface.classify(path)
    if match.id == ENGINE_CLASS and fnmatchcase(path, ENGINE_SOURCE):
        return False
    return match.protected


def build(repository: pathlib.Path, base_ref: str, head_ref: str,
          tree: pathlib.Path) -> dict[str, Any]:
    """Build the tree and report which paths came from the base commit."""
    if tree.exists():
        raise GraphError(f"{tree} exists, and the tree must be a new directory")
    base, head = commit_of(repository, base_ref), commit_of(repository, head_ref)
    clone(repository, tree)
    git_bytes(tree, "checkout", "--quiet", "--detach", base)
    graph, config = load_graph(str(tree))
    surface = Surface(config, [a["source"] for a in graph.artifacts.values() if a.get("source")])

    evaluated = merged(tree, base, head)
    changed = list(differences(tree, base, evaluated))
    protected = [path for path, _ in changed if _from_base(surface, path)]
    writable = [(path, status) for path, status in changed if path not in set(protected)]

    for chunk in _chunks([path for path, status in writable if status == "D"]):
        git_bytes(tree, "--literal-pathspecs", "rm", "--quiet", "--force", "--", *chunk)
    written = [path for path, status in writable if status != "D"]
    for path in written:
        _refuse_a_collision(tree, path)
    for chunk in _chunks(written):
        git_bytes(tree, "--literal-pathspecs", "checkout", "--quiet", evaluated, "--", *chunk)
    # HEAD and the index name the judged commit. The files stay as they are.
    git_bytes(tree, "update-ref", "--no-deref", "HEAD", evaluated)
    git_bytes(tree, "read-tree", evaluated)

    return {
        "validator": "evaluation-tree", "status": "PASS", "tree": str(tree),
        "base": base, "head": head, "evaluated": evaluated,
        "taken_from_base": sorted(protected),
        "taken_from_change": len(writable),
    }


def main() -> int:
    parser = base_parser(__doc__.splitlines()[0])
    parser.add_argument("--base", required=True, help="the commit the change targets")
    parser.add_argument("--head", required=True, help="the commit of the change")
    parser.add_argument("--tree", required=True, help="a directory to create")
    args = parser.parse_args()

    def run() -> int:
        report = build(pathlib.Path(args.root).resolve(), args.base, args.head,
                       pathlib.Path(args.tree).resolve())
        report.update(envelope(args.root))
        write_out(args.out, report)
        if args.json:
            print(json.dumps(report, indent=2))
        else:
            print(f"Built {report['tree']}\n  change: {report['head']}\n  base:   {report['base']}"
                  f"\n  {report['taken_from_change']} path(s) taken from the change")
            for path in report["taken_from_base"]:
                print(f"  taken from base, protected: {shown(path)}")
        return 0

    return guarded(run, args, "evaluation-tree")


if __name__ == "__main__":
    sys.exit(main())
