"""The case file reports the bed bug totals the lookup found, not the number of
complaints kept in the graph (only the first 12 are stored)."""

import pytest

from bedbuggin import db, graph, ledger, tools

ADDRESS = "1390 Market St, San Francisco, CA 94102"


@pytest.fixture
def stores(tmp_path, monkeypatch):
    ledger.use(ledger.FileStore(str(tmp_path / "ledger.json")))
    monkeypatch.setenv("GRAPH_PATH", str(tmp_path / "graph"))
    monkeypatch.setattr(db, "_path", None)
    yield
    ledger.use(None)


def _bedbugs() -> dict:
    stored = [
        {"id": f"c{i}", "date": f"2026-{12 - i:02d}-01", "status": "Closed", "address": "1390 Market St",
         "meters_away": 36, "same_building": True}
        for i in range(12)
    ]
    return {"searched": True, "radius_m": 150, "total_nearby": 31, "same_building": 18,
            "most_recent": "2026-12-05", "complaints": stored}


def test_case_file_uses_the_lookups_totals(stores):
    ledger.buy(ADDRESS, graph.RENT, lambda: {"found": True, "rent": 3200, "low": 3040, "high": 3360, "comparables": []},
               list_price=0.20)
    ledger.buy(ADDRESS, graph.BEDBUGS, _bedbugs, list_price=0.0)
    graph.sync(ADDRESS)
    graph.set_asking_rent(ADDRESS, 3750)

    cf = graph.case_file(ADDRESS)

    assert cf["bed_bug_complaints"]["same_building"] == 18
    assert cf["bed_bug_complaints"]["nearby_total"] == 31
    assert cf["bed_bug_complaints"]["most_recent"] == "2026-12-05"
    assert cf["verdict"]["bed_bug_warning"].startswith("18 ")
    assert cf["verdict"]["call"] == "RIP-OFF"
    assert not [k for k in cf["listing"] if k.startswith("bedbugs_")]  # totals are reported once, not twice


def test_unreachable_source_comes_back_as_an_error(stores, monkeypatch):
    import httpx
    import json

    def unreachable(*_a, **_k):
        raise httpx.ConnectError("certificate verify failed")

    monkeypatch.setattr(tools.sources, "sf311_bedbugs", unreachable)
    out = json.loads(tools.bedbug_reports.run(address=ADDRESS))
    assert "could not reach the source" in out["error"] and out["source"] == graph.BEDBUGS
