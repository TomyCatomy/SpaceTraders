"""Reading tokens: the agent token file a run saved, and dotenv files. Tokens are never printed or logged."""
from pathlib import Path


def read_env_file(path: str | Path) -> dict[str, str]:
    """`KEY=value` lines of a dotenv file ({} if it does not exist)."""
    path = Path(path)
    if not path.is_file():
        return {}
    pairs = (line.strip().split("=", 1) for line in path.read_text().splitlines()
             if "=" in line and not line.strip().startswith("#"))
    return {key.strip(): value.strip().strip("'\"") for key, value in pairs}


def read_token(path: Path) -> str | None:
    """The agent token saved by an earlier run (None: not registered yet)."""
    return (path.read_text().strip() or None) if path.is_file() else None
