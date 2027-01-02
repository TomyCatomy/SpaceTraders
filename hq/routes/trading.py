"""The fleet's trading settings."""
from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field

from hq.deps import Services
from hq.errors import HQError
from runtime.trade_settings import TradeSettings

router = APIRouter(prefix="/settings", tags=["settings"])


class TradingSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    min_stop_profit: int = Field(ge=0, description="credits a stop must add before a trip trades there")


def _settings(hq: Services) -> TradeSettings:
    if hq.trade_settings is None:
        raise HQError(503, "no trade settings are wired into this process", "settings_unavailable")
    return hq.trade_settings


@router.get("/trading")
def get_trading(hq: Services) -> TradingSettings:
    """The trading settings (operations with `route_trade` trade at the markets their trips visit anyway)."""
    return TradingSettings(min_stop_profit=_settings(hq).min_stop_profit())


@router.put("/trading")
def put_trading(hq: Services, body: TradingSettings) -> TradingSettings:
    """Set them (kept across restarts)."""
    _settings(hq).set_min_stop_profit(body.min_stop_profit)
    return body
