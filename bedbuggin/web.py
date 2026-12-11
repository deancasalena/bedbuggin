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

HOST = os.environ.get("WEB_HOST", "127.0.0.1")
# Public deployment (Fly.io): a single shared passphrase. No users, no database:
# POST /api/login trades the passphrase for a signed token that expires.
PASSPHRASE = os.environ.get("WEB_PASSPHRASE", "")  # empty = no login (local use)
TOKEN_HOURS = float(os.environ.get("WEB_TOKEN_HOURS", "12"))
ALLOWED_ORIGINS = [o.strip() for o in os.environ.get(
    "WEB_ALLOWED_ORIGINS", "https://bedbuggin.com,http://bedbuggin.com,https://www.bedbuggin.com,http://www.bedbuggin.com"
).split(",") if o.strip()]
# A check that has to BUY its lookups (a new address, or one started fresh) costs
# two RentCast requests; cap how many of those this server will start.
MAX_PAID_RUNS = int(os.environ.get("WEB_MAX_PAID_RUNS", "15"))
_paid_runs = 0
_failed_logins: list[float] = []

_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


def _sign(expires: int) -> str:
    import hashlib
    import hmac

    key = (os.environ.get("WEB_SECRET") or PASSPHRASE).encode()
    return hmac.new(key, str(expires).encode(), hashlib.sha256).hexdigest()


def make_token() -> tuple[str, int]:
    expires = int(time.time() + TOKEN_HOURS * 3600)
    return f"{expires}.{_sign(expires)}", expires


def token_ok(token: str) -> bool:
    import hmac

    try:
        expires, sig = token.split(".", 1)
        return int(expires) > time.time() and hmac.compare_digest(sig, _sign(int(expires)))
    except (ValueError, AttributeError):
        return False


def passphrase_ok(given: str) -> bool:
    """Constant-time check, with a brake on guessing: 10 wrong tries a minute."""
    import hmac

    now = time.time()
    _failed_logins[:] = [t for t in _failed_logins if now - t < 60]
    if len(_failed_logins) >= 10:
        return False
    ok = bool(PASSPHRASE) and hmac.compare_digest(given.strip().encode(), PASSPHRASE.encode())
    if not ok:
        _failed_logins.append(now)
    return ok
jobs: dict[str, dict[str, Any]] = {}
_jobs_lock = threading.Lock()


# ------------------------------------------------------------------ helpers
def _run(args: list[str], timeout: int = 60, stdout_only: bool = False) -> tuple[int, str]:
    """Run a CLI and return (exit code, cleaned output). Never logs the output.
    `stdout_only` for JSON output: CLIs print notices on stderr."""
    if args[0] == "diagrid" and os.environ.get("DIAGRID_API_KEY"):
        args = [*args, "--api-key", os.environ["DIAGRID_API_KEY"]]  # on a server: no interactive login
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
    if os.environ.get("NASIKO_CONFIG_B64"):  # on a server: the CLI's login comes from a secret
        import base64

        cfg = Path.home() / ".nasiko" / "config.json"
        cfg.parent.mkdir(parents=True, exist_ok=True)
        cfg.write_bytes(base64.b64decode(os.environ["NASIKO_CONFIG_B64"]))
        cfg.chmod(0o600)
    if not os.environ.get("WEB_USE_ENV"):  # locally: read the deployed agent's values from the Diagrid CLI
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
def savings(run_receipt: dict[str, Any], run: dict[str, Any]) -> dict[str, Any]:
    """Who saved what in one run. Two different things protect a crashed run:

    - Diagrid: every step that FINISHED before the crash is in the workflow
      history and is replayed, not run again. That covers model calls (tokens)
      and paid lookups alike. This is durable execution, and it is most of it.
    - The ledger: the ONE step that was running when the process died has no
      result in the history, so Diagrid runs it again (activities are "at
      least once"). If that step had already paid, only an idempotency record
      stops a second payment. Ours lives in Diagrid's state store.
    """
    crashes = run_receipt.get("crashes_survived") or []
    if not crashes:
        return {"crashed": False}
    crash = crashes[0]
    died_after, at = crash.get("died_after_step"), crash.get("at") or ""
    lookups = {l["source"]: l for l in run_receipt.get("lookups", [])}
    steps = run.get("steps", [])
    # The interrupted step is the first run of `died_after`; everything before it had finished.
    cut = next((i for i, s in enumerate(steps) if s.get("tool") == died_after), len(steps))
    kept = steps[:cut]
    kept_lookups = [
        {"source": s["tool"], "what": lookups[s["tool"]]["what"], "paid": lookups[s["tool"]]["paid"]}
        for s in kept if s.get("kind") == "tool" and s.get("tool") in lookups and lookups[s["tool"]]["this_run"] == "bought"
    ]
    rerun = lookups.get(died_after) or {}
    rerun_paid = rerun.get("paid", 0.0) if rerun.get("this_run") == "bought" else 0.0
    kept_dollars = round(sum(l["paid"] for l in kept_lookups), 4)
    return {
        "crashed": True, "died_after_step": died_after, "crashed_at": at, "process_that_died": crash.get("process_that_died"),
        "kept_by_diagrid": {
            "steps_not_rerun": len(kept), "model_calls_not_repeated": sum(1 for s in kept if s.get("kind") == "model"),
            "paid_lookups_not_rebought": kept_lookups, "dollars": kept_dollars,
            "how": "Diagrid replays finished steps from the workflow history instead of running them again.",
        },
        "rerun_step": {
            "source": died_after, "what": rerun.get("what"), "paid_first_time": rerun_paid, "paid_on_rerun": 0.0,
            "reused_from_ledger": rerun.get("rerun_reuses", 0) > 0,
            "how": "Diagrid re-ran this step because it never reported back. The ledger in Diagrid's state store "
                   "showed it was already paid for, so nothing was bought again.",
        },
        "restart_from_scratch_would_have_repeated": {
            "model_calls": sum(1 for s in kept if s.get("kind") == "model"),
            "dollars_of_lookups": round(kept_dollars + rerun_paid, 4),
        },
    }


def case(address: str, asking_rent: float | None, workflow: str | None = None) -> dict[str, Any]:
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
    out = {"found": True, **cf, "graph": {"nodes": nodes, "edges": edges}}
    if workflow:  # diagnostics for this run alone
        out["run_receipt"] = ledger.receipt(address, run=workflow)
        out["savings"] = savings(out["run_receipt"], workflow_steps(workflow))
    return out


# ------------------------------------------------------------------ HTTP
def build_app() -> Any:
    import anyio
    from starlette.applications import Starlette
    from starlette.middleware.cors import CORSMiddleware
    from starlette.requests import Request
    from starlette.responses import JSONResponse
    from starlette.routing import Mount, Route
    from starlette.staticfiles import StaticFiles

    def authed(request: Request) -> bool:
        if not PASSPHRASE:
            return True
        header = request.headers.get("authorization", "")
        return header.lower().startswith("bearer ") and token_ok(header[7:].strip())

    denied = JSONResponse({"error": "sign in first: POST /api/login with the passphrase", "login_required": True}, 401)

    async def health(_: Request) -> JSONResponse:
        return JSONResponse({"ok": True, "login_required": bool(PASSPHRASE), "nasiko_agent": NASIKO_AGENT,
                             "diagrid_agent": DIAGRID_AGENT})

    async def login(request: Request) -> JSONResponse:
        try:
            given = str((await request.json()).get("passphrase") or "")
        except ValueError:
            given = ""
        if not PASSPHRASE:
            return JSONResponse({"token": "", "login_required": False})
        if not passphrase_ok(given):
            await anyio.sleep(1)
            return JSONResponse({"error": "wrong passphrase"}, 401)
        token, expires = make_token()
        return JSONResponse({"token": token, "expires": _iso(expires)})

    async def check(request: Request) -> JSONResponse:
        if not authed(request):
            return denied
        b = await request.json()
        address = str(b.get("address") or "").strip()
        try:
            rent = float(b.get("asking_rent") or 0)
            beds = None if b.get("bedrooms") in (None, "") else float(b["bedrooms"])
            baths = None if b.get("bathrooms") in (None, "") else float(b["bathrooms"])
        except (TypeError, ValueError):
            return JSONResponse({"error": "asking_rent, bedrooms and bathrooms must be numbers"}, 400)
        if not address or rent <= 0 or len(address) > 200:
            return JSONResponse({"error": "address and asking_rent are required"}, 400)
        from . import graph, ledger

        fresh = bool(b.get("fresh"))
        known = await anyio.to_thread.run_sync(lambda: bool(ledger.load(address)["entries"]))
        global _paid_runs
        if PASSPHRASE and (fresh or not known):  # public server: this run spends real lookups, so ration them
            if _paid_runs >= MAX_PAID_RUNS:
                return JSONResponse({"error": f"this demo server has used its {MAX_PAID_RUNS} paid checks; "
                                              "untick “start fresh” and check an address that is already on file"}, 429)
            _paid_runs += 1
        if fresh and known:
            # Forget the address first, so this run starts from nothing and buys every lookup itself.
            def wipe() -> None:
                ledger.forget(address)
                graph.forget(address)

            await anyio.to_thread.run_sync(wipe)
        with _jobs_lock:
            if any(j["status"] in ("running", "crashed", "restarting") for j in jobs.values()):
                return JSONResponse({"error": "a check is already running; wait for it to finish"}, 409)
            job = {
                "id": uuid.uuid4().hex[:10], "status": "running", "address": address, "asking_rent": rent,
                "crash": bool(b.get("crash")), "fresh": fresh, "question": question(address, rent, beds, baths, bool(b.get("crash"))),
                "started": _iso(time.time()), "_t0": time.time(), "answer": None, "workflow_id": None, "session": None,
            }
            jobs[job["id"]] = job
        threading.Thread(target=run_job, args=(job,), daemon=True).start()
        return JSONResponse(_public(job), 202)

    async def job_status(request: Request) -> JSONResponse:
        if not authed(request):
            return denied
        job = jobs.get(request.path_params["id"])
        if not job:
            return JSONResponse({"error": "no such job"}, 404)
        out = _public(job)
        if job.get("workflow_id"):
            out["run"] = await anyio.to_thread.run_sync(workflow_steps, job["workflow_id"])
        return JSONResponse(out)

    async def case_route(request: Request) -> JSONResponse:
        if not authed(request):
            return denied
        address = request.query_params.get("address", "").strip()
        if not address:
            return JSONResponse({"error": "address is required"}, 400)
        try:
            rent = float(request.query_params.get("asking_rent") or 0) or None
        except ValueError:
            rent = None
        workflow = request.query_params.get("workflow", "").strip()
        if workflow and not re.fullmatch(r"bb-[A-Za-z0-9_.\-]{6,200}", workflow):
            workflow = ""
        return JSONResponse(await anyio.to_thread.run_sync(case, address, rent, workflow or None))

    async def trace_route(request: Request) -> JSONResponse:
        if not authed(request):
            return denied
        session = request.query_params.get("session", "").strip()
        if not re.fullmatch(r"[A-Za-z0-9_.-]{6,80}", session):
            return JSONResponse({"error": "session is required"}, 400)
        return JSONResponse(await anyio.to_thread.run_sync(session_trace, session))

    routes = [
        Route("/api/health", health),
        Route("/api/login", login, methods=["POST"]),
        Route("/api/check", check, methods=["POST"]),
        Route("/api/job/{id}", job_status),
        Route("/api/case", case_route),
        Route("/api/trace", trace_route),
    ]
    if WEB_DIR.is_dir():
        routes.append(Mount("/", app=StaticFiles(directory=str(WEB_DIR), html=True), name="web"))
    app = Starlette(routes=routes)
    # Local dev servers (Vite and friends) on any localhost port may call the API.
    # and so may the public page; the token travels in the Authorization header, not a cookie.
    app.add_middleware(CORSMiddleware, allow_origins=ALLOWED_ORIGINS,
                       allow_origin_regex=r"http://(localhost|127\.0\.0\.1)(:\d+)?", allow_methods=["*"], allow_headers=["*"])
    return app


def _public(job: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in job.items() if not k.startswith("_")}


def main() -> None:
    import uvicorn

    from .logs import setup_logging

    setup_logging()
    use_deployed_ledger()
    log.info("bedbuggin web on http://localhost:%s (serving %s)", PORT, WEB_DIR)
    uvicorn.run(build_app(), host=HOST, port=PORT, log_level="warning")


if __name__ == "__main__":
    main()
