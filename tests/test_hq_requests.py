"""HQ: request usage views (/requests, /requests/endpoints, /requests/summary) and the recorded totals in /health."""
from support.hq import running_hq

from runtime.store import StateStore


async def test_requests_series_counts_what_the_dispatcher_sent():
    async with running_hq(with_scheduler=True) as hq:
        body = (await hq.http.get("/requests", params={"minutes": 5})).json()
        assert len(body["minutes"]) == 5 and body["total"]["requests"] >= 1
        assert sum(m["requests"] for m in body["minutes"]) == body["total"]["requests"]
        assert body["total"]["rate_limited"] == 0


async def test_endpoints_are_templates_and_sum_to_the_total():
    async with running_hq(with_scheduler=True) as hq:
        endpoints = (await hq.http.get("/requests/endpoints")).json()
        assert ("GET", "/my/ships") in {(e["method"], e["endpoint"]) for e in endpoints}
        assert not any("SHIP-" in e["endpoint"] for e in endpoints)
        assert abs(sum(e["share"] for e in endpoints) - 1) < 1e-9
        only = (await hq.http.get("/requests/endpoints", params={"source": "dispatcher"})).json()
        assert only and sum(e["requests"] for e in only) <= sum(e["requests"] for e in endpoints)
        assert (await hq.http.get("/requests/endpoints", params={"source": "nobody"})).json() == []


async def test_summary_reports_the_limit_share_and_sources():
    async with running_hq(with_scheduler=True) as hq:
        summary = (await hq.http.get("/requests/summary", params={"minutes": 10})).json()
        assert summary["requests"] >= 1 and summary["limit_per_minute"] == 120.0
        assert summary["limit_share_peak"] == summary["per_minute_peak"] / 120
        assert "dispatcher" in summary["by_source"] and summary["by_status"].get("2xx", 0) >= 1
        assert summary["wait_p95_at_most"] == 1.0
        half = (await hq.http.get("/requests/summary", params={"rate_limit": 1})).json()
        assert half["limit_per_minute"] == 60.0
        assert (await hq.http.get("/requests/summary", params={"minutes": 0})).status_code == 422


async def test_usage_survives_an_hq_restart_and_shows_in_health():
    store = StateStore.in_memory()
    async with running_hq(with_scheduler=True, store=store) as hq:
        first = (await hq.http.get("/health")).json()["scheduler"]["recorded"]["requests"]
    async with running_hq(with_scheduler=True, store=store) as hq:
        health = (await hq.http.get("/health")).json()["scheduler"]
        assert health["recorded"]["requests"] > first >= 1  # the first run's requests, flushed on exit, plus these
        assert health["recorded"]["requests"] > health["sent"]  # `sent` counts only this process


async def test_without_recording_the_views_answer_404():
    async with running_hq() as hq:
        assert (await hq.http.get("/requests")).status_code == 404
        assert (await hq.http.get("/requests/summary")).status_code == 404
