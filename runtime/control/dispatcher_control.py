"""DispatcherControl: the dispatcher's control API, as front ends see it."""
from typing import Any, Protocol

from runtime.control.commands import Command, CommandResult


class DispatcherControl(Protocol):
    async def execute(self, command: Command) -> CommandResult:
        """Carry out a command. Expected failures are reported as ok=False, not raised."""

    async def read(self, state: Any) -> Any:
        """Run a one-shot actor (a fetch) to its end; its final state."""

    def actors(self) -> list[dict[str, Any]]:
        """Live state of every running (incl. paused) top-level actor, JSON-ready (`Supervisor.snapshot()`)."""

    def live_states(self) -> list[Any]:
        """The live states themselves (spawned actors too): read only, on the event loop (`copy_state` what a
        thread is to read)."""

    def actor(self, actor_id: str) -> dict[str, Any] | None:
        """One top-level actor's state, live if running, else as stored (finished ones too); None if unknown."""

    def leases(self) -> list[dict[str, Any]]:
        """
        Every lease, from the persisted `leases` table joined with the cache's copy of the ship. One dict each:
        resource, ship (symbol, or None for a non-ship resource), actor_id, actor_kind, actor_paused,
        ship_data (cached Ship JSON or None), ship_fetched_at (ISO time or None).
        """

    def stalled(self, minutes: float) -> dict[str, Any]:
        """`minutes`, then `actors`: running unpaused actors that ran steps without progress for that long
        (runtime/stalled.py), `parked`: actors that wait by design (not stalled), and `ships`: ships no actor has
        held for that long ([] without a dispatcher)."""

    def automation(self) -> dict[str, Any]:
        """Automation's settings: `enabled`, `rescan_seconds`, the rule count."""

    def rules(self) -> list[dict[str, Any]]:
        """The rules in order, each with how many operations it started ([] without a dispatcher)."""

    def rule(self, rule_id: str) -> dict[str, Any] | None:
        """One rule as `rules()` gives it; None if unknown."""

    def preview(self, rule_id: str | None = None, draft: Any = None, position: int | None = None
                ) -> dict[str, Any] | None:
        """Dry run on the idle ships and targets: per ship what the rules would do; None for an unknown rule."""

    def orders(self, finished: bool = False) -> list[dict[str, Any]]:
        """Ship orders (BuyShipsOrder / buy_ships actors): running ones, with `finished` all of them; each with what
        its bought ships were handed to ([] without a dispatcher)."""

    def rescan(self, fresh: bool = True) -> None:
        """Ask the dispatcher to scan the ships now, `fresh` from the API (no-op without a dispatcher)."""

    def operations(self, finished: bool = False, internal: bool = False) -> list[dict[str, Any]]:
        """Operations (actors/operations): the running top-level actors as an operator sees them, with `finished`
        the finished ones too, `internal` the actors that are no operator kind ([] without a dispatcher)."""

    def operation(self, operation_id: str) -> dict[str, Any] | None:
        """One operation with its params, history and loans, running or finished; None if unknown."""

    def operation_sites(self, operation_id: str) -> list[dict[str, Any]] | None:
        """The sites of an operation that has them (an extraction), as its own view shows them; None if it has none."""

    def operation_kinds(self, internal: bool = False) -> list[dict[str, Any]]:
        """The operation kinds: roles, limits, run mode ([] without a dispatcher)."""

    def fleet_ships(self, state: str | None = None, operation: str | None = None,
                    system: str | None = None) -> list[dict[str, Any]]:
        """Every ship of the dispatcher's last scan with its state (idle, working, incoming, held), the operation and
        role holding it, and where it is; filters as given ([] without a dispatcher)."""

    def fleet_ship(self, symbol: str) -> dict[str, Any] | None:
        """One ship as `fleet_ships` gives it; None if the last scan does not list it."""

    def refuse_ships(self, symbols: list[str], verb: str) -> CommandResult | None:
        """None if `verb` (hold or release) may go ahead for these ships; else the refusal (`unknown_ship`,
        `ship_in_operation`, `ship_incoming`, with the requests that free them)."""
