"""Kill switch and budgets."""

import pytest

from nightdesk.guard import BudgetExhausted, Guard, Killed


def test_stop_file_trips(tmp_path):
    guard = Guard(tmp_path)
    guard.check()
    (tmp_path / "STOP").touch()
    with pytest.raises(Killed):
        guard.check()
    assert guard.kill_reason() == "file:STOP"


def test_env_var_trips(tmp_path, monkeypatch):
    guard = Guard(tmp_path)
    monkeypatch.setenv("NIGHTDESK_STOP", "1")
    with pytest.raises(Killed):
        guard.check()


def test_action_budget(tmp_path):
    guard = Guard(tmp_path, max_actions=2)
    guard.note_action()
    guard.note_action()
    with pytest.raises(BudgetExhausted):
        guard.check()


def test_time_budget(tmp_path):
    guard = Guard(tmp_path, max_seconds=-1)
    with pytest.raises(BudgetExhausted):
        guard.check()
