"""The one place that talks to Relate (Neo4j's embedded graph database).

The graph is the case file: each listing, linked to its owner, rent estimate,
comparable units, nearby bed bug complaints, web pages, and the purchase that
paid for each fact.

It is a PROJECTION of the ledger (ledger.py). Every write is a MERGE, so
replaying the ledger into the graph any number of times gives the same graph.
That matters on Nasiko's free plan, where the container has no disk that
survives a restart: after a crash the graph file is gone, and `graph.sync()`
rebuilds it from the ledger before anything reads it.

Relate handles are thread-affine and a store takes one writer at a time, while
Dapr runs tool calls on worker threads. So every call opens the store, runs,
and closes it, under one process-wide lock. The graph is tiny; this is cheap.
"""

from __future__ import annotations

import datetime as dt
import logging
import os
import tempfile
import threading
from pathlib import Path
from typing import Any

import relate

log = logging.getLogger("bedbuggin.db")

MAX_ROWS = int(os.environ.get("GRAPH_MAX_ROWS", "50"))
STATEMENT_TIMEOUT_MS = int(os.environ.get("GRAPH_TIMEOUT_MS", "5000"))

Row = dict[str, Any]
_lock = threading.RLock()
_path: Path | None = None


def _writable(p: str | None) -> bool:
    try:
        return bool(p) and os.path.isdir(p) and os.access(p, os.W_OK)
    except OSError:
        return False


def graph_path() -> Path:
    """Where the graph lives: GRAPH_PATH, else the first writable place.
    /workspace is Nasiko's persistent storage (paid plans); /dev/shm is memory
    (always writable on Nasiko, lost on restart, rebuilt from the ledger)."""
    global _path
    if _path is None:
        explicit = os.environ.get("GRAPH_PATH")
        if explicit:
            _path = Path(explicit).resolve()
        else:
            base = next((d for d in ("/workspace", "data", "/dev/shm", tempfile.gettempdir()) if _writable(d)), None)
            if base is None:
                raise RuntimeError("no writable directory for the graph; set GRAPH_PATH")
            _path = (Path(base) / "bedbuggin-graph").resolve()
        _path.parent.mkdir(parents=True, exist_ok=True)
        log.info("graph: %s", _path)
    return _path


def _run(cypher: str, params: dict[str, Any] | None, read_only: bool) -> Any:
    with _lock:
        path = graph_path()
        if read_only and not path.exists():
            relate.Database(str(path)).close()  # an empty graph, so reads work
        db = relate.Database(str(path), read_only=read_only)
        try:
            db.set_statement_timeout(STATEMENT_TIMEOUT_MS)
            return db.execute(cypher, params or {})
        finally:
            db.close()


def read(cypher: str, params: dict[str, Any] | None = None, limit: int = MAX_ROWS) -> list[Row]:
    """Run a read query and return sanitized, row-capped results."""
    return [sanitize(r) for r in _run(cypher, params, read_only=True).data[:limit]]


def write(cypher: str, params: dict[str, Any] | None = None) -> None:
    _run(cypher, params, read_only=False)


def assert_read_only(cypher: str, params: dict[str, Any] | None = None) -> None:
    """Guard for LLM-written Cypher: plan it with EXPLAIN (never executes) and
    refuse anything the planner doesn't classify as a pure read."""
    plan = _run(f"EXPLAIN {cypher}", params, read_only=True)
    if plan.query_type != "r":
        raise ValueError(
            f'Only read queries are allowed (planner classified this as "{plan.query_type}"). Use MATCH/RETURN.'
        )


_MAX_STRING = 1500


def sanitize(v: Any) -> Any:
    """Turn Relate's typed values into small, plain JSON."""
    if v is None or isinstance(v, (bool, int, float)):
        return v
    if isinstance(v, str):
        return v if len(v) <= _MAX_STRING else v[:_MAX_STRING] + "…"
    if isinstance(v, (dt.date, dt.datetime, dt.time)):
        return v.isoformat()
    if isinstance(v, (list, tuple)):
        return [sanitize(x) for x in v[:MAX_ROWS]]
    if isinstance(v, dict):
        return {k: sanitize(x) for k, x in v.items()}
    if isinstance(v, relate.Node):
        return {"_labels": list(v.labels), **sanitize(dict(v.properties))}
    if isinstance(v, relate.Relationship):
        return {"_type": v.type, **sanitize(dict(v.properties))}
    if isinstance(v, relate.Path):
        return {"nodes": sanitize(list(v.nodes)), "relationships": sanitize(list(v.relationships))}
    return str(v)
