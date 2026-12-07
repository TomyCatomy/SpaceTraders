"""
Surveys (POST /my/ships/{ship}/survey), extractions (POST /my/ships/{ship}/extract and .../extract/survey) and ship
cooldowns (GET /my/ships/{ship}/cooldown).

A survey must later be sent back to the API *verbatim* to extract with it (POST /my/ships/{ship}/extract/survey: the
server verifies its `signature`). Parsing would reformat `expiration` (and drop fields the spec does not list yet), so
a `Survey` keeps the exact JSON object it was validated from: `to_api()` returns it. The cache stores that object too
(`surveys.data`), so a survey read back from the cache is still lossless.
"""
import copy
from datetime import datetime
from typing import Any, List

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, model_validator

from models.fleet.ship import ShipCargo, ShipCooldown

SURVEY_SIZES = ("SMALL", "MODERATE", "LARGE")  # how much can be extracted before the survey is exhausted


class SurveyDeposit(BaseModel):
    model_config = ConfigDict(extra="allow")
    symbol: str  # a trade symbol, e.g. IRON_ORE; repeated in a survey's deposits = a higher chance of that good


class Survey(BaseModel):
    model_config = ConfigDict(extra="allow")

    signature: str
    symbol: str  # the waypoint surveyed
    deposits: List[SurveyDeposit]
    expiration: datetime
    size: str  # SMALL / MODERATE / LARGE

    _raw: dict[str, Any] | None = PrivateAttr(default=None)

    @model_validator(mode="wrap")
    @classmethod
    def _keep_raw(cls, data: Any, handler):
        survey = handler(data)
        if isinstance(data, dict) and survey._raw is None:
            survey._raw = copy.deepcopy(data)
        return survey

    def to_api(self) -> dict[str, Any]:
        """The survey exactly as the API returned it, for extracting with it (falls back to a dump)."""
        if self._raw is not None:
            return copy.deepcopy(self._raw)
        return self.model_dump(mode="json", exclude_none=True)

    def goods(self) -> list[str]:
        """The deposit symbols, repeats included, in API order."""
        return [d.symbol for d in self.deposits]

    def share(self, good: str) -> float:
        """Fraction of the deposits that are `good` (0 if none): its chance per extraction."""
        goods = self.goods()
        return goods.count(good) / len(goods) if goods else 0.0


# The API's name for the cooldown object (same shape as a ship's `cooldown`).
Cooldown = ShipCooldown


class CreateSurveyResponse(BaseModel):
    cooldown: Cooldown
    surveys: List[Survey]



class ExtractionYield(BaseModel):
    symbol: str  # the good extracted
    units: int  # units placed in the hold


class Extraction(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    shipSymbol: str
    yield_: ExtractionYield = Field(alias="yield")


class ExtractResponse(BaseModel):
    """Body of extract and extract-with-survey responses."""
    extraction: Extraction
    cooldown: Cooldown
    cargo: ShipCargo
    modifiers: List[dict] = []
    events: List[dict] = []
