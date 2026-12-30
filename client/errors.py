"""
SpaceTraders error codes (from GET /v2/error-codes) and which ones are permanent.

Permanent means retrying the same request cannot succeed, even after re-reading the ship: missing equipment, not
enough credits or fuel, an invalid destination, a bad token. Errors caused by our view of the ship being stale (in
transit, not docked, not in orbit, on cooldown, already there) are *not* permanent: the runner reconciles and the
retry usually succeeds or finishes the step.
"""
import httpx

INSUFFICIENT_CREDITS = 4600  # MarketTradeInsufficientCreditsError
INSUFFICIENT_FUEL = 4203  # ShipInsufficientFuelError: permanent for the request, but a replan may find a fuel stop
COOLDOWN_CONFLICT = 4000  # CooldownConflictError (409): the ship's reactor is cooling down; wait and retry
SURVEY_VERIFICATION = 4220  # ShipSurveyVerificationError: the survey sent with an extract is not a valid survey
SURVEY_EXPIRED = 4221  # ShipSurveyExpirationError
SURVEY_EXHAUSTED = 4224  # ShipSurveyExhaustedError: extracted from too often (its size decides how often)
# An extract with a survey that failed with one of these will never work with that survey: drop it from the cache
# (`SqlFetchCache.drop_survey(signature)`) and extract with another one.
SURVEY_UNUSABLE_CODES: frozenset[int] = frozenset({SURVEY_VERIFICATION, SURVEY_EXPIRED, SURVEY_EXHAUSTED})
SURVEY_WRONG_WAYPOINT = 4270  # ShipExtractInvalidSurveyLocationError: the survey is of another waypoint (not dropped)

# Mining and cargo. None of these is permanent: each comes from a stale view of a hold, a position or the waypoint.
CARGO_EXCEEDS_LIMIT = 4217  # ShipCargoExceedsLimitError: the (receiving) hold has no room for that many units
CARGO_MISSING = 4218  # ShipCargoMissingError: the ship does not hold that good
CARGO_UNIT_COUNT = 4219  # ShipCargoUnitCountError: it holds fewer units than asked for
CARGO_FULL = 4228  # ShipCargoFullError: extracting into a full hold
TRANSFER_LOCATION = 4234  # ShipTransferLocationConflict: the receiver is not at the same waypoint (left, in transit)
TRANSFER_DOCKED_ORBIT = 4271  # ShipTransferDockedOrbitConflict: one ship docked, the other in orbit
EXTRACT_DESTABILIZED = 4253  # ShipExtractDestabilizedError: the waypoint is over-mined for now; it recovers
# A transfer that failed with one of these failed because of the receiving ship's position or hold: look again
# (re-read both ships) rather than retry the same request.
TRANSFER_TARGET_CODES: frozenset[int] = frozenset({CARGO_EXCEEDS_LIMIT, TRANSFER_LOCATION, TRANSFER_DOCKED_ORBIT})

PERMANENT_ERROR_CODES: frozenset[int] = frozenset({
    3200,  # ResetError: the universe was reset; every token and symbol is gone
    4001,  # WaypointNoAccessError
    *range(4100, 4117),  # token and account errors
    4201,  # NavigateInvalidDestinationError
    4202,  # NavigateOutsideSystemError
    4203,  # NavigateInsufficientFuelError
    4205,  # ShipExtractInvalidWaypointError
    4206,  # ShipExtractPermissionError
    4215,  # ShipMissingSensorArraysError
    4216,  # PurchaseShipCreditsError
    4222,  # ShipSurveyWaypointTypeError: this waypoint cannot be surveyed
    4231, 4232, 4233,  # transfer: receiving ship not found / another agent's / the same ship
    4235,  # WarpInsideSystemError
    4237, 4238, 4239, 4240, 4241, 4242, 4243,  # missing refinery / surveyor / warp drive / processor / lasers
    4245,  # PurchaseShipNotPresentError
    4246,  # ShipMountNoShipyardError
    4247,  # ShipMissingMountError
    4248,  # ShipMountInsufficientCreditsError
    4249, 4250, 4251, 4252,  # missing power / slots / mounts / crew
    4254, 4255, 4256,  # invalid jump origin / waypoint, origin under construction
    4257, 4258,  # missing gas processor / siphons
    4259, 4260,  # siphon invalid waypoint / permission
    4261,  # WaypointNoYieldError: nothing to extract here
    4262,  # ShipJumpDestinationUnderConstructionError
    4263, 4264,  # scrap / repair need a shipyard trait
    4265,  # AgentInsufficientCreditsError
    4266, 4267, 4268,  # module: no shipyard / not installed / insufficient credits
    4500,  # AcceptContractNotAuthorizedError
    4503,  # ContractDeadlineError
    4506,  # ContractNotAuthorizedError
    4508,  # ShipDeliverTermsError
    4510,  # ShipDeliverInvalidLocationError
    4511,  # ExistingContractError: negotiating while a contract is open (a crashed negotiate is reconciled first)
    4600,  # MarketTradeInsufficientCreditsError
    4601,  # MarketTradeNoPurchaseError
    4602,  # MarketTradeNotSoldError
    4604,  # MarketTradeUnitLimitError
    4605,  # ShipNotAvailableForPurchaseError
    4700,  # WaypointNoFactionError
    4802,  # ShipConstructionInvalidLocationError
})


#: MarketTradeInsufficientCreditsError: permanent for the same request, but the credits come back.
INSUFFICIENT_CREDITS = 4600


#: Answers that say the server (or a proxy on the way) is busy or down, not that the request is wrong.
TRANSIENT_STATUSES: frozenset[int] = frozenset({429, 502, 503, 504})


def is_transient_error(error: BaseException) -> bool:
    """A failure of the way to the server (timeout, connection, proxy, busy server), which passes on its own: retried
    for as long as it lasts, never counted against an actor."""
    if isinstance(error, (httpx.TimeoutException, httpx.NetworkError, httpx.ProxyError, httpx.RemoteProtocolError)):
        return True
    return isinstance(error, httpx.HTTPStatusError) and error.response.status_code in TRANSIENT_STATUSES


def error_code(error: BaseException) -> int | None:
    """The SpaceTraders error code of a failed request (`{"error": {"code": ...}}`), if there is one."""
    if not isinstance(error, httpx.HTTPStatusError):
        return None
    try:
        code = error.response.json()["error"]["code"]
    except (ValueError, KeyError, TypeError):
        return None
    return code if isinstance(code, int) else None


def is_permanent_error(error: BaseException) -> bool:
    return error_code(error) in PERMANENT_ERROR_CODES
