"""The local demo server's pure helpers (no CLIs, no network)."""

from bedbuggin import web


def test_question_wording():
    q = web.question("1 Main St, SF", 2300, 0, 1, crash=True)
    assert q == "#crash Is 1 Main St, SF a rip-off at $2,300 a month? It is a studio with 1 bath."
    assert web.question("1 Main St, SF", 3400, None, None, crash=False) == "Is 1 Main St, SF a rip-off at $3,400 a month?"
    assert "2 bedroom with 1.5 bath." in web.question("1 Main St, SF", 3400, 2, 1.5, crash=False)


def test_answer_is_cut_out_of_cli_output():
    out = "bedbuggin · agent\n  Checking the records…\n❯ assistant **FAIR** — fine.\n- more\nsession: ses_abc — continue with: …"
    assert web._answer(out) == "**FAIR** — fine.\n- more"
    assert web._answer("Error: reading SSE stream\nCaused by:\n    Peer disconnected") is None


def test_agent_workflow_ids_round_trip():
    from bedbuggin import trace

    turn = trace.workflow_id("ses_abc", "00-" + "a" * 32 + "-" + "b" * 16 + "-01")
    assert turn.endswith("00") and trace.session_from_workflow_id(turn) == "ses_abc"
    kids = [trace.child_id(turn, n) for n in (1, 2, 3)]
    assert [k[-2:] for k in kids] == ["01", "02", "03"]
    for k in kids:  # every agent carries the turn's traceparent and maps back to the turn
        assert trace.traceparent_from_workflow_id(k) == trace.traceparent_from_workflow_id(turn)
        assert trace.parent_id(k) == turn and trace.session_from_workflow_id(k) == "ses_abc"


def test_passphrase_login_tokens(monkeypatch):
    monkeypatch.setattr(web, "PASSPHRASE", "four words go here")
    monkeypatch.setattr(web, "_failed_logins", [])
    assert not web.passphrase_ok("wrong") and web.passphrase_ok("four words go here")
    token, _ = web.make_token()
    assert web.token_ok(token)
    assert not web.token_ok(token[:-1] + ("0" if token[-1] != "0" else "1"))  # tampered
    assert not web.token_ok("1." + token.split(".")[1])  # expired
    assert not web.token_ok("garbage")


def test_savings_are_what_diagrid_did_not_rerun():
    receipt = {"crashes_survived": [{"process_that_died": "p1", "died_after_step": "bedbug_reports", "at": "t"}],
               "lookups": [{"source": "property_record", "what": "record", "this_run": "bought", "paid": 0.2, "times_bought": 1},
                           {"source": "rent_estimate", "what": "estimate", "this_run": "bought", "paid": 0.2, "times_bought": 1},
                           {"source": "bedbug_reports", "what": "311", "this_run": "bought", "paid": 0.0, "times_bought": 1}]}
    run = {"steps": [{"kind": "model", "tool": None}, {"kind": "tool", "tool": "property_record"}, {"kind": "model", "tool": None},
                     {"kind": "tool", "tool": "rent_estimate"}, {"kind": "model", "tool": None}, {"kind": "model", "tool": None},
                     {"kind": "tool", "tool": "bedbug_reports"}, {"kind": "model", "tool": None}]}
    s = web.savings(receipt, run)
    assert s["kept_by_diagrid"]["steps_not_rerun"] == 6 and s["kept_by_diagrid"]["model_calls_not_repeated"] == 4
    assert s["kept_by_diagrid"]["dollars"] == 0.4  # both paid lookups finished before the kill; neither was bought again
    assert s["rerun_step"]["source"] == "bedbug_reports" and s["rerun_step"]["times_bought"] == 1
    assert s["restart_from_scratch_would_have_repeated"] == {"model_calls": 4, "dollars_of_lookups": 0.4}
    assert web.savings({"crashes_survived": [], "lookups": []}, run) == {"crashed": False}
