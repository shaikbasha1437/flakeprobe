"""Exception types raised by flakeprobe."""

from __future__ import annotations


class FlakeprobeError(Exception):
    """Base class for errors that should be shown to the user without a traceback."""


class ReportError(FlakeprobeError):
    """A report file could not be read or is not JUnit XML."""


class FetchError(FlakeprobeError):
    """Pulling artifacts from GitHub Actions failed."""
