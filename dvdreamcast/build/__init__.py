"""The conversion engine: Project -> Dreamcast disc image (docs/ARCHITECTURE.md)."""
from __future__ import annotations
from ..media import Cancelled, MediaError


class BuildError(MediaError):
    """The build cannot go on; the message is written for the user."""


def estimate(project):
    """Fast plan (no conversion): results.Estimate."""
    from . import plan
    return plan.estimate(project)


def build(project, work_dir, progress=None, cancel=None):
    """Convert everything and write the disc image(s): results.BuildResult. Raises BuildError / Cancelled."""
    from . import engine
    return engine.build(project, work_dir, progress, cancel)


__all__ = ["BuildError", "Cancelled", "build", "estimate"]
