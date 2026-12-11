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
