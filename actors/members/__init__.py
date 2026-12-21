"""
The generic members control: ships join, leave and move within any running operation through the members protocol
of its state (`BaseState.members` / `roles` / `check_add_members` / `add_members` / `pick_members` /
`remove_members` / `move_members`, runtime/state/protocol.py), so neither the dispatcher nor HQ branches on the kind.
`MultiShipControl` and `ExtractionControl` are typed facades over it.
"""
from actors.members.control import MembersControl
from actors.members.loans import ReleaseLoans
from actors.members.release import release_copy

__all__ = ["MembersControl", "ReleaseLoans", "release_copy"]
