"""48 hours of credit movements behind the fleet as it is now: trade, extraction, gate, contracts, ships, jumps."""
import random
from datetime import datetime, timedelta

from runtime.cache import SqlFetchCache
from scripts.ui_demo.history.entries import Book
from scripts.ui_demo.history.streams import contracts, extraction, gate, jumps, purchases, trade


def seed_ledger(cache: SqlFetchCache, now: datetime, operations: dict[str, str]) -> None:
    book = Book(random.Random(7), now - timedelta(hours=48), now - timedelta(minutes=1))
    trade(book, operations["trade"], "trade", ["F", "10", "11"], 22)
    trade(book, "h-trade-1", "trade", ["10"], 36, until=23)
    extraction(book, operations["extraction"], ["E", "A", "B"], 17)
    extraction(book, "h-extract-1", ["7"], 27, until=22)
    gate(book, operations["gate"], ["13", "14"], 9)
    contracts(book, operations["contract"])
    purchases(book)
    jumps(book, operations["scout_far"])
    cache.note_ledger(sorted(book.entries, key=lambda e: e["at"]), now)
