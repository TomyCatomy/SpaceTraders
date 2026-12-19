"""Cache tables of a system: waypoints with their traits, surveys with their deposits, jump gates, constructions."""
from datetime import datetime

from sqlalchemy import Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from runtime.cache_tables.columns import UTCDateTime
from runtime.db import CacheBase


class WaypointRow(CacheBase):
    """One waypoint, from the latest list read that included it."""
    __tablename__ = "waypoints"

    symbol: Mapped[str] = mapped_column(String, primary_key=True)
    system: Mapped[str] = mapped_column(String, index=True)
    type: Mapped[str] = mapped_column(String)
    x: Mapped[int] = mapped_column(Integer)
    y: Mapped[int] = mapped_column(Integer)
    data: Mapped[str] = mapped_column(Text)  # models.systems.waypoint.Waypoint as JSON
    fetched_at: Mapped[datetime] = mapped_column(UTCDateTime)


class WaypointTraitRow(CacheBase):
    """One trait (e.g. MARKETPLACE, SHIPYARD) of a cached waypoint."""
    __tablename__ = "waypoint_traits"

    waypoint: Mapped[str] = mapped_column(String, primary_key=True)
    trait: Mapped[str] = mapped_column(String, primary_key=True, index=True)
    system: Mapped[str] = mapped_column(String, index=True)


class SurveyRow(CacheBase):
    """
    A survey of an asteroid-type waypoint (POST /my/ships/{ship}/survey). `data` is the survey object exactly as the
    API returned it: extracting with the survey must send it back verbatim. Valid until `expiration` (server time),
    or until extractions exhaust it (the API then answers 4224 and the row should be dropped).
    """
    __tablename__ = "surveys"

    signature: Mapped[str] = mapped_column(String, primary_key=True)
    waypoint: Mapped[str] = mapped_column(String, index=True)  # the survey's `symbol`
    system: Mapped[str] = mapped_column(String, index=True)
    size: Mapped[str] = mapped_column(String)  # SMALL / MODERATE / LARGE
    expiration: Mapped[datetime] = mapped_column(UTCDateTime, index=True)
    deposits: Mapped[str] = mapped_column(Text)  # JSON list of the deposit symbols, repeats included, API order
    data: Mapped[str] = mapped_column(Text)  # the raw survey JSON (models.fleet.survey.Survey.to_api())
    created_at: Mapped[datetime] = mapped_column(UTCDateTime)  # clock time of the survey request's answer


class SurveyDepositRow(CacheBase):
    """How many of a survey's deposits are one good: one row per (survey, good), for queries by good."""
    __tablename__ = "survey_deposits"

    signature: Mapped[str] = mapped_column(String, primary_key=True)
    good: Mapped[str] = mapped_column(String, primary_key=True, index=True)
    waypoint: Mapped[str] = mapped_column(String, index=True)
    system: Mapped[str] = mapped_column(String, index=True)
    count: Mapped[int] = mapped_column(Integer)  # deposits of this good in the survey
    total: Mapped[int] = mapped_column(Integer)  # all deposits of the survey
    expiration: Mapped[datetime] = mapped_column(UTCDateTime)  # copied from the survey, to filter without a join


class JumpGateRow(CacheBase):
    """A jump gate's connections (gate waypoint symbols in other systems), as last read."""
    __tablename__ = "jump_gates"

    symbol: Mapped[str] = mapped_column(String, primary_key=True)
    system: Mapped[str] = mapped_column(String, index=True)
    data: Mapped[str] = mapped_column(Text)  # models.systems.jump_gate.JumpGate as JSON
    fetched_at: Mapped[datetime] = mapped_column(UTCDateTime)


class ConstructionRow(CacheBase):
    """A construction site's materials (a gate being built), as last read or as a supply response showed them. Kept
    for views only: fetches never take it (other agents supply the site too)."""
    __tablename__ = "constructions"

    symbol: Mapped[str] = mapped_column(String, primary_key=True)
    system: Mapped[str] = mapped_column(String, index=True)
    data: Mapped[str] = mapped_column(Text)  # models.systems.jump_gate.Construction as JSON
    fetched_at: Mapped[datetime] = mapped_column(UTCDateTime)
