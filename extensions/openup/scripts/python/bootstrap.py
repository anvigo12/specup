"""What a command needs before it knows that PyYAML is installed.

Standard library only, on purpose. `openup_model` ends a run at import time when PyYAML is
missing, and `init_openup.py` has to scaffold a project on a machine that has none. Both still
have to write a file whole (NON-FR-CORE-0011) and print the SpecUP version when asked
(NON-FR-CORE-0012). This module is the one place that does either without PyYAML.

Does NOT read a configuration, a store or any YAML document. It reads the version out of
`extension.yml` as text, because a YAML library is the thing that may be missing.
"""

from __future__ import annotations

import argparse
import contextlib
import os
import pathlib
import re
import shutil
from typing import Any

EXTENSION_DIR = pathlib.Path(__file__).resolve().parent.parent.parent


def atomic_write_text(path: str | os.PathLike[str], text: str) -> None:
    """Write `text` to `path` so that `path` is the old file or the whole new file, never half.

    Implements NON-FR-CORE-0011. The text goes to a temporary file in the same directory, is
    flushed to disk, and replaces `path` in one step. An interrupt, an error, or a full disk
    before that step leaves `path` as it was and removes the temporary file. A file that is
    new stays absent. The file keeps the mode it had, and a symbolic link keeps pointing at
    the file that is replaced.

    Does NOT clean up after a process that is killed outright: a kill that nothing can catch
    leaves the temporary file `.<name>.<pid>.<hex>.tmp` beside `path`, and `path` itself is
    still whole. Does NOT write a file that is read-only: it raises PermissionError, as an
    ordinary write would. Does NOT replace a device, a pipe or a directory: `/dev/stdout` is
    written to directly, because there is no file there to keep whole.
    """
    target = pathlib.Path(path).resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists() and not target.is_file():
        target.write_text(text)
        return
    if target.exists() and not os.access(target, os.W_OK):
        raise PermissionError(f"{target}: the file is read-only")
    temporary = target.with_name(f".{target.name}.{os.getpid()}.{os.urandom(4).hex()}.tmp")
    committed = False
    try:
        with temporary.open("x") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        if target.exists():
            shutil.copymode(target, temporary)
        os.replace(temporary, target)
        committed = True
    finally:
        if not committed:
            with contextlib.suppress(OSError):
                temporary.unlink()


def specup_version() -> str:
    """The version in the `extension` block of `extension.yml`, or "unknown" if it is not there.

    Implements NON-FR-CORE-0012 and the version field of NON-FR-CORE-0009. Reads text, and
    finds the first indented `version:` line under a top-level `extension:` key. Does NOT
    parse YAML, so a manifest that is laid out another way reads as "unknown" and not as a
    wrong number.
    """
    try:
        text = (EXTENSION_DIR / "extension.yml").read_text()
    except OSError:
        return "unknown"
    inside = False
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if not line[0].isspace():
            inside = line.split("#")[0].rstrip() == "extension:"
        elif inside:
            found = re.match(r"\s+version:\s*[\"']?([^\"'\s#]+)", line)
            if found:
                return found.group(1)
    return "unknown"


def version_line(prog: str) -> str:
    """The one line that `--version` prints: the command, then the SpecUP version."""
    return f"{prog} (SpecUP {specup_version()})"


class _VersionAction(argparse.Action):
    """Print the version line and exit 0, at the moment `--version` is read.

    argparse reads the arguments in order and acts on this one at once. A command that has
    required arguments therefore prints its version when they are missing, and one that
    writes a file (`--write`, `--out`) does not reach the write.
    """

    def __init__(self, option_strings: list[str], dest: str = argparse.SUPPRESS,
                 default: str = argparse.SUPPRESS, help: str | None = None) -> None:
        super().__init__(option_strings=option_strings, dest=dest, default=default, nargs=0,
                         help=help)

    def __call__(self, parser: argparse.ArgumentParser, namespace: argparse.Namespace,
                 values: Any, option_string: str | None = None) -> None:
        print(version_line(parser.prog))
        parser.exit()


def add_version_argument(parser: argparse.ArgumentParser) -> None:
    """Give `parser` the `--version` flag that every command must accept (NON-FR-CORE-0012)."""
    parser.add_argument("--version", action=_VersionAction,
                        help="print the SpecUP version and exit")
