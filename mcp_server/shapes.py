"""The two shapes of a `ships` argument (ROLE -> entries, or a list with `role`/`site`); `site` for `waypoint`."""
import json
from typing import Any

from mcp.server.mcpserver.exceptions import ToolError

from mcp_server.entries import Entry, plain


def _refuse(error: str) -> ToolError:
    return ToolError(json.dumps({"ok": False, "code": "bad_arguments", "error": error}))


def by_role(ships: dict[str, list[Entry]] | list[Entry], role: str | None) -> dict[str, list[Any]]:
    """`role -> entries` from either shape; a plain list needs `role`."""
    if isinstance(ships, dict):
        return {r: list(v) for r, v in plain(ships).items()}
    if role is None:
        raise _refuse("`ships` as a list needs `role`; or give ships={ROLE: [...]} (roles: operation_kinds)")
    return {role: plain(list(ships))}


def add_bodies(ships: dict[str, list[Entry]] | list[Entry] | None, role: str | None, site: str | None,
               mode: str | None) -> list[dict[str, Any]]:
    """The `POST /operations/{id}/ships` bodies of an `add_ships` call: one per (role, site, mode); symbols and
    `{ship, site, mode}` entries are shipped, `{buy}` entries go to `buy`."""
    if ships is None:
        return [{k: v for k, v in {"role": role, "site": site, "mode": mode}.items() if v is not None}]
    groups: dict[tuple[str | None, str | None, str | None], dict[str, list[Any]]] = {}
    grouped = plain(ships) if isinstance(ships, dict) else {role: plain(list(ships))}
    for r, entries in grouped.items():
        for entry in entries:
            if isinstance(entry, dict) and "buy" in entry:
                key, field, item = (r, site, mode), "buy", entry["buy"]
            elif isinstance(entry, dict):
                key, field, item = (r, entry.get("site") or site, entry.get("mode") or mode), "ships", entry["ship"]
            else:
                key, field, item = (r, site, mode), "ships", entry
            groups.setdefault(key, {}).setdefault(field, []).append(item)
    return [{k: v for k, v in {"role": r, "site": s, "mode": m, **lists}.items() if v is not None}
            for (r, s, m), lists in groups.items()]


def start_ships(ships: dict[str, list[Entry]] | list[Entry], role: str | None, site: str | None) -> dict[str, Any]:
    """`role -> entries` of a start; a plain list gets `role`, and `site` for the symbols without one."""
    grouped = by_role(ships, role)
    if site is not None and not isinstance(ships, dict):
        grouped = {r: [{"ship": e, "site": site} if isinstance(e, str) else e for e in v] for r, v in grouped.items()}
    return grouped


def site_of(waypoint: str | None, site: str | None) -> str:
    """The waypoint of `set_site_sale`: `site` is an alias; a clear error otherwise."""
    if waypoint and site and waypoint != site:
        raise _refuse(f"`waypoint` {waypoint} and `site` {site} differ: give one (the site's waypoint)")
    if not (waypoint or site):
        raise _refuse("give `waypoint`: the site's waypoint, one of operation_sites (`site` is accepted too)")
    return waypoint or site or ""
