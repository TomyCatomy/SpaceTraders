"""Transport sizing counts only what a transport will take: at a self-selling site, the goods with a transport mode."""
from types import SimpleNamespace

from actors.extract import ExtractCargoState
from actors.extraction.departure import aboard
from actors.extraction.site import SiteSpec
from actors.extraction.state import ExtractionState

AT = "X1-T-A"


def _world(sale: str, goods: dict[str, str]):
    node = ExtractCargoState(ship="M1", at=AT, cargo={"IRON_ORE": 10, "COPPER_ORE": 5, "FUEL": 3})
    leg = SimpleNamespace(finished=False, active_path=lambda: [node])
    ctx = SimpleNamespace(supervisor=SimpleNamespace(get=lambda _id: leg))
    site = SiteSpec(waypoint=AT, extractors=["M1"], want_store=False, sale=sale, sell_at=[AT], goods=goods)
    return ExtractionState(sites=[site], legs={"M1": "leg"}), ctx, site


def test_a_self_selling_site_counts_only_its_transport_goods():
    s, ctx, site = _world("here", {"COPPER_ORE": "transport"})
    assert aboard(s, ctx, "M1", site) == 5  # IRON_ORE the extractor sells itself; FUEL is kept


def test_an_auto_site_that_turned_to_the_transport_counts_everything():
    s, ctx, site = _world("auto", {})
    s.sale_view = {AT: {"using": "transport"}}
    assert aboard(s, ctx, "M1", site) == 15


def test_a_transport_site_counts_everything_but_the_kept_goods():
    s, ctx, site = _world("transport", {})
    assert aboard(s, ctx, "M1", site) == 15
