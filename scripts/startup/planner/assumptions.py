"""The planner's guesses: what `Rates` does not measure."""

DT = 0.25  # h: one simulation step
HORIZON = 168.0  # h: a gate not complete by then has no forecast
BUYER_UNITS = 40  # units one gate buyer hauls per trip
BUYER_TRIP = 0.25  # h: its round trip, market to gate and back
SHUTTLE_UNITS = 80.0  # input units per hour one feed shuttle delivers (40 units per half-hour round trip)
TRADER_PRICE = 135_000
SHUTTLE_PRICE = 110_000
