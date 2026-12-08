"""The LeaseTable."""
import pytest
from support.leases import S1, S2

from runtime.leases import LeaseConflict, LeaseTable


def test_unrelated_actors_cannot_share_a_resource():
    table = LeaseTable()
    table.lease("a", None, {S1})
    with pytest.raises(LeaseConflict, match="held by actor a"):
        table.lease("b", None, {S1})
    table.lease("b", None, {S2})
    assert table.snapshot() == {S1: ["a"], S2: ["b"]}


def test_ancestor_lends_to_descendants_but_siblings_conflict():
    table = LeaseTable()
    table.lease("parent", None, {S1})
    table.lease("child", "parent", {S1})
    table.lease("grandchild", "child", {S1})
    with pytest.raises(LeaseConflict):
        table.lease("sibling", "parent", {S1})


def test_lease_many_is_all_or_nothing():
    table = LeaseTable()
    with pytest.raises(LeaseConflict):
        table.lease_many([("a", "p", {S1}), ("b", "p", {S2}), ("c", "p", {S1})])
    assert table.snapshot() == {}


def test_release_and_shrinking_claims_free_resources():
    table = LeaseTable()
    table.lease("a", None, {S1, S2})
    table.lease("a", None, {S2})
    table.lease("b", None, {S1})
    table.release("a")
    table.lease("c", None, {S2})
