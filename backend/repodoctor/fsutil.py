"""Filesystem helpers that behave the same on Windows and POSIX."""
from __future__ import annotations

import os
import shutil
import stat
import sys
from pathlib import Path


def _clear_readonly(func, path, _exc) -> None:
    """Windows: git marks pack files read-only, which makes rmtree fail; clear the bit and retry."""
    os.chmod(path, stat.S_IWRITE)
    func(path)


def force_rmtree(path: Path) -> None:
    """Delete a directory tree, read-only files included. Raises if it cannot."""
    if not path.exists():
        return
    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=_clear_readonly)
    else:  # onerror is deprecated from 3.12 but is the only option on 3.11
        shutil.rmtree(path, onerror=_clear_readonly)
