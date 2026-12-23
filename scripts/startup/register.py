"""Registering the new agent, once: its token goes into a file (mode 0600) and is never printed or logged."""
import os
from pathlib import Path

import httpx
from pydantic import BaseModel

# The approved exception to "HQ only": registering comes before there is an agent for HQ to run.
from client.client import API_BASE_URL
from client.httpx_wrapping.internal_client import InternalClient

ACCOUNT_TOKEN_VARIABLE = "SPACETRADERS_ACCOUNT_TOKEN"


class Registration(BaseModel):
    """The body of `POST /register`."""
    symbol: str
    faction: str


class Registered(BaseModel):
    """Only the token of the answer (`RegisterAgentResponse` has the rest): the agent exists once the server answered,
    so a field the full model would reject must not lose its token."""
    token: str


class RegistrationError(RuntimeError):
    """Registering failed; the message never holds a token."""


def read_env_file(path: str | Path) -> dict[str, str]:
    """`KEY=value` lines of a dotenv file ({} if it does not exist)."""
    path = Path(path)
    if not path.is_file():
        return {}
    pairs = (line.strip().split("=", 1) for line in path.read_text().splitlines()
             if "=" in line and not line.strip().startswith("#"))
    return {key.strip(): value.strip().strip("'\"") for key, value in pairs}


def account_token(token_file: str | None, env_file: str, environ: dict[str, str] | None = None) -> str | None:
    """The account token (needed to register): from `token_file`, else SPACETRADERS_ACCOUNT_TOKEN in the environment,
    else in `env_file`."""
    if token_file:
        return Path(token_file).read_text().strip() or None
    env = os.environ if environ is None else environ
    return env.get(ACCOUNT_TOKEN_VARIABLE) or read_env_file(env_file).get(ACCOUNT_TOKEN_VARIABLE) or None


def read_token(path: Path) -> str | None:
    """The agent token saved by an earlier run (None: not registered yet)."""
    return (path.read_text().strip() or None) if path.is_file() else None


async def ensure_agent_token(path: Path, symbol: str, faction: str, account: str | None, *,
                             transport: httpx.AsyncBaseTransport | None = None, base_url: str = API_BASE_URL) -> str:
    """
    The agent token: read from `path` if an earlier run saved one (a restart: nothing is registered again), else
    `POST /register` with the account token as Bearer and save the answer's token to `path` (created 0600, never
    overwritten). A crash between the answer and the write loses the agent: registering the same symbol again then
    fails (4111), and a new symbol is needed.
    """
    saved = read_token(path)
    if saved is not None:
        return saved
    if not account:
        raise RegistrationError(f"{path} does not exist and no account token was given ({ACCOUNT_TOKEN_VARIABLE} "
                                f"or --account-token-file): cannot register {symbol}")
    async with httpx.AsyncClient(base_url=base_url, transport=transport) as http:
        internal = InternalClient(http)
        internal.set_auth_token(account)
        try:
            response = await internal.post(Registered, "/register", Registration(symbol=symbol, faction=faction))
        except httpx.HTTPStatusError as error:
            raise RegistrationError(f"registering {symbol} ({faction}) failed: HTTP {error.response.status_code} "
                                    f"{_api_message(error.response)}") from None
    write_token(path, response.token)
    return response.token


def write_token(path: Path, token: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(token + "\n")


def _api_message(response: httpx.Response) -> str:
    try:
        error = response.json().get("error", {})
        return f"{error.get('code')}: {error.get('message')}"
    except ValueError:
        return ""
