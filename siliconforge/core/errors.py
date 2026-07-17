"""Friendly, user-facing errors.

Validation and binding failures are a junior-facing feature: every error should
say which file/field is wrong and what would fix it, in plain language.
"""

from __future__ import annotations


class SFError(Exception):
    """Base error. ``str(e)`` is always safe to show a user."""


class LoadError(SFError):
    """A YAML file failed to load or validate."""

    def __init__(self, path: str, detail: str):
        self.path = path
        self.detail = detail
        super().__init__(f"{path}: {detail}")


class BindError(SFError):
    """Parameter binding failed (missing/invalid values)."""


class RenderError(SFError):
    """Script rendering failed."""


class RunError(SFError):
    """Run directory lifecycle failure (generate/ingest)."""
