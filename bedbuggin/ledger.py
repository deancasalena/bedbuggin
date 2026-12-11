"""The purchase ledger: one record per address of every lookup we bought.

Why it exists: Diagrid replays FINISHED steps from its history, but the step
that was running when the process died runs again (activities are "at least
once"). For a paid lookup that would mean paying twice. So every lookup goes
through `buy()`, which checks the ledger first and only calls the paid API when
the ledger has no result for that address + source.

The ledger must outlive the container, so it lives in the Diagrid (Dapr) state
store of the project the agent is connected to. Without a Diagrid connection
(unit tests, `uv run tools-demo`) it falls back to a local JSON file.

What it can't fix: a crash in the instant between the paid API answering and
the ledger write. `buy()` records an "in flight" marker before the call, so
when that happens the receipt flags the lookup as a possible double charge
instead of hiding it. Two cases are never flagged, because nothing can have
been charged: a free lookup, and a call that failed before it reached the
provider (NEVER_SENT), whose marker is taken back.
"""

import json
import logging
import os
import re
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable

import httpx

log = logging.getLogger("bedbuggin.ledger")

# A new id every time the process starts: the receipt shows which process
# bought what, so a restart is visible in the data.
BOOT = uuid.uuid4().hex[:8]

_lock = threading.RLock()

# By default the ledger only RECORDS purchases; it does not stop a repeat. What
# keeps a crashed run from paying twice is Diagrid alone: finished steps are
# replayed from the workflow history, never run again. A step that is re-run
# buys again, and the receipt says so. LEDGER_DEDUP=1 turns the ledger into an
# idempotency check as well (reuse instead of buying again).
DEDUP = os.environ.get("LEDGER_DEDUP", "").lower() in ("1", "true", "yes")

# The run (one question = one parent workflow) the current thread is working
# for. durable.py sets it around each tool call, so every purchase and reuse is
# tagged with its run and a receipt can be drawn for one run alone.
_run = threading.local()


def set_run(run_id: str | None) -> None:
    _run.id = run_id


def current_run() -> str | None:
    return getattr(_run, "id", None)

# The request never reached the provider, so it cannot have been charged.
# (A read timeout is NOT here: the provider may have done the work.)
NEVER_SENT = (httpx.ConnectError, httpx.ConnectTimeout)


def address_key(address: str) -> str:
    """'1 Main St, Apt 2, SF' -> '1-main-st-apt-2-sf' (stable id for an address)."""
    return re.sub(r"[^a-z0-9]+", "-", address.lower()).strip("-")


class Conflict(Exception):
    """Someone else changed the record since we read it."""


# ------------------------------------------------------------------ backends
class FileStore:
    """Local fallback: one JSON file. Good enough for tests and local demos."""

    def __init__(self, path: str | None = None) -> None:
        self.path = Path(path or os.environ.get("LEDGER_FILE", "data/ledger.json"))

    def _all(self) -> dict[str, Any]:
        try:
            return json.loads(self.path.read_text())
        except (OSError, ValueError):
            return {}

    def get(self, key: str) -> tuple[dict[str, Any] | None, str | None]:
        doc = self._all().get(key)
        return doc, (str(doc.get("_v", 0)) if doc else None)

    def put(self, key: str, doc: dict[str, Any], etag: str | None) -> None:
        everything = self._all()
        current = everything.get(key)
        if (str(current.get("_v", 0)) if current else None) != etag:
            raise Conflict(key)
        doc["_v"] = int(etag or 0) + 1
        everything[key] = doc
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(everything, indent=1))
        tmp.replace(self.path)

    def delete(self, key: str) -> None:
        everything = self._all()
        if everything.pop(key, None) is not None:
            self.path.write_text(json.dumps(everything, indent=1))

    def describe(self) -> str:
        return f"local file {self.path}"


class DaprStore:
    """The Diagrid project's state store, over Dapr's HTTP state API."""

    def __init__(self) -> None:
        self.base = os.environ["DAPR_HTTP_ENDPOINT"].rstrip("/")
        self.http = httpx.Client(headers={"dapr-api-token": os.environ["DAPR_API_TOKEN"]}, timeout=15)
        self.store = os.environ.get("LEDGER_STORE") or self._discover()

    def _discover(self) -> str:
        """Pick the project's key-value store (not the agent registry)."""
        r = self.http.get(f"{self.base}/v1.0/metadata")
        r.raise_for_status()
        names = [c["name"] for c in r.json().get("components", []) if c.get("type", "").startswith("state.")]
        plain = [n for n in names if "registry" not in n and "workflow" not in n]
        if not (plain or names):
            raise RuntimeError("the Diagrid project has no state store; set LEDGER_STORE")
        return (plain or names)[0]

    def get(self, key: str) -> tuple[dict[str, Any] | None, str | None]:
        r = self.http.get(f"{self.base}/v1.0/state/{self.store}/{key}")
        if r.status_code == 204 or not r.content:
            return None, None
        r.raise_for_status()
        return r.json(), r.headers.get("etag")

    def put(self, key: str, doc: dict[str, Any], etag: str | None) -> None:
        item: dict[str, Any] = {"key": key, "value": doc, "options": {"concurrency": "first-write"}}
        if etag:
            item["etag"] = etag
        r = self.http.post(f"{self.base}/v1.0/state/{self.store}", json=[item])
        if r.status_code in (409, 412) or (r.status_code >= 400 and "etag" in r.text.lower()):
            raise Conflict(key)
        r.raise_for_status()

    def delete(self, key: str) -> None:
        r = self.http.delete(f"{self.base}/v1.0/state/{self.store}/{key}")
        if r.status_code >= 400 and r.status_code != 404:
            r.raise_for_status()

    def describe(self) -> str:
        return f"Diagrid state store '{self.store}'"


_store: Any = None


def store() -> Any:
    global _store
    with _lock:
        if _store is None:
            if os.environ.get("DAPR_HTTP_ENDPOINT") and os.environ.get("DAPR_API_TOKEN") and not os.environ.get("LEDGER_FILE"):
                try:
                    _store = DaprStore()
                except Exception as e:  # don't take the agent down; say so loudly
                    log.error("ledger: Diagrid state store unavailable (%s); using a local file", e)
                    _store = FileStore()
            else:
                _store = FileStore()
            log.info("ledger: %s (process %s)", _store.describe(), BOOT)
        return _store


def use(backend: Any) -> None:
    """Swap the backend (tests)."""
    global _store
    _store = backend


# ------------------------------------------------------------------ the case
def _key(address: str) -> str:
    return f"case-{address_key(address)}"


def load(address: str) -> dict[str, Any]:
    doc, _ = store().get(_key(address))
    return doc or {"address": address, "entries": {}}


def forget(address: str) -> bool:
    """Delete everything on file for an address, so the next check buys it all
    again. For demos: the same address can be checked from a clean slate."""
    had = bool(load(address)["entries"])
    store().delete(_key(address))
    log.warning("LEDGER: forgot everything on file for %r", address)
    return had


def _update(address: str, change: Callable[[dict[str, Any]], Any]) -> Any:
    """Read-modify-write with retry when another writer got in first."""
    for attempt in range(8):
        doc, etag = store().get(_key(address))
        doc = doc or {"address": address, "entries": {}}
        out = change(doc)
        try:
            store().put(_key(address), doc, etag)
            return out
        except Conflict:
            time.sleep(0.05 * (attempt + 1))
    raise RuntimeError(f"ledger: could not save {address!r} after 8 attempts")


def buy(
    address: str,
    source: str,
    fetch: Callable[[], dict[str, Any]],
    *,
    list_price: float = 0.0,
    label: str = "",
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Return (result, purchase record) for one lookup, paying at most once.

    `fetch` makes the real call and returns the result to keep. It may include
    "_cost" (what the provider says it charged) and "_simulated" (canned data).
    """
    if not DEDUP:
        return _buy_and_record(address, source, fetch, list_price, label)
    with _lock:
        seen: dict[str, Any] = {}

        def check(doc: dict[str, Any]) -> None:
            e = doc["entries"].get(source)
            if e and e.get("state") == "bought":
                e["reused"] = e.get("reused", 0) + 1
                e.setdefault("reused_by", []).append(BOOT)
                e.setdefault("reuses", []).append({"run": current_run(), "process": BOOT, "at": _now()})
                seen.update(e)
            else:
                # In flight. If an earlier process left this marker, it died
                # mid-purchase and we can't know whether it was charged.
                # A free lookup can't be charged twice, so it is never flagged.
                orphan = bool(list_price > 0 and e and e.get("state") == "buying" and e.get("boot") != BOOT)
                doc["entries"][source] = {
                    "source": source, "label": label, "state": "buying", "boot": BOOT,
                    "started_at": _now(), "possible_double_charge": orphan or bool(e and e.get("possible_double_charge")),
                }

        _update(address, check)
        if seen:
            log.warning("LEDGER: %s for %r already bought by process %s; reused, nothing paid", source, address, seen.get("boot"))
            return seen["result"], _public(seen)

        try:
            result = fetch()
        except NEVER_SENT:
            # Nothing was sent, so nothing is in flight: take the marker back,
            # or a later process would read it as a crash mid-purchase.
            def undo(doc: dict[str, Any]) -> None:
                e = doc["entries"].get(source)
                if e and e.get("state") == "buying" and e.get("boot") == BOOT and not e.get("possible_double_charge"):
                    del doc["entries"][source]

            _update(address, undo)
            raise
        cost = result.pop("_cost", None)
        simulated = bool(result.pop("_simulated", False))
        record: dict[str, Any] = {}

        def done(doc: dict[str, Any]) -> None:
            prev = doc["entries"].get(source, {})
            record.update(
                source=source, label=label, state="bought", boot=BOOT, bought_at=_now(), run=current_run(),
                list_price=list_price, cost=0.0 if simulated else (list_price if cost is None else cost),
                simulated=simulated, reused=0, reused_by=[],
                possible_double_charge=bool(prev.get("possible_double_charge")), result=result,
            )
            doc["entries"][source] = dict(record)

        _update(address, done)
        log.info("LEDGER: bought %s for %r (process %s, $%.3f%s)", source, address, BOOT, record["cost"], " simulated" if simulated else "")
        return result, _public(record)


def _buy_and_record(address: str, source: str, fetch: Callable[[], dict[str, Any]], list_price: float,
                    label: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """Make the call, then write down that it was made. Every call is a purchase."""
    result = fetch()
    cost = result.pop("_cost", None)
    simulated = bool(result.pop("_simulated", False))
    paid = 0.0 if simulated else (list_price if cost is None else cost)
    record: dict[str, Any] = {}
    with _lock:
        def done(doc: dict[str, Any]) -> None:
            prev = doc["entries"].get(source) or {}
            purchases = [*prev.get("purchases", []), {"run": current_run(), "process": BOOT, "at": _now(), "cost": paid}]
            record.update(
                source=source, label=label, state="bought", boot=BOOT, bought_at=_now(), run=current_run(),
                list_price=list_price, cost=paid, simulated=simulated, reused=0, reused_by=[],
                possible_double_charge=False, purchases=purchases, result=result,
            )
            doc["entries"][source] = dict(record)

        _update(address, done)
    log.info("LEDGER: bought %s for %r (process %s, $%.3f%s)", source, address, BOOT, paid, " simulated" if simulated else "")
    return result, _public(record)


def _public(e: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in e.items() if k != "result"}


def note_crash(address: str, after_step: str, workflow_id: str = "", cause: str = "", before_paying: bool = False) -> None:
    """Record that this process is about to die, so the crash is on the record
    even when the dying container's last log lines never get shipped."""
    def add(doc: dict[str, Any]) -> None:
        doc.setdefault("crashes", []).append(
            {"process": BOOT, "died_after_step": after_step, "at": _now(), "workflow": workflow_id, "cause": cause,
             "before_paying": before_paying}
        )

    _update(address, add)


def receipt(address: str, run: str | None = None) -> dict[str, Any]:
    """What was bought for this address, by which process, and what it cost.

    With `run` (a turn's workflow id) the receipt covers that run alone: what
    it bought, what it found already on file from an earlier check, and what a
    step re-run after a crash got from the ledger instead of buying again."""
    doc = load(address)
    entries = [e for e in doc["entries"].values() if e.get("state") == "bought"]
    crashes = doc.get("crashes", [])
    if run:
        return _run_receipt(entries, crashes, run)
    lines = [
        {
            "source": e["source"], "what": e.get("label", ""), "paid": round(e.get("cost", 0.0), 4),
            "bought_by_process": e.get("boot"), "bought_at": e.get("bought_at"),
            "reused_after_restart": e.get("reused", 0), "simulated": e.get("simulated", False),
            **({"possible_double_charge": True} if e.get("possible_double_charge") else {}),
        }
        for e in sorted(entries, key=lambda e: e.get("bought_at", ""))
    ]
    saved = sum(e.get("cost", 0.0) * e.get("reused", 0) for e in entries)  # simulated data saves nothing
    return {
        "lookups": lines,
        "total_paid": round(sum(l["paid"] for l in lines), 4),
        "times_a_restart_would_have_paid_again": sum(l["reused_after_restart"] for l in lines),
        "saved_by_not_paying_twice": round(saved, 4),
        "crashes_survived": [_crash_line(c) for c in crashes],
        "this_process": BOOT,
        "processes_involved": sorted({e.get("boot") for e in entries} | {b for e in entries for b in e.get("reused_by", [])}
                                     | {c.get("process") for c in crashes} - {None}),
    }


def _crash_line(c: dict[str, Any]) -> dict[str, Any]:
    return {"process_that_died": c.get("process"), "died_after_step": c.get("died_after_step"), "at": c.get("at"),
            "cause": c.get("cause"), "died_at_step": c.get("died_after_step"), "before_paying": bool(c.get("before_paying"))}


def _same_run(workflow: str | None, run: str) -> bool:
    """A crash is recorded with the agent's (child) workflow id; a run is the turn's."""
    return bool(workflow) and workflow[:-2] == run[:-2]


def _run_receipt(entries: list[dict[str, Any]], crashes: list[dict[str, Any]], run: str) -> dict[str, Any]:
    lines, processes = [], set()
    for e in sorted(entries, key=lambda e: e.get("bought_at", "")):
        buys = [p for p in e.get("purchases", []) if p.get("run") == run]
        if not buys and e.get("run") == run and not e.get("purchases"):
            buys = [{"process": e.get("boot"), "at": e.get("bought_at"), "cost": e.get("cost", 0.0)}]
        mine = [r for r in e.get("reuses", []) if r.get("run") == run]
        if not buys and not mine:
            continue  # this run never touched the lookup
        processes |= {r.get("process") for r in mine} | {b.get("process") for b in buys}
        lines.append({
            "source": e["source"], "what": e.get("label", ""),
            # bought: paid for in this run. on_file: an earlier check of this address already paid for it.
            "this_run": "bought" if buys else "on_file",
            "times_bought": len(buys),  # more than 1 means a step was re-run after it had already paid
            "paid": round(sum(b.get("cost", 0.0) for b in buys), 4),
            "bought_by_process": (buys[-1] if buys else e).get("process") or e.get("boot"),
            "bought_at": (buys[-1].get("at") if buys else e.get("bought_at")),
            "rerun_reuses": len(mine) if buys else 0,
            "simulated": e.get("simulated", False),
            **({"possible_double_charge": True} if e.get("possible_double_charge") else {}),
        })
    mine_crashes = [c for c in crashes if _same_run(c.get("workflow"), run)]
    processes |= {c.get("process") for c in mine_crashes}
    return {
        "run": run, "lookups": lines,
        "total_paid": round(sum(l["paid"] for l in lines), 4),
        "bought": sum(l["times_bought"] for l in lines),
        "bought_more_than_once": [l["source"] for l in lines if l["times_bought"] > 1],
        "on_file_from_earlier_checks": sum(1 for l in lines if l["this_run"] == "on_file"),
        "rerun_reuses": sum(l["rerun_reuses"] for l in lines),
        "saved_on_rerun": round(sum(l["paid"] * l["rerun_reuses"] for l in lines), 4),
        "crashes_survived": [_crash_line(c) for c in mine_crashes],
        "processes_involved": sorted(processes - {None}),
    }


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
