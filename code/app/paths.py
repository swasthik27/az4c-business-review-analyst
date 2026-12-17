"""Safe handling of file names and paths that come from outside the code."""
from __future__ import annotations

import re
from pathlib import Path

from app.errors import UnsafePathError

_SAFE_ID = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9._-]{0,62}[A-Za-z0-9_-])?")
_WINDOWS_RESERVED = {"con", "prn", "aux", "nul"} | {f"{p}{n}" for p in ("com", "lpt") for n in range(1, 10)}


def safe_identifier(value: str) -> str:
    """Return the value if it can be used as a file name everywhere; otherwise raise."""
    if not isinstance(value, str) or not _SAFE_ID.fullmatch(value) or ".." in value:
        raise UnsafePathError(f"Not a safe identifier: {value!r}")
    if value.split(".")[0].lower() in _WINDOWS_RESERVED:
        raise UnsafePathError(f"Reserved file name: {value!r}")
    return value


def safe_join(root: Path, *parts: str) -> Path:
    """Join parts under root, refusing anything that resolves outside it."""
    root = root.resolve()
    path = root.joinpath(*parts).resolve()
    if path == root or not path.is_relative_to(root):
        raise UnsafePathError(f"Path leaves {root}: {'/'.join(parts)!r}")
    return path
