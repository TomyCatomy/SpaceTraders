"""Registering the startup's agent: the token goes to a 0600 file and never into output; a saved token is reused;
the CLI's options and the report."""
import os

import pytest
from support.startup import AGENT, FAKE_URL, hooks, options, world

from runtime.store import StateStore
from scripts.startup import Phase, Progress, RegistrationError, ensure_agent_token, run_startup
from scripts.startup.__main__ import options as cli_options
from scripts.startup.__main__ import parser
from scripts.startup.progress import load_progress, save_progress
from scripts.startup.register import account_token
from scripts.startup.summary import summary


async def test_registering_saves_the_token_once_and_a_saved_token_is_reused(tmp_path, capsys):
    server, path = world(), tmp_path / "t" / "agent.token"
    token = await ensure_agent_token(path, AGENT, "COSMIC", "acct", transport=server.transport(), base_url=FAKE_URL)
    assert token == f"token-{AGENT}" and path.read_text() == token + "\n"
    assert os.stat(path).st_mode & 0o777 == 0o600 and server.account_tokens == ["acct"]
    again = await ensure_agent_token(path, AGENT, "COSMIC", None, transport=server.transport(), base_url=FAKE_URL)
    assert again == token and server.registered == [AGENT]  # not registered twice
    assert token not in capsys.readouterr().out


async def test_registration_errors_name_the_cause_never_a_token(tmp_path):
    server = world()
    with pytest.raises(RegistrationError, match="no account token"):
        await ensure_agent_token(tmp_path / "a", AGENT, "COSMIC", None, transport=server.transport(), base_url=FAKE_URL)
    await ensure_agent_token(tmp_path / "a", AGENT, "COSMIC", "acct", transport=server.transport(), base_url=FAKE_URL)
    with pytest.raises(RegistrationError, match="409 4111") as error:
        await ensure_agent_token(tmp_path / "b", AGENT, "COSMIC", "acct", transport=server.transport(),
                                 base_url=FAKE_URL)
    assert "token-" not in str(error.value) and not (tmp_path / "b").exists()


async def test_a_token_of_another_agent_is_refused(tmp_path):
    server, run = world(), options(tmp_path)
    run.token_file.parent.mkdir()
    run.token_file.write_text("token-OTHER\n")
    with pytest.raises(RegistrationError, match="STARTER"):
        await run_startup(run, hooks(server, StateStore.in_memory()))


def test_the_account_token_comes_from_a_file_the_environment_or_the_env_file(tmp_path):
    (tmp_path / "acct").write_text("from-file\n")
    (tmp_path / ".env").write_text("SPACETRADERS_ACCOUNT_TOKEN=from-dotenv\n")
    assert account_token(str(tmp_path / "acct"), str(tmp_path / ".env"), {}) == "from-file"
    assert account_token(None, str(tmp_path / ".env"), {"SPACETRADERS_ACCOUNT_TOKEN": "from-env"}) == "from-env"
    assert account_token(None, str(tmp_path / ".env"), {}) == "from-dotenv"
    assert account_token(None, str(tmp_path / "none"), {}) is None


def test_the_cli_options_with_config_overrides(tmp_path):
    (tmp_path / "cfg.json").write_text('{"gate_buyers": 3, "scout_probes": 0}')
    args = parser().parse_args(["--symbol", "new1", "--faction", "cosmic", "--token-file", str(tmp_path / "t"),
                                "--target-credits", "500000", "--config", str(tmp_path / "cfg.json"),
                                "--env-file", str(tmp_path / "none")])
    run = cli_options(args)
    assert (run.symbol, run.faction, str(run.db), str(run.report)) == ("NEW1", "COSMIC", "startup-NEW1.db",
                                                                      "startup-NEW1.json")
    assert (run.config.target_credits, run.config.gate_buyers, run.config.scout_probes) == (500_000, 3, 0)
    (tmp_path / "bad.json").write_text('{"gate_buyer": 3}')
    with pytest.raises(ValueError, match="gate_buyer"):
        cli_options(parser().parse_args(["--symbol", "x", "--faction", "y", "--token-file", "t", "--target-credits",
                                         "1", "--config", str(tmp_path / "bad.json")]))


def test_the_report_round_trips_and_summarises_the_milestones(tmp_path):
    progress = Progress(agent=AGENT, target_credits=1, phase=Phase.GATE)
    progress.reach("BOOT", NOW := world().clock.now())
    progress.credits.append((NOW, 175_000))
    save_progress(progress, tmp_path / "r.json")
    assert load_progress(tmp_path / "r.json") == progress and load_progress(tmp_path / "none.json") is None
    text = summary(progress)
    assert "| BOOT |" in text and "175,000" in text and "phase **GATE**" in text
