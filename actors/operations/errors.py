"""The refusals of the start door that the members protocol has no error for."""
from runtime.state.members import AllocationError


class RoleFull(AllocationError):
    """The role takes at most `max` ships."""
    code = "role_full"
