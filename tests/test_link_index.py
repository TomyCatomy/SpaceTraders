"""`LinkIndex`: `link_between` answers from it exactly as from a scan of the links."""
import itertools

from actors.jump import JumpLink, LinkIndex, indexed, link_between

SYSTEMS = ("X1-A", "X1-B", "X1-C")


def link(origin: str, dest: str, antimatter: int = 5_000) -> JumpLink:
    return JumpLink(origin=f"{origin}-G", dest=f"{dest}-G", antimatter=antimatter)


def test_it_finds_what_a_scan_finds_the_first_of_several_included():
    links = [link("X1-A", "X1-B", 9_000), link("X1-B", "X1-C"), link("X1-A", "X1-B", 1_000)]
    index = indexed(links)
    for a, b in itertools.product(SYSTEMS, repeat=2):
        assert link_between(index, a, b) is link_between(links, a, b)
    assert link_between(index, "X1-A", "X1-B") is links[0]  # not the cheaper, later one
    assert link_between(index, "X1-B", "X1-A") is None  # one direction only


def test_it_holds_the_same_links_and_is_not_built_twice():
    links = [link("X1-A", "X1-B"), link("X1-B", "X1-C")]
    index = indexed(links)
    assert list(index) == links and indexed(index) is index and isinstance(index, LinkIndex)
    assert not indexed([]) and link_between(indexed([]), "X1-A", "X1-B") is None
