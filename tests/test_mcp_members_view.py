"""The compact member rows of the MCP `operation_ships` tool: lent ships say who lent them or has them."""
from mcp_server import views


def test_member_rows_are_compact_and_show_the_lender_or_the_borrower():
    rows = views.members([
        {"ship": "A", "role": "buyer", "site": None, "lent": True, "lent_from": "pool1", "state": "working",
         "eligible_at": "x", "location": {"waypoint": "X1-T-A1", "system": "X1-T"}},
        {"ship": "B", "role": "ship", "lent": True, "lent_to": "gate1", "state": "working", "location": None},
        {"ship": "C", "role": "buyer", "lent": False, "state": "idle"}])
    assert rows[0] == {"ship": "A", "role": "buyer", "site": None, "lent_from": "pool1", "lent_to": None,
                       "state": "working", "at": "X1-T-A1"}
    assert rows[1]["lent_to"] == "gate1" and rows[1]["lent_from"] is None and rows[1]["at"] is None
    assert "lent_from" not in {k for k, v in rows[2].items() if v is not None}
