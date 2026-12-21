"""SetSite: the `Supervisor.update` change of a running extraction's site settings (modes of goods, sale, surveyor)."""
from dataclasses import dataclass, field

from actors.extraction.changes import _look_now, running_extraction
from actors.extraction.site import JETTISON, KEEP, SiteSpec
from actors.multi_ship import AllocationError
from runtime.state import BaseState

CLEAR = ("default", "none", "")  # a good's mode or backup given as one of these (or None) is cleared


def given(modes: dict[str, str | None] | None) -> dict[str, str]:
    """The modes in a request that set something (upper-case good, lower-case mode), not the ones that clear."""
    return {g.upper(): m.lower() for g, m in (modes or {}).items() if m is not None and m.lower() not in CLEAR}


@dataclass
class SetSite:
    """Change the site at `waypoint`, only what is given, from the next leg that reads it (the extractors' next
    cycle, the surveyor's next survey): `keep` / `jettison` (exactly these goods have mode keep / jettison; lists
    replace, empty clears), `goods` (good -> mode, merged; None or "default" clears the good's own mode), `backup`
    (kept good -> backup mode, merged, same clearing), `sale` (as SetSale; here and auto need `sell_at`, found by the
    caller where the site has none) and `prefer_goods` (the surveyor's goods). A refusal changes nothing."""
    waypoint: str
    keep: list[str] | None = None
    prefer_goods: list[str] | None = None
    goods: dict[str, str | None] | None = None
    backup: dict[str, str | None] | None = None
    jettison: list[str] | None = None
    sale: str | None = None
    sell_at: list[str] = field(default_factory=list)

    def __call__(self, state: BaseState) -> None:
        s = running_extraction(state)
        site = s.site_of(self.waypoint)
        if site is None:
            raise AllocationError(f"no site {self.waypoint} in extraction {s.actor_id}")
        new = self.result(site)
        site.goods, site.backup = new.goods, new.backup
        site.sale, site.sell_at, site.want_store = new.sale, new.sell_at, new.want_store
        if self.prefer_goods is not None:
            site.prefer_goods = list(dict.fromkeys(g.upper() for g in self.prefer_goods))
        _look_now(s)

    def result(self, site: SiteSpec) -> SiteSpec:
        """The site as it will be (AllocationError if its settings do not hold together)."""
        goods = dict(site.goods)
        for mode, listed in ((KEEP, self.keep), (JETTISON, self.jettison)):
            if listed is not None:
                wanted = list(dict.fromkeys(g.upper() for g in listed))
                goods = {g: m for g, m in goods.items() if m != mode} | {g: mode for g in wanted}
        both = {g.upper() for g in self.keep or []} & {g.upper() for g in self.jettison or []}
        if both:
            raise AllocationError(f"{sorted(both)} are in both keep and jettison")
        for good, mode in (self.goods or {}).items():
            if mode is None or mode.lower() in CLEAR:
                goods.pop(good.upper(), None)
        goods |= given(self.goods)
        backup = {g: m for g, m in site.backup.items() if goods.get(g) == KEEP}
        for good, mode in (self.backup or {}).items():
            backup.pop(good.upper(), None)
        backup |= given(self.backup)
        update = {"goods": goods, "backup": backup, "sell_at": site.sell_at or list(self.sell_at)}
        if self.sale is not None:
            update["sale"] = self.sale.lower()
        try:
            return SiteSpec.model_validate(site.model_dump() | update)
        except ValueError as error:
            raise AllocationError(str(error)) from error
