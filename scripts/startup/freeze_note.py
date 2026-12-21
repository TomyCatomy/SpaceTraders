"""The `frozen` Decision: logged when the world enters or leaves the frozen state, never on every tick."""
from scripts.startup.observe_freeze import Freeze
from scripts.startup.progress import Progress


def note_freeze(progress: Progress, freeze: Freeze | None, now) -> str | None:
    """Update `progress.frozen` / `freeze_since` from this tick's reading; the Decision text on a change, else None.
    The first reading that is not frozen is no change (the state starts as `None`, unknown)."""
    if freeze is None or freeze.checked == 0:
        return None  # nothing to judge by (no market read often enough): keep the state
    if freeze.frozen == bool(progress.frozen):
        progress.frozen = freeze.frozen
        return None
    progress.frozen = freeze.frozen
    progress.freeze_since = now if freeze.frozen else None
    return f"frozen: {str(freeze.frozen).lower()} ({freeze.text()})"
