"""The startup command line: which game server it plays on."""
from scripts.startup.__main__ import options, parser

REQUIRED = ["--symbol", "A", "--faction", "COSMIC", "--token-file", "t"]


def test_base_url_defaults_to_the_game_and_can_point_at_a_test_server():
    assert parser().parse_args(REQUIRED).base_url == "https://api.spacetraders.io/v2"
    given = parser().parse_args([*REQUIRED, "--base-url", "https://test.example/v2"])
    assert given.base_url == "https://test.example/v2"


def test_an_old_resume_command_with_a_target_is_still_accepted(tmp_path):
    old = [*REQUIRED, "--target-credits", "1000000", "--env-file", str(tmp_path / "none")]
    assert options(parser().parse_args(old)).symbol == "A"
