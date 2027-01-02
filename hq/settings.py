"""HQ settings, read from environment variables (and the agent token from `.env` if it is not in the environment)."""
import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from client.client import API_BASE_URL

TOKEN_VARIABLE = "SPACETRADERS_AGENT_TOKEN"


def read_env_file(path: str | Path) -> dict[str, str]:
    """`KEY=value` lines of a dotenv file ({} if it does not exist)."""
    path = Path(path)
    if not path.is_file():
        return {}
    out = {}
    for line in path.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            out[key.strip()] = value.strip().strip("'\"")
    return out


def ranked_from(environ: dict[str, str] | None = None) -> bool:
    return (os.environ if environ is None else environ).get("HQ_RANKED_READS", "1") != "0"


@dataclass
class HQSettings:
    """
    Environment variables (`HQSettings.from_env()`):

    - HQ_HOST (127.0.0.1): bind address. There is no authentication yet: keep it on localhost.
    - HQ_PORT (8000)
    - HQ_GAME_URL (the official API): base URL of the game server, e.g. a test server.
    - HQ_DB (state.db): the actor database; the cache goes to state.cache.db next to it. HQ resumes every unfinished
      actor stored there, so give each running process its own database.
    - HQ_CORS_ORIGINS (none): comma-separated origins a browser front end may call the API from.
    - HQ_INITIAL_POLICY (none): dispatcher policy as JSON, used only when no dispatcher is stored yet.
    - HQ_ENV_FILE (.env): where SPACETRADERS_AGENT_TOKEN is read from when it is not in the environment.
    - HQ_EVENTS_HEARTBEAT (15): seconds between keep-alive comments on an idle `GET /events` stream.
    - HQ_EVENTS_QUEUE (1000): events queued per `GET /events` client before it lags (and must resync).
    - HQ_BACKGROUND_SHARE (0.5): share of contested API slots that BACKGROUND work (exploring, scouting) gets while
      income requests also wait, with MOVEMENT ahead of INCOME and overdue requests served whatever their priority;
      0: strict priority, which can starve a class (client/scheduler/request_queue.py).
    - HQ_TIMED_READS_PER_MINUTE (10): most timed market reads a minute (`PUT /scouting/wanted`); 0: off, and no
      probe is sent on an errand.
    - HQ_TIMED_READ_LEAD (60): seconds before the wanted moment the read is made.
    - HQ_TIMED_MAX_ERRANDS (20): most probes away on errands at once.
    - HQ_RANKED_READS (1): lasting probes read what the ranking of market reads gives them (actors/market_rank/);
      0: each rotates through its share by the refresh tiers, as before.
    - HQ_RANKING (none): the ranking's weights as JSON (actors/market_rank/weights.py).
    - SPACETRADERS_AGENT_TOKEN: required. HQ never registers a new agent.
    """
    host: str = "127.0.0.1"
    port: int = 8000
    db_path: str = "state.db"
    cors_origins: list[str] = field(default_factory=list)
    initial_policy: dict[str, Any] | None = None
    agent_token: str | None = field(default=None, repr=False)
    events_heartbeat_seconds: float = 15.0
    events_queue_size: int = 1000
    game_url: str = API_BASE_URL
    background_share: float = 0.5
    timed_per_minute: int = 10
    timed_lead: float = 60.0
    timed_max_errands: int = 20
    ranked_reads: bool = False  # on from the environment and the scripts' real runs; tests opt in
    ranking: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_env(cls, environ: dict[str, str] | None = None) -> "HQSettings":
        env = dict(os.environ if environ is None else environ)
        token = env.get(TOKEN_VARIABLE) or read_env_file(env.get("HQ_ENV_FILE", ".env")).get(TOKEN_VARIABLE)
        policy = env.get("HQ_INITIAL_POLICY")
        return cls(host=env.get("HQ_HOST", "127.0.0.1"),
                   port=int(env.get("HQ_PORT", "8000")),
                   db_path=env.get("HQ_DB", "state.db"),
                   cors_origins=[o.strip() for o in env.get("HQ_CORS_ORIGINS", "").split(",") if o.strip()],
                   initial_policy=json.loads(policy) if policy else None,
                   agent_token=token or None,
                   events_heartbeat_seconds=float(env.get("HQ_EVENTS_HEARTBEAT", "15")),
                   events_queue_size=int(env.get("HQ_EVENTS_QUEUE", "1000")),
                   game_url=env.get("HQ_GAME_URL") or API_BASE_URL,
                   background_share=float(env.get("HQ_BACKGROUND_SHARE") or "0.5"),
                   timed_per_minute=int(env.get("HQ_TIMED_READS_PER_MINUTE") or "10"),
                   timed_lead=float(env.get("HQ_TIMED_READ_LEAD") or "60"),
                   timed_max_errands=int(env.get("HQ_TIMED_MAX_ERRANDS") or "20"),
                   ranked_reads=ranked_from(env), ranking=json.loads(env.get("HQ_RANKING") or "{}"))
