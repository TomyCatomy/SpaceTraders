"""
Resource leases: at most one actor commands a given ship (or any other named resource) at a time.

A state declares what it needs by overriding `BaseState.claims()`, e.g. `{ship_lease(self.ship)}`. A top-level
actor holds the union of the claims of its whole tree (itself and the sub-actors it has `Call`ed), so a called
sub-actor uses its caller's lease. The Supervisor keeps a `LeaseTable` and checks it:
- when an actor is added (`add()` raises `LeaseConflict`),
- when children are spawned (the spawning node fails at once),
- after every step whose outcome changes the tree's claims, e.g. a `Call` of a sub-actor for another ship (the step
  is discarded and the node fails at once, before the sub-actor makes any request).

Two actors may claim the same resource only if one is an ancestor of the other through `parent_id`: a parent that
spawns a child for its own ship is waiting while the child runs, so the lease is effectively lent to the child.

The table is in memory (the fast checker). The store also persists each unfinished top-level actor's claims in the
`leases` table, written in the same transaction as its state (runtime/store.py), so the two always agree; that table
is for queries and joins. On resume the Supervisor rebuilds this table from the unfinished actors.

Rule for actors: put a resource into the state in one step and use it from the next one, so it is leased before the
first request touches it.
"""


SHIP_PREFIX = "ship:"


def ship_lease(symbol: str) -> str:
    return f"{SHIP_PREFIX}{symbol}"


def contract_lease(contract_id: str) -> str:
    return f"contract:{contract_id}"


class LeaseConflict(Exception):
    """An actor claimed a resource that an unrelated actor holds."""


class LeaseTable:
    def __init__(self) -> None:
        self._claims: dict[str, frozenset[str]] = {}
        self._parents: dict[str, str | None] = {}

    def lease(self, actor_id: str, parent_id: str | None, claims: set[str] | frozenset[str]) -> None:
        """Make `claims` the leases of `actor_id`, or raise LeaseConflict and change nothing."""
        claims = frozenset(claims)
        conflicts = self.conflicts(actor_id, parent_id, claims)
        if conflicts:
            resource, holder = conflicts[0]
            raise LeaseConflict(f"{resource} is held by actor {holder}")
        self._parents[actor_id] = parent_id
        self._claims[actor_id] = claims

    def conflicts(self, actor_id: str, parent_id: str | None,
                  claims: set[str] | frozenset[str]) -> list[tuple[str, str]]:
        """(resource, holder) pairs that would make `lease(actor_id, parent_id, claims)` fail; changes nothing."""
        lineage = self._lineage(parent_id) | {actor_id}
        out = []
        for resource in sorted(claims):
            for holder in self.holders(resource):
                if holder in lineage or actor_id in self._lineage(self._parents.get(holder)):
                    continue  # an ancestor lending to a descendant, or the actor itself
                out.append((resource, holder))
        return out

    def lease_many(self, actors: list[tuple[str, str | None, set[str]]]) -> None:
        """Lease several actors (e.g. spawned siblings) all or nothing."""
        done = []
        try:
            for actor_id, parent_id, claims in actors:
                self.lease(actor_id, parent_id, claims)
                done.append(actor_id)
        except LeaseConflict:
            for actor_id in done:
                self.release(actor_id)
            raise

    def release(self, actor_id: str) -> None:
        self._claims.pop(actor_id, None)
        self._parents.pop(actor_id, None)

    def holders(self, resource: str) -> list[str]:
        return [actor_id for actor_id, claims in self._claims.items() if resource in claims]

    def snapshot(self) -> dict[str, list[str]]:
        """resource -> actors holding it (more than one only when lent from ancestor to descendant)."""
        out: dict[str, list[str]] = {}
        for actor_id, claims in self._claims.items():
            for resource in claims:
                out.setdefault(resource, []).append(actor_id)
        return out

    def _lineage(self, actor_id: str | None) -> set[str]:
        """`actor_id` and its ancestors, as far as they are known."""
        seen: set[str] = set()
        while actor_id is not None and actor_id not in seen:
            seen.add(actor_id)
            actor_id = self._parents.get(actor_id)
        return seen
