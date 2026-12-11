"""The startup graph check logs and returns; it must never stop the server from starting."""

import logging

from bedbuggin import db, server


def test_graph_self_check_logs_ok(tmp_path, monkeypatch, caplog):
    monkeypatch.setenv("GRAPH_PATH", str(tmp_path / "graph"))
    monkeypatch.setattr(db, "_path", None)
    caplog.set_level(logging.INFO, logger="bedbuggin.server")
    server.graph_self_check()
    assert any("[graph] OK" in r.getMessage() for r in caplog.records)


def test_graph_self_check_survives_a_broken_graph(monkeypatch, caplog):
    def broken(*_a, **_k):
        raise RuntimeError("no writable directory for the graph")

    monkeypatch.setattr(db, "graph_path", broken)
    server.graph_self_check()  # must not raise
    assert any("[graph] FAILED" in r.getMessage() for r in caplog.records)
