"""The expand script's command line."""
import pytest

from scripts.expand.__main__ import main, options, parser
from scripts.expand.app import ExpandError


def args(*argv: str):
    return parser().parse_args(list(argv))


def test_a_running_hq_is_left_when_explored_and_an_own_hq_stays_up(tmp_path):
    db = tmp_path / "startup.db"
    db.write_text("")
    assert options(args("--hq", "http://127.0.0.1:8000")).stay is False
    own = options(args("--db", str(db), "--token-file", "t", "--serve-hq", "8000"))
    assert own.stay is True and own.serve_hq == ("127.0.0.1", 8000)
    assert options(args("--db", str(db), "--token-file", "t", "--exit-when-explored")).stay is False


def test_a_database_that_is_not_there_is_refused(tmp_path):
    with pytest.raises(ExpandError, match="does not exist"):
        options(args("--db", str(tmp_path / "none.db"), "--token-file", "t"))


def test_an_hq_that_does_not_answer_is_reported_and_not_a_crash(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr("scripts.expand.__main__.stop_on_signals", lambda: None)  # not in the test process
    assert main(["--hq", "http://127.0.0.1:1", "--report", str(tmp_path / "r.json")]) == 2
    assert "expand:" in capsys.readouterr().err
