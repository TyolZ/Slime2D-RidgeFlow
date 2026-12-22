# SPDX-FileCopyrightText: 2026 TyolZ
# SPDX-License-Identifier: GPL-3.0-or-later
# See PROJECT.txt for credits and LICENSE.txt for the full license.
"""Bounded local diagnostics. Do not include exception text or user data."""
import re

_seen = set()


def report(operation, exc=None, cfg=None):
    """Use constant operation names, a generated group number and an error type."""
    try:
        gid = getattr(cfg, "gid", "")
    except (ReferenceError, RuntimeError):
        gid = ""
    group = gid if isinstance(gid, str) and re.fullmatch(r"G[0-9]{2,6}", gid) else "-"
    code = type(exc).__name__ if exc is not None else "Warning"
    key = (operation, group, code)
    if key in _seen or len(_seen) >= 128:
        return
    _seen.add(key)
    print(f"[Slime2D][{group}][{operation}] {code}")


def clear():
    _seen.clear()
