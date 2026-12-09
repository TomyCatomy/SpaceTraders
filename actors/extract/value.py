"""What an extraction is worth: a survey's expected value per unit, and the best valid survey by it (pure)."""
from typing import Any, Iterable

SIZE_WEIGHT = {"SMALL": 1, "MODERATE": 2, "LARGE": 3}  # how many extractions a survey lasts, relatively


def survey_value(deposits: list[str], values: dict[str, float]) -> float:
    """Expected value per unit extracted with a survey: each deposit equally likely (repeats count)."""
    return sum(values.get(d, 0.0) for d in deposits) / len(deposits) if deposits else 0.0


def best_by_value(views: Iterable[Any], values: dict[str, float]) -> Any | None:
    """The survey (a SurveyView) with the highest expected value, then the larger, then the longer valid. Without
    values, the first one. None if none has a positive value."""
    views = list(views)
    if not values:
        return views[0] if views else None
    ranked = sorted(views, key=lambda v: (-survey_value(v.deposits, values), -SIZE_WEIGHT.get(v.size, 1),
                                          -v.expiration.timestamp(), v.signature))
    return ranked[0] if ranked and survey_value(ranked[0].deposits, values) > 0 else None


def weighted_value(views: Iterable[Any], values: dict[str, float]) -> float:
    """Expected value per unit over a waypoint's valid surveys, each weighted by how long it lasts (SIZE_WEIGHT):
    what extracting there draws on average while the surveys last."""
    pairs = [(survey_value(v.deposits, values), SIZE_WEIGHT.get(v.size, 1)) for v in views]
    weight = sum(w for _, w in pairs)
    return sum(value * w for value, w in pairs) / weight if weight else 0.0
