"""The `sites` param of an extraction start: only the keys the job reads are accepted (pure)."""
from typing import Any

from runtime.state.members import AllocationError

# `store` / `want_store`: still named by older settings; the job ignores them.
SITE_KEYS = frozenset({
    "waypoint", "mode", "sale", "drift", "extractor", "extractors", "store", "want_store", "surveyor", "surveys",
    "prefer_goods", "goods", "backup", "keep", "jettison", "min_value", "sell_here"})


class BadArguments(AllocationError):
    """A start names a field the kind does not take."""
    code = "bad_arguments"


def check_site_specs(params: dict[str, Any]) -> None:
    """Refuse a site spec with a key the extraction job would silently drop, naming the field and the valid ones."""
    for index, spec in enumerate(params.get("sites") or []):
        unknown = sorted(set(spec) - SITE_KEYS)
        if unknown:
            raise BadArguments(f"sites[{index}]: unknown field(s) {unknown}; a site takes {sorted(SITE_KEYS)}")
