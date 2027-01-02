"""A decision reads each thing from the cache once, and lets requests go out while it works."""
from support.explore import H

from actors.explore.snapshot import ReaderSnapshot


class Reader:
    def __init__(self):
        self.calls: list[tuple] = []
        self.name = "cache"

    def prices(self, good: str, system: str | None = None) -> list:
        self.calls.append((good, system))
        return [good]


def test_the_same_query_is_made_once_and_the_rest_of_the_reader_shows_through():
    reader = Reader()
    seen = ReaderSnapshot(reader)
    assert seen.prices("FUEL", system=H) is seen.prices("FUEL", system=H)
    seen.prices("FUEL")
    assert reader.calls == [("FUEL", H), ("FUEL", None)]
    assert seen.name == "cache" and not hasattr(seen, "jump_cooldown")


def test_what_is_worked_out_from_the_map_is_made_once_per_key():
    made: list[int] = []
    seen = ReaderSnapshot(Reader())
    assert [seen.once((H, n), lambda: made.append(1) or len(made)) for n in (1, 1, 2)] == [1, 1, 2]
