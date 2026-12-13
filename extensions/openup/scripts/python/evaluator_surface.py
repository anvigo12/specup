"""Read `evaluator-surface.yml`: which class a path is in, and whether it is protected.

Implements REQ-GATE-0009 and REQ-GATE-0010. The file is the list, and this module is the one
reading of it, so that the checks that use the list cannot each read it differently.

A path that no class matches is protected. The list can miss a file, and this makes that omission
a file somebody has to look at, not a file the judged party may write.

Does NOT enforce anything. A caller decides what to do with a protected path.
"""

from __future__ import annotations

import fnmatch
import pathlib
import posixpath
from dataclasses import dataclass
from typing import Any, Iterable

from openup_model import load_yaml

SURFACE_FILE = pathlib.Path(__file__).resolve().parent.parent.parent / "evaluator-surface.yml"
UNMATCHED = "unmatched"


@dataclass(frozen=True)
class Match:
    """The class a path is in. `protected` means the judged party must not write the path."""

    id: str
    protected: bool


def _configured(config: dict[str, Any], key: str) -> list[str]:
    value: Any = config
    for part in key.split("."):
        value = value.get(part) if isinstance(value, dict) else None
    if value is None:
        return []
    return [str(item) for item in (value if isinstance(value, list) else [value])]


def _patterns(entry: Any, config: dict[str, Any], sources: list[str]) -> list[str]:
    """The patterns one entry stands for, by the reading rules in the header of the file."""
    if isinstance(entry, str):
        return [entry]
    if "config" not in entry:
        return [posixpath.normpath(source) for source in sources]
    values = [posixpath.normpath(value) for value in _configured(config, entry["config"])]
    if entry["config"].startswith("traceability.perimeter"):
        return values
    return values + [value.replace("**/", "") for value in values]


class Surface:
    """The list, resolved against one project's configuration and artifact registry."""

    def __init__(self, config: dict[str, Any], sources: Iterable[str] = ()):
        document = load_yaml(SURFACE_FILE)
        listed = list(sources)
        self._classes = [
            (Match(entry["id"], bool(entry["protected"])),
             [pattern for path in entry["paths"] for pattern in _patterns(path, config, listed)])
            for entry in document["classes"]
        ]

    def classify(self, path: str) -> Match:
        """The first class with a pattern that matches `path`, or a protected `unmatched`."""
        for match, patterns in self._classes:
            if any(fnmatch.fnmatchcase(path, pattern) for pattern in patterns):
                return match
        return Match(UNMATCHED, True)
