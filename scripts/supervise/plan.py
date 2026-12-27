"""What is run: the commands and environment of HQ and the two scripts, for one agent."""
import sys
from dataclasses import dataclass
from pathlib import Path

from scripts.common.tokens import read_token


@dataclass
class Options:
    symbol: str
    faction: str
    token_file: Path
    directory: Path  # the databases, reports and logs of this run
    port: int = 8000
    base_url: str | None = None  # the game API (None: the official one)
    startup_config: Path | None = None
    expand_config: Path | None = None
    account_token_file: Path | None = None
    env_file: str = ".env"

    @property
    def hq_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def path(self, name: str) -> Path:
        return self.directory / name

    def log(self, name: str) -> Path:
        return self.directory / "logs" / f"{name}.log"


def _python(module: str, *args: str) -> list[str]:
    return [sys.executable, "-m", module, *args]


def _optional(flag: str, value) -> list[str]:
    return [] if value is None else [flag, str(value)]


def _startup_args(o: Options) -> list[str]:
    return ["--symbol", o.symbol, "--faction", o.faction, "--token-file", str(o.token_file),
            *_optional("--base-url", o.base_url), *_optional("--account-token-file", o.account_token_file),
            "--env-file", o.env_file]


def register_argv(o: Options) -> list[str]:
    return _python("scripts.startup", *_startup_args(o), "--register-only")


def startup_argv(o: Options) -> list[str]:
    return _python("scripts.startup", *_startup_args(o), "--hq", o.hq_url,
                   "--report", str(o.path(f"startup-{o.symbol}.json")), *_optional("--config", o.startup_config))


def expand_argv(o: Options) -> list[str]:
    return _python("scripts.expand", "--hq", o.hq_url, "--report", str(o.path("expand.json")),
                   *_optional("--base-url", o.base_url), *_optional("--config", o.expand_config))


def hq_argv() -> list[str]:
    return _python("hq")


def hq_env(o: Options) -> dict[str, str]:
    """The token goes in the environment, never on a command line."""
    token = read_token(o.token_file)
    if token is None:
        raise RuntimeError(f"no agent token in {o.token_file}")
    env = {"SPACETRADERS_AGENT_TOKEN": token, "HQ_DB": str(o.path(f"run-{o.symbol}.db")), "HQ_HOST": "127.0.0.1",
           "HQ_PORT": str(o.port), "HQ_INITIAL_POLICY": '{"rules": [], "rescan_seconds": 600}'}
    return env | ({"HQ_GAME_URL": o.base_url} if o.base_url else {})
