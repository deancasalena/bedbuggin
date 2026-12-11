"""The ledger pays once per address + source, however often a step is re-run."""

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
