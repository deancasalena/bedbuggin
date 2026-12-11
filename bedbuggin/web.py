"""A small local server for the demo page. Run it on your laptop:

    uv run web            # http://localhost:8787

It serves the files in web/ and a JSON API the page calls. The browser never
talks to Nasiko or Diagrid directly; this server does, using the CLIs you are
already signed in to (`nasiko`, `diagrid`), so no key ever reaches the page.

    browser -> this server -> Nasiko -> the deployed agent -> Diagrid / Relate / sources

What each endpoint reads:
  POST /api/check         asks the deployed agent on Nasiko (via `nasiko chat`)
  GET  /api/job/{id}      that job's status, the agent's answer, and the run's
                          steps from Diagrid's workflow history
  GET  /api/case          the case file for an address: verdict, receipt, bed
                          bugs, comparables, and the graph, built with Relate
                          from the deployed agent's purchase ledger
  GET  /api/trace         tokens and cost for a session, from Nasiko
  GET  /api/listing       address, rent, bedrooms and bathrooms read from a
                          listing link, to fill in the form (listing.py)

This process never starts a Diagrid worker, so it can't take the deployed
agent's work. It only reads the ledger (Diagrid state store) and the CLIs.
"""

import json
import logging
import os
import re
import subprocess
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

log = logging.getLogger("bedbuggin.web")

NASIKO_AGENT = os.environ.get("WEB_NASIKO_AGENT", "bedbuggin")
DIAGRID_AGENT = os.environ.get("WEB_DIAGRID_AGENT", "bedbuggin")
DIAGRID_PROJECT = os.environ.get("WEB_DIAGRID_PROJECT", "default")
PORT = int(os.environ.get("WEB_PORT", "8787"))
CASE_WORKFLOW = "bedbuggin.case.workflow"  # the turn; its agents are child workflows (durable.py)
WEB_DIR = Path(os.environ.get("WEB_DIR", "web")).resolve()

_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
jobs: dict[str, dict[str, Any]] = {}
_jobs_lock = threading.Lock()


# ------------------------------------------------------------------ helpers
def _run(args: list[str], timeout: int = 60, stdout_only: bool = False) -> tuple[int, str]:
    """Run a CLI and return (exit code, cleaned output). Never logs the output.
    `stdout_only` for JSON output: CLIs print notices on stderr."""
    try:
        p = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return 124, "timed out"
    except FileNotFoundError:
        return 127, f"`{args[0]}` is not installed or not on PATH"
    text = (p.stdout or "") if stdout_only and p.returncode == 0 else (p.stdout or "") + (p.stderr or "")
    return p.returncode, _ANSI.sub("", text).replace("\r", "")


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_time(s: str) -> float:
    return datetime.fromisoformat(s[:26].rstrip("Z")).replace(tzinfo=timezone.utc).timestamp()


def use_deployed_ledger() -> None:
    """Point the ledger at the DEPLOYED agent's records. Dapr scopes state by
    app, so the local `bedbuggin-dev` values in .env would show a different
    ledger. The values are read from the Diagrid CLI and kept in memory only."""
    from .setup_cli import diagrid_values

    os.environ.update(diagrid_values(DIAGRID_AGENT, DIAGRID_PROJECT))
    os.environ.pop("LEDGER_FILE", None)
    os.environ.setdefault("GRAPH_PATH", str(Path("data/web-graph").resolve()))


def question(address: str, asking_rent: float, bedrooms: float | None, bathrooms: float | None, crash: bool) -> str:
    unit = ""
    if bedrooms is not None:
        unit = " It is a studio" if bedrooms == 0 else f" It is a {bedrooms:g} bedroom"
        unit += f" with {bathrooms:g} bath." if bathrooms else "."
    return f"{'#crash ' if crash else ''}Is {address} a rip-off at ${asking_rent:,.0f} a month?{unit}"


def _answer(out: str) -> str | None:
    """The agent's reply out of `nasiko chat` output."""
    m = re.search(r"❯ assistant (.*?)(?:\nsession: |\Z)", out, re.S)
    return m[1].strip() if m else None


# ------------------------------------------------------------------ Diagrid
def find_workflow(started: float) -> str | None:
    """The deployed agent's newest workflow that began after `started`."""
    code, out = _run(["diagrid", "workflow", "list", "--project", DIAGRID_PROJECT, "-o", "json"], 30, stdout_only=True)
    if code != 0:
        return None
    try:
        rows = [r for r in json.loads(out) if r.get("appId") == DIAGRID_AGENT and r.get("name") == CASE_WORKFLOW
                and _parse_time(r["startAt"]) >= started - 5]
    except (ValueError, KeyError):
        return None
    rows.sort(key=lambda r: r["startAt"])
    return rows[0]["workflowId"] if rows else None


def _history(workflow_id: str) -> dict[str, Any] | None:
    code, out = _run(["diagrid", "workflow", "get", workflow_id, "--project", DIAGRID_PROJECT, "-a", DIAGRID_AGENT, "-o", "json"],
                     30, stdout_only=True)
    if code != 0:
        return None
    try:
        return json.loads(out)
    except ValueError:
        return None


def _agent_steps(d: dict[str, Any]) -> list[dict[str, Any]]:
    """One agent's run as Diagrid recorded it: a row per model call or tool call."""
    steps: dict[str, dict[str, Any]] = {}
    for e in sorted(d.get("history", []), key=lambda e: e["date"]):
        m, kind = e.get("metadata", {}), e.get("eventType")
        sid = m.get("task_scheduled_id")
        if kind == "TaskScheduled":
            tool = None
            try:
                tool = json.loads(e.get("input") or "{}").get("tool_call", {}).get("name")
            except ValueError:
                pass
            steps[sid] = {
                "kind": "tool" if m.get("name") == "execute_tool_activity" else "model", "tool": tool,
                "started": e["date"][:19] + "Z", "finished": None, "seconds": None, "state": "running", "_n": int(sid),
            }
        elif kind in ("TaskCompleted", "TaskFailed") and sid in steps:
            s = steps[sid]
            s["finished"] = e["date"][:19] + "Z"
            s["seconds"] = round(_parse_time(e["date"]) - _parse_time(s["started"]), 1)
            s["state"] = "done" if kind == "TaskCompleted" else "failed"
    return sorted(steps.values(), key=lambda s: s["_n"])


def workflow_steps(workflow_id: str) -> dict[str, Any]:
    """The whole turn as Diagrid recorded it. The turn is a parent workflow; each
    of the three agents is a child workflow with its own history. Steps come
    back in order, each tagged with the agent that ran it."""
    from concurrent.futures import ThreadPoolExecutor

    from . import trace
    from .agent import ORDER, TEAM

    ids = [workflow_id, *(trace.child_id(workflow_id, n) for n in range(1, len(ORDER) + 1))]
    with ThreadPoolExecutor(max_workers=len(ids)) as pool:
        parent, *children = pool.map(_history, ids)
    if parent is None:
        return {"workflow_id": workflow_id, "status": "unknown", "agents": [], "steps": []}
    steps: list[dict[str, Any]] = []
    agents = []
    for key, cid, d in zip(ORDER, ids[1:], children):
        ex = (d or {}).get("execution", {})
        mine = _agent_steps(d) if d else []
        agents.append({"key": key, "name": TEAM[key]["name"], "workflow_id": cid,
                       "status": ex.get("status") or "waiting", "steps": len(mine)})
        for st in mine:
            st.pop("_n", None)
            steps.append({"n": len(steps) + 1, "agent": TEAM[key]["name"], **st})
    ex = parent.get("execution", {})
    return {"workflow_id": workflow_id, "status": ex.get("status"), "started": ex.get("startAt"),
            "finished": ex.get("endAt"), "agents": agents, "steps": steps}


# ------------------------------------------------------------------ Nasiko
def session_trace(session: str) -> dict[str, Any]:
    code, out = _run(["nasiko", "observe", "session", session, "--json"], 30, stdout_only=True)
    if code != 0:
        return {"error": out[-300:]}
    try:
        s = json.loads(out)["data"]["session"]
    except (ValueError, KeyError, TypeError):
        return {"error": "unexpected response from nasiko"}
    cost = s.get("cost_summary", {})
    return {
        "session": session, "traces": s.get("num_traces"),
        "tokens": (cost.get("total") or {}).get("tokens"), "prompt_tokens": (cost.get("prompt") or {}).get("tokens"),
        "completion_tokens": (cost.get("completion") or {}).get("tokens"),
        "model_cost_usd": round((cost.get("total") or {}).get("cost") or 0, 4),
        "view_url": f"https://app.nasiko.com/sessions/{session}",
    }


def _chat(args: list[str]) -> tuple[str | None, str]:
    """One `nasiko chat` call -> (answer or None, raw output)."""
    _, out = _run(["nasiko", "chat", "--agent", NASIKO_AGENT, *args], 320)
    return _answer(out), out


def run_job(job: dict[str, Any]) -> None:
    """Ask the deployed agent. If the reply is cut off (the agent died), wait
    for the restarted agent and collect the answer with "continue"."""
    def watch() -> None:  # find the run on Diagrid as soon as it exists
        for _ in range(30):
            wf = find_workflow(job["_t0"])
            if wf:
                from . import trace

                job["workflow_id"], job["session"] = wf, trace.session_from_workflow_id(wf)
                return
            time.sleep(2)

    threading.Thread(target=watch, daemon=True).start()
    answer, out = _chat(["--new", job["question"]])
    if answer is None and "agent_workload_down" in out:  # agent asleep or still starting: one more try
        time.sleep(20)
        job["_t0"] = time.time()
        answer, out = _chat(["--new", job["question"]])
    if answer is not None:
        job.update(status="done", answer=answer, finished=_iso(time.time()))
        return

    # The connection dropped mid-answer: the agent's process died.
    job.update(status="crashed", crashed_at=_iso(time.time()), detail=out.strip()[-200:])
    deadline = time.time() + 420
    while time.time() < deadline and not job.get("session"):
        time.sleep(2)
    if not job.get("session"):
        job.update(status="failed", detail="the run never appeared on Diagrid")
        return
    while time.time() < deadline:
        time.sleep(10)
        answer, out = _chat(["--session-id", job["session"], "continue"])
        if answer is not None:
            job.update(status="done", answer=answer, recovered=True, finished=_iso(time.time()))
            return
        job["status"] = "restarting"  # 503 while the container comes back
    job.update(status="failed", detail=out.strip()[-200:])


# ------------------------------------------------------------------ the case
def case(address: str, asking_rent: float | None) -> dict[str, Any]:
    from . import db, graph, ledger

    if not ledger.load(address)["entries"]:
        return {"found": False, "address": address}
    graph.sync(address)
    if asking_rent:
        graph.set_asking_rent(address, asking_rent)
    cf = graph.case_file(address)
    lid = ledger.address_key(address)
    # The graph as Relate holds it, for drawing: the listing, what it links to,
    # and the purchase that paid for each fact.
    rows = db.read(
        """MATCH (l:Listing {id: $lid})-[r]->(n)
           OPTIONAL MATCH (n)-[:BOUGHT_IN]->(p:Purchase)
           RETURN labels(n)[0] AS type, type(r) AS rel, properties(n) AS props, properties(r) AS rel_props, p.id AS bought_in""",
        {"lid": lid}, limit=200,
    )
    nodes = [{"id": lid, "type": "Listing", "label": cf["listing"].get("address") or address}]
    edges = []
    for i, r in enumerate(rows):
        p = r["props"] or {}
        nid = str(p.get("id") or p.get("url") or p.get("address") or p.get("name") or f"n{i}")
        label = p.get("name") or p.get("address") or p.get("title") or p.get("what") or (f"${p['rent']:,.0f}" if p.get("rent") else nid)
        nodes.append({"id": nid, "type": r["type"], "label": str(label)[:60], "props": p})
        edges.append({"from": lid, "to": nid, "type": r["rel"], **({"props": r["rel_props"]} if r["rel_props"] else {})})
        if r.get("bought_in") and r["type"] != "Purchase":
            edges.append({"from": nid, "to": r["bought_in"], "type": "BOUGHT_IN"})
    seen: set[str] = set()
    nodes = [n for n in nodes if not (n["id"] in seen or seen.add(n["id"]))]
    return {"found": True, **cf, "graph": {"nodes": nodes, "edges": edges}}


# ------------------------------------------------------------------ HTTP
def build_app() -> Any:
    from starlette.applications import Starlette
    from starlette.middleware.cors import CORSMiddleware
    from starlette.requests import Request
    from starlette.responses import JSONResponse
    from starlette.routing import Mount, Route
    from starlette.staticfiles import StaticFiles

    async def health(_: Request) -> JSONResponse:
        return JSONResponse({"ok": True, "nasiko_agent": NASIKO_AGENT, "diagrid_agent": DIAGRID_AGENT})

    async def check(request: Request) -> JSONResponse:
        b = await request.json()
        address = str(b.get("address") or "").strip()
        try:
            rent = float(b.get("asking_rent") or 0)
            beds = None if b.get("bedrooms") in (None, "") else float(b["bedrooms"])
            baths = None if b.get("bathrooms") in (None, "") else float(b["bathrooms"])
        except (TypeError, ValueError):
            return JSONResponse({"error": "asking_rent, bedrooms and bathrooms must be numbers"}, 400)
        if not address or rent <= 0:
            return JSONResponse({"error": "address and asking_rent are required"}, 400)
        with _jobs_lock:
            if any(j["status"] in ("running", "crashed", "restarting") for j in jobs.values()):
                return JSONResponse({"error": "a check is already running; wait for it to finish"}, 409)
            job = {
                "id": uuid.uuid4().hex[:10], "status": "running", "address": address, "asking_rent": rent,
                "crash": bool(b.get("crash")), "question": question(address, rent, beds, baths, bool(b.get("crash"))),
                "started": _iso(time.time()), "_t0": time.time(), "answer": None, "workflow_id": None, "session": None,
            }
            jobs[job["id"]] = job
        threading.Thread(target=run_job, args=(job,), daemon=True).start()
        return JSONResponse(_public(job), 202)

    async def job_status(request: Request) -> JSONResponse:
        job = jobs.get(request.path_params["id"])
        if not job:
            return JSONResponse({"error": "no such job"}, 404)
        out = _public(job)
        if job.get("workflow_id"):
            import anyio

            out["run"] = await anyio.to_thread.run_sync(workflow_steps, job["workflow_id"])
        return JSONResponse(out)

    async def case_route(request: Request) -> JSONResponse:
        import anyio

        address = request.query_params.get("address", "").strip()
        if not address:
            return JSONResponse({"error": "address is required"}, 400)
        try:
            rent = float(request.query_params.get("asking_rent") or 0) or None
        except ValueError:
            rent = None
        return JSONResponse(await anyio.to_thread.run_sync(case, address, rent))

    async def trace_route(request: Request) -> JSONResponse:
        import anyio

        session = request.query_params.get("session", "").strip()
        if not re.fullmatch(r"[A-Za-z0-9_.-]{6,80}", session):
            return JSONResponse({"error": "session is required"}, 400)
        return JSONResponse(await anyio.to_thread.run_sync(session_trace, session))

    async def listing_route(request: Request) -> JSONResponse:
        import anyio

        from . import listing

        url = request.query_params.get("url", "").strip()
        if not url:
            return JSONResponse({"error": "url is required"}, 400)
        return JSONResponse(await anyio.to_thread.run_sync(listing.from_url, url))

    routes = [
        Route("/api/health", health),
        Route("/api/listing", listing_route),
        Route("/api/check", check, methods=["POST"]),
        Route("/api/job/{id}", job_status),
        Route("/api/case", case_route),
        Route("/api/trace", trace_route),
    ]
    if WEB_DIR.is_dir():
        routes.append(Mount("/", app=StaticFiles(directory=str(WEB_DIR), html=True), name="web"))
    app = Starlette(routes=routes)
    # Local dev servers (Vite and friends) on any localhost port may call the API.
    app.add_middleware(CORSMiddleware, allow_origin_regex=r"http://(localhost|127\.0\.0\.1)(:\d+)?", allow_methods=["*"], allow_headers=["*"])
    return app


def _public(job: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in job.items() if not k.startswith("_")}


def main() -> None:
    import uvicorn

    from .logs import setup_logging

    setup_logging()
    use_deployed_ledger()
    log.info("bedbuggin web on http://localhost:%s (serving %s)", PORT, WEB_DIR)
    uvicorn.run(build_app(), host="127.0.0.1", port=PORT, log_level="warning")


if __name__ == "__main__":
    main()
