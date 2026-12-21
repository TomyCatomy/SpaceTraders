"""The cache of the sell-here world, for tests that need it beside other helpers."""
from runtime.cache import SqlFetchCache
from runtime.store import StateStore
from support.extraction import seed
from support.sell_here import sell_here_world


def sell_here_cache(store: StateStore) -> SqlFetchCache:
    return seed(SqlFetchCache(store.engine), sell_here_world())
