"""The RECOVERY log line: once per resumed turn, never for a turn this process started."""

import logging

from bedbuggin import durable


def test_resumed_turn_is_logged_once(caplog):
    caplog.set_level(logging.WARNING, logger="bedbuggin.durable")
    durable._note_resumed("bb-s-t-resumed1", "execute_tool_activity")
    durable._note_resumed("bb-s-t-resumed1", "call_llm_activity")
    lines = [r.getMessage() for r in caplog.records if "RECOVERY" in r.getMessage()]
    assert len(lines) == 1
    assert "resuming workflow=bb-s-t-resumed1 at execute_tool_activity" in lines[0]


def test_turn_started_here_is_not_logged(caplog):
    caplog.set_level(logging.WARNING, logger="bedbuggin.durable")
    durable._begun_here.add("bb-s-t-mine")
    durable._note_resumed("bb-s-t-mine", "call_llm_activity")
    assert not [r for r in caplog.records if "RECOVERY" in r.getMessage()]


def test_only_the_newest_message_can_ask_for_a_crash():
    from bedbuggin.durable import current_message

    follow_up = "user: #crash Is 1 Main St a rip-off at $2,000?\n\nCurrent message: continue"
    assert current_message(follow_up) == "continue"
    assert "#crash" not in current_message(follow_up)
    assert current_message("#crash Is 1 Main St a rip-off?") == "#crash Is 1 Main St a rip-off?"
