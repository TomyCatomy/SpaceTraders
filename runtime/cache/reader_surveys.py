"""CacheReader's survey queries."""
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from runtime.cache.reader_markets import _MarketReader
from runtime.cache.store_systems import _survey_view
from runtime.cache.views import SIZE_RANK, SurveyView, WaypointYield, survey_rank
from runtime.cache_tables import (
    SurveyDepositRow,
    SurveyRow,
)


class _SurveyReader(_MarketReader):
    """Queries over the surveys: valid ones, the best one for a good, and what a waypoint yields."""

    def surveys(self, waypoint: str | None = None, system: str | None = None, good: str | None = None,
                valid_at: datetime | None = None) -> list[SurveyView]:
        """
        Cached surveys still valid at `valid_at` (expiring after it; None: the real current time; pass the actor's
        clock time, plus a margin if the survey must last a while), optionally only of `waypoint` / `system` / with
        at least one deposit of `good`. With `good`: best first (`survey_rank`: share of the good, size, expiration);
        without: by waypoint, then size and expiration.
        """
        query = _survey_query(waypoint, system, good, datetime.now(UTC) if valid_at is None else valid_at)
        with Session(self.engine) as session:
            views = [_survey_view(row) for row in session.scalars(query)]
        if good is not None:
            return sorted(views, key=lambda v: survey_rank(v, good))
        return sorted(views, key=lambda v: (v.waypoint, survey_rank(v, None)))

    def survey(self, signature: str) -> SurveyView | None:
        """One cached survey, expired or not."""
        with Session(self.engine) as session:
            row = session.get(SurveyRow, signature)
            return None if row is None else _survey_view(row)

    def best_survey(self, waypoint: str, good: str, now: datetime | None = None) -> SurveyView | None:
        """The valid survey of `waypoint` with the highest share of `good` (then the larger, then the longer valid)."""
        found = self.surveys(waypoint=waypoint, good=good, valid_at=now)
        return found[0] if found else None

    def waypoint_yield(self, system: str, good: str, now: datetime | None = None) -> list[WaypointYield]:
        """
        Per waypoint of `system`, what its valid cached surveys promise of `good`, best first (by `score`, then
        `best_share`): which waypoints hold a lot of the good. Waypoints without such a survey are not listed (not
        surveyed, or surveyed without finding it).
        """
        by_waypoint: dict[str, list[SurveyView]] = {}
        for view in self.surveys(system=system, good=good, valid_at=now):
            by_waypoint.setdefault(view.waypoint, []).append(view)
        out = [_waypoint_yield(system, good, waypoint, views) for waypoint, views in by_waypoint.items()]
        return sorted(out, key=lambda y: (-y.score, -y.best_share, y.waypoint))

    def survey_count(self, waypoint: str | None = None, system: str | None = None,
                     goods: list[str] | None = None, valid_at: datetime | None = None) -> int:
        """Valid surveys (see `surveys`) of `waypoint` / `system` with a deposit of any of `goods` (all if empty)."""
        if not goods:
            return len(self.surveys(waypoint, system, valid_at=valid_at))
        signatures = {v.signature for good in goods for v in self.surveys(waypoint, system, good, valid_at)}
        return len(signatures)


def _survey_query(waypoint: str | None, system: str | None, good: str | None, valid_at: datetime):
    query = select(SurveyRow).where(SurveyRow.expiration > valid_at)
    if waypoint is not None:
        query = query.where(SurveyRow.waypoint == waypoint)
    if system is not None:
        query = query.where(SurveyRow.system == system)
    if good is not None:
        query = query.where(SurveyRow.signature.in_(
            select(SurveyDepositRow.signature).where(SurveyDepositRow.good == good)))
    return query


def _waypoint_yield(system: str, good: str, waypoint: str, views: list[SurveyView]) -> WaypointYield:
    best = views[0]  # surveys() ranks them
    return WaypointYield(
        waypoint=waypoint, system=system, good=good, surveys=len(views),
        deposits=sum(v.count(good) for v in views), best_share=best.share(good), best_signature=best.signature,
        score=sum(v.share(good) * SIZE_RANK.get(v.size, 1) for v in views))
