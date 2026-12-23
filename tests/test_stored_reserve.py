"""State stored before reserves were removed still loads: its `credit_reserve` is dropped."""
import pytest
from pydantic import ValidationError

from actors.automation.targets import Target, TargetSpec
from actors.operations.pending import stored_detail

OLD = {"ship_type": "SHIP_LIGHT_HAULER", "credit_reserve": 20_000}


def test_a_stored_target_and_queued_buy_drop_the_reserve_but_new_requests_are_refused():
    assert Target.model_validate({"ships": 2, "buy": OLD}).buy.ship_type == "SHIP_LIGHT_HAULER"
    assert stored_detail({"type": "SHIP_LIGHT_HAULER", "count": 2, "credit_reserve": 0}).count == 2
    with pytest.raises(ValidationError):
        TargetSpec.model_validate({"ships": 2, "buy": OLD})
