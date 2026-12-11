"""The ledger pays once per address + source, however often a step is re-run."""

import pytest

from bedbuggin import ledger


def test_buy_once_then_reuse(tmp_path):
    ledger.use(ledger.FileStore(str(tmp_path / "ledger.json")))
    calls = []

    def fetch():
        calls.append(1)
        return {"rent": 2850}

    first, p1 = ledger.buy("1 Main St, SF", "rent_estimate", fetch, list_price=0.20, label="rent")
    again, p2 = ledger.buy("1 Main St, SF", "rent_estimate", fetch, list_price=0.20, label="rent")

    assert first == again == {"rent": 2850}
    assert len(calls) == 1  # the paid call happened once
    assert p1["cost"] == 0.20 and p2["reused"] == 1
    r = ledger.receipt("1 Main St, SF")
    assert r["total_paid"] == 0.20
    assert r["times_a_restart_would_have_paid_again"] == 1
    assert r["saved_by_not_paying_twice"] == 0.20


def test_crash_mid_purchase_is_flagged(tmp_path, monkeypatch):
    ledger.use(ledger.FileStore(str(tmp_path / "ledger.json")))

    def dies():
        raise SystemExit  # the process dies while the paid call is in flight

    try:
        ledger.buy("2 Main St, SF", "rent_estimate", dies, list_price=0.20)
    except SystemExit:
        pass
    monkeypatch.setattr(ledger, "BOOT", "newproc1")  # the restarted process
    _, p = ledger.buy("2 Main St, SF", "rent_estimate", lambda: {"rent": 1}, list_price=0.20)
    assert p["possible_double_charge"] is True
    assert ledger.receipt("2 Main St, SF")["lookups"][0]["possible_double_charge"] is True


def test_simulated_data_costs_nothing(tmp_path):
    ledger.use(ledger.FileStore(str(tmp_path / "ledger.json")))
    _, p = ledger.buy("3 Main St, SF", "property_record", lambda: {"found": True, "_simulated": True}, list_price=0.20)
    assert p["cost"] == 0.0 and p["simulated"] is True


def test_free_lookup_is_never_flagged(tmp_path, monkeypatch):
    ledger.use(ledger.FileStore(str(tmp_path / "ledger.json")))

    def dies():
        raise SystemExit

    try:
        ledger.buy("4 Main St, SF", "bedbug_reports", dies, list_price=0.0)
    except SystemExit:
        pass
    monkeypatch.setattr(ledger, "BOOT", "newproc2")
    _, p = ledger.buy("4 Main St, SF", "bedbug_reports", lambda: {"searched": True}, list_price=0.0)
    assert p["possible_double_charge"] is False  # nothing to charge twice


def test_call_that_never_connected_leaves_no_marker(tmp_path, monkeypatch):
    import httpx
    import pytest

    ledger.use(ledger.FileStore(str(tmp_path / "ledger.json")))

    def unreachable():
        raise httpx.ConnectError("certificate verify failed")

    with pytest.raises(httpx.ConnectError):
        ledger.buy("5 Main St, SF", "rent_estimate", unreachable, list_price=0.20)
    assert "rent_estimate" not in ledger.load("5 Main St, SF")["entries"]  # the marker was taken back

    monkeypatch.setattr(ledger, "BOOT", "newproc3")  # a later process is not misled
    _, p = ledger.buy("5 Main St, SF", "rent_estimate", lambda: {"rent": 1}, list_price=0.20)
    assert p["possible_double_charge"] is False


def test_crash_is_on_the_receipt(tmp_path, monkeypatch):
    ledger.use(ledger.FileStore(str(tmp_path / "ledger.json")))
    ledger.buy("6 Main St, SF", "rent_estimate", lambda: {"rent": 1}, list_price=0.20)
    died = ledger.BOOT
    ledger.note_crash("6 Main St, SF", "rent_estimate", "wf-1", cause="test")
    monkeypatch.setattr(ledger, "BOOT", "newproc4")
    ledger.buy("6 Main St, SF", "rent_estimate", lambda: {"rent": 2}, list_price=0.20)  # the re-run step
    r = ledger.receipt("6 Main St, SF")
    assert r["crashes_survived"][0]["process_that_died"] == died
    assert r["crashes_survived"][0]["died_after_step"] == "rent_estimate"
    assert r["total_paid"] == 0.20 and set(r["processes_involved"]) == {died, "newproc4"}


def test_receipt_for_one_run_only(tmp_path, monkeypatch):
    ledger.use(ledger.FileStore(str(tmp_path / "ledger.json")))
    a = "7 Main St, SF"
    ledger.set_run("bb-s-aaaaaa00")  # an earlier check of the address
    ledger.buy(a, "property_record", lambda: {"found": True}, list_price=0.20)
    ledger.set_run("bb-s-bbbbbb00")  # the run in question
    ledger.buy(a, "property_record", lambda: {"found": True}, list_price=0.20)  # already on file
    ledger.buy(a, "rent_estimate", lambda: {"rent": 1}, list_price=0.20)  # bought now
    ledger.note_crash(a, "rent_estimate", "bb-s-bbbbbb01", cause="test")
    monkeypatch.setattr(ledger, "BOOT", "newproc5")
    ledger.buy(a, "rent_estimate", lambda: {"rent": 2}, list_price=0.20)  # the re-run step
    ledger.set_run(None)

    r = ledger.receipt(a, run="bb-s-bbbbbb00")
    by = {l["source"]: l for l in r["lookups"]}
    assert by["property_record"]["this_run"] == "on_file" and by["property_record"]["paid"] == 0.0
    assert by["rent_estimate"]["this_run"] == "bought" and by["rent_estimate"]["rerun_reuses"] == 1
    assert r["total_paid"] == 0.20 and r["saved_on_rerun"] == 0.20 and len(r["crashes_survived"]) == 1
    assert ledger.receipt(a, run="bb-s-aaaaaa00")["crashes_survived"] == []  # the earlier run had no crash


def test_forget_makes_the_next_check_buy_again(tmp_path):
    ledger.use(ledger.FileStore(str(tmp_path / "ledger.json")))
    calls = []
    fetch = lambda: calls.append(1) or {"rent": 1}
    ledger.buy("8 Main St, SF", "rent_estimate", fetch, list_price=0.20)
    assert ledger.forget("8 Main St, SF") is True
    assert ledger.load("8 Main St, SF")["entries"] == {}
    _, p = ledger.buy("8 Main St, SF", "rent_estimate", fetch, list_price=0.20)
    assert len(calls) == 2 and p["reused"] == 0


@pytest.mark.no_dedup
def test_by_default_every_call_is_a_purchase(tmp_path, monkeypatch):
    """No dedup: a step that is re-run buys again, and the run's receipt says so."""
    ledger.use(ledger.FileStore(str(tmp_path / "ledger.json")))
    calls = []
    fetch = lambda: calls.append(1) or {"rent": 1}
    ledger.set_run("bb-s-cccccc00")
    ledger.buy("9 Main St, SF", "rent_estimate", fetch, list_price=0.20)
    monkeypatch.setattr(ledger, "BOOT", "newproc6")
    ledger.buy("9 Main St, SF", "rent_estimate", fetch, list_price=0.20)
    ledger.set_run(None)
    r = ledger.receipt("9 Main St, SF", run="bb-s-cccccc00")
    assert len(calls) == 2 and r["lookups"][0]["times_bought"] == 2
    assert r["total_paid"] == 0.40 and r["bought_more_than_once"] == ["rent_estimate"]
