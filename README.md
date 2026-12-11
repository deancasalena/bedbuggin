# bedbuggin

**Is this apartment a rip-off?** Give it an address and the asking rent. A team of three agents works
the case: **Records** buys the property record and a rent estimate, **Street** checks San Francisco
bed bug complaints and the web, and **Judge** answers with a verdict and a receipt.

Kill it halfway through, after it has paid for its lookups, and the same run finishes **without buying
anything twice**. That is Diagrid's durable execution alone: the app does no deduplication of its own.

Built at Durable Agents Hack Day (2026-12-11) with CrewAI, Diagrid Catalyst, Relate by Neo4j and Nasiko.

> Example: *"Is 1450 Franklin St, San Francisco, CA 94109 a rip-off at $3,400 a month? 1 bed, 1 bath."*

## How it works

```mermaid
flowchart LR
    you([You, in Nasiko chat]) --> nasiko[Nasiko<br/>hosts the agent · traces · tokens]
    nasiko --> agent[CrewAI team<br/>Records → Street → Judge]
    agent <-- every step checkpointed --> diagrid[Diagrid Catalyst<br/>durable workflow]
    agent --> tools[tools.py]
    tools --> ledger[(Purchase ledger<br/>Diagrid state store)]
    tools --> graph[(Case-file graph<br/>Relate)]
    tools --> rentcast[RentCast<br/>paid]
    tools --> exa[Exa<br/>paid]
    tools --> sf311[SF 311<br/>free]
```

One question is one parent workflow on Diagrid that runs three CrewAI agents in order. Each agent
is its own child workflow, so each handoff is a saved step:

| Agent | Tools | Source | Cost |
| --- | --- | --- | --- |
| **Records** | `property_record`, `rent_estimate` | RentCast | paid ($0.20 list price each) |
| **Street** | `bedbug_reports`, `web_search` | SF 311 open data, Exa | free, and about $0.007 |
| **Judge** | `case_file`, `run_cypher` | the graph | free: verdict + receipt |

Each agent ends with a short handoff note, which the next agent gets in its context. A crash resumes
inside the agent that was working; agents that already finished are replayed from history, not re-run.

### What each sponsor's product does here

- **Diagrid Catalyst** runs each agent's loop as a durable workflow and the handoffs between them as
  a parent workflow. Every model call, tool call and handoff is a saved step. After a crash, finished steps are replayed from history, not re-run
  (`bedbuggin/durable.py`). Its state store also holds the purchase ledger.
- **Relate by Neo4j** holds the case file as a graph: listing, owner, rent estimate, comparable units,
  bed bug complaints, web pages, and the purchase that paid for each fact (`bedbuggin/graph.py`).
  Check two apartments and they link up wherever they share an owner, a comparable or a complaint.
- **Nasiko** hosts the container, restarts it when it dies, and traces every model and tool call with
  token counts.
- **CrewAI** defines the three agents (role, goal, instructions) and their tools
  (`bedbuggin/agent.py`, `bedbuggin/tools.py`). Diagrid's runner wraps one CrewAI agent at a time, so
  the team is three durable agent workflows chained by a parent workflow (`case_workflow` in
  `bedbuggin/durable.py`), not a CrewAI `Crew` object.

### What the ledger is, and is not

Every lookup is written to a ledger in Diagrid's state store (`bedbuggin/ledger.py`): what was bought,
by which process, in which run, and what it cost. It is a **record**. The app does not check it before
buying, so it is not what stops a second payment. Diagrid is: a step that finished is in the workflow
history and is replayed after a crash, never run again.

The ledger does three jobs: the receipt in every answer, the crash record (the dying process writes
"I died here" before it exits), and rebuilding the graph, because a Nasiko container on the free plan
has no disk that survives a restart (`graph.sync()`).

What durable execution cannot cover: a kill *inside* a paying step, after the payment and before the
step reports back. Diagrid runs steps at least once, so that step is re-run and pays again. The run's
receipt would show the lookup bought twice. `LEDGER_DEDUP=1` turns the ledger into an idempotency check
for that case; it is off, and the demo does not need it.

## The recovery demo

1. Set `CRASH_DEMO=1` on the agent (a Nasiko secret, or in `.env` locally) and restart it.
2. Ask a question containing `#crash` (the page's "Check and kill agent mid-run" button does this):
   *"#crash Is 111 Jones St, San Francisco, CA 94102 a rip-off at $2,600 a month? It is a studio with 1 bath."*
3. Records buys the property record and the rent estimate, finishes, and hands off to Street. As
   Street's first tool (`bedbug_reports`) starts, the process kills itself (`os._exit`, like an
   out-of-memory kill). Both paid lookups are done and saved in Diagrid's history by then.
4. The chat shows *"The connection to the agent was lost before it finished replying."* Nasiko
   restarts the container (20 to 90 seconds). Diagrid hands the same workflow to the new process:
   - everything Records did, both paid lookups included, is **not** re-run (replayed from history);
   - the handoff to Street is **not** repeated;
   - `bedbug_reports`, which never reported back, runs on the new process; then the rest of the run.
5. Type **continue** in the same chat (the page does this for you). The run finishes and answers
   *"↻ Recovered after a restart…"* with the verdict. The run's receipt shows each lookup bought once,
   by two different processes, and the crash record.

Verified on Nasiko's hosted free cluster on 2026-12-11 with real RentCast, Exa and SF 311 data.

Where to look: the Diagrid Console (**Monitor → Workflows**, same workflow id before and after), the
agent logs (`grep -E "RECOVERY|LEDGER|CRASH_DEMO"`), and the Nasiko trace for the session.

## Run it locally

You need Python 3.12 and [uv](https://docs.astral.sh/uv/).

```bash
uv sync
cp .env.example .env
uv run tools-demo        # every tool, no model, no Diagrid; paid sources return canned data
uv run pytest -q
```

`tools-demo` works with no keys at all. The ledger is then a local file (`data/ledger.json`) and the graph is `data/bedbuggin-graph`;
delete both to start fresh.

For a full durable run you need a model key and a Diagrid connection:

```bash
diagrid login
uv run diagrid-env bedbuggin-dev     # writes the four DAPR_* values into .env without printing them
uv run ask "Is 1450 Franklin St, San Francisco, CA 94109 a rip-off at \$3,400 a month? 1 bed, 1 bath."
```

Use the `bedbuggin-dev` Diagrid agent for local runs and `bedbuggin` for the deployed one. Two
processes on the same agent name take each other's work.

### Keys

All keys go in `.env`, which git ignores. **Never commit a key or paste one into chat or an issue.**

| Variable | Needed for | Without it |
| --- | --- | --- |
| `OPENAI_API_KEY` | the model (`uv run ask`, `uv run serve`) | the agent can't run; `tools-demo` still works |
| `DAPR_*` (four values) | durable runs on Diagrid | `ask`/`serve` explain what is missing |
| `RENTCAST_API_KEY` | real property and rent data | canned data, marked `simulated` |
| `EXA_API_KEY` | real web search | canned data, marked `simulated` |

RentCast's free plan is 50 requests a month and each real check uses two. Develop with canned data
(`BEDBUGGIN_FIXTURES=1` forces it) and spend real requests only on real test runs.

## Deploy to Nasiko

1. In the Nasiko console: **Deploy → From GitHub**, pick this repo and `main`, name it `bedbuggin`.
   Leave **Persistent storage** off.
2. On the agent's page add secrets: the four `DAPR_*` values for the `bedbuggin` Diagrid agent,
   `RENTCAST_API_KEY`, `EXA_API_KEY`, and `CRASH_DEMO=1` for the demo.
3. Attach an LLM config (your OpenAI key and the model in `MODEL`).
4. **Stop**, then **Start** the agent so it picks up the secrets. Then **Try it**.

`STARTER_README.md` and `BUILD_NOTES.md` have the long version of every step and every problem the
starter's authors hit. Bump `version` in `AgentCard.json` for each deploy.

## The demo page (frontend)

`web/` holds a static page. `bedbuggin/web.py` is a small local server that serves it and gives it a
JSON API. The browser never talks to Nasiko or Diagrid: the server does, through the `nasiko` and
`diagrid` CLIs you are signed in to, so no key reaches the page.

```
browser → local server (uv run web) → Nasiko → deployed agent → Diagrid · Relate · RentCast · Exa · SF 311
```

```bash
uv run web          # http://localhost:8787  (serves web/index.html and /api/*)
```

Needs: `diagrid login` and `nasiko auth login` done on this machine, and the agent deployed on
Nasiko. It does **not** need the model key or the data-source keys.

**Who owns what.** The page's source is the React app in `frontend/` (Vite). `web/index.html` and
`web/assets/` are its build output, committed so `uv run web` needs no Node: edit `frontend/src`,
then run `npm --prefix frontend install` once and `npm --prefix frontend run build`. For hot reload,
`npm --prefix frontend run dev` serves it on port 5173 and proxies `/api` to the server on 8787.
With no server answering (or with `?mock` in the URL) the page replays `web/samples/` instead. Don't change `bedbuggin/web.py`'s response shapes
without updating this section. A dev server on another localhost port (Vite etc.) may call the API:
CORS allows any `http://localhost:*` origin.

### API

**`POST /api/check`** starts one check on the deployed agent. One at a time: a second call while one
is running returns `409`.

```json
{ "address": "640 Eddy St, San Francisco, CA 94109", "asking_rent": 2300,
  "bedrooms": 0, "bathrooms": 1, "crash": false }
```

`bedrooms: 0` means a studio; `bedrooms` and `bathrooms` are optional. `crash: true` adds `#crash`
to the question, so the agent kills its own process right after paying for the rent estimate (the
agent needs the `CRASH_DEMO=1` secret, which the deployed one has). Returns `202` with the job.

**`GET /api/job/{id}`** — poll this every 2 seconds.

```json
{ "id": "01882b7491",
  "status": "running | crashed | restarting | done | failed",
  "address": "…", "asking_rent": 2300, "crash": false,
  "question": "Is 640 Eddy St… a rip-off at $2,300 a month? It is a studio with 1 bath.",
  "started": "2026-12-11T21:44:02Z", "finished": "…",
  "answer": "**RIP-OFF** — …markdown from the agent…",
  "recovered": true,
  "workflow_id": "bb-ses_…", "session": "ses_…",
  "run": { "workflow_id": "…", "status": "running | completed | failed",
           "agents": [ { "key": "records", "name": "Records", "workflow_id": "bb-…01", "status": "completed | running | waiting", "steps": 5 },
                       { "key": "street", "name": "Street", "workflow_id": "bb-…02", "status": "waiting", "steps": 0 },
                       { "key": "judge", "name": "Judge", "workflow_id": "bb-…03", "status": "waiting", "steps": 0 } ],
           "steps": [ { "n": 1, "agent": "Records", "kind": "model", "tool": null, "started": "…", "finished": "…", "seconds": 1.8, "state": "done" },
                      { "n": 2, "agent": "Records", "kind": "tool", "tool": "property_record", "seconds": 1.3, "state": "done" },
                      { "n": 4, "agent": "Records", "kind": "tool", "tool": "rent_estimate", "seconds": null, "state": "running" } ] } }
```

- `status`: `running` → `done` for a normal check. With `crash: true`: `running` → `crashed` (the
  agent died) → `restarting` (Nasiko is bringing the container back; 25 seconds to 3 minutes) →
  `done` with `recovered: true`. The server sends the "continue" message itself.
- `run` appears a few seconds after the start and is Diagrid's own history. `run.agents` is the
  team in order, each with its own workflow and status (`waiting` until the handoff reaches it);
  `run.steps` is every model call and tool call across the three agents, each tagged with `agent`.
  About 13 steps for a full check. The step that spans the crash stays `running` while the agent
  is down, then finishes with a large `seconds`: that is the one to mark "died here, resumed".
- `answer` is the agent's prose (markdown). For numbers, use `/api/case`, not the prose.

**`GET /api/case?address=…&asking_rent=…`** — the structured result, read from the deployed agent's
purchase ledger and built into a Relate graph locally. Call it when the job is `done` (it also works
mid-run and fills in as lookups land). `{"found": false}` until the first lookup is bought.

```json
{ "found": true,
  "listing": { "address": "…", "asking_rent": 2300, "bedrooms": 0, "estimate": 1950, "estimate_low": 1660, "estimate_high": 2240, "year_built": 1925 },
  "verdict": { "call": "RIP-OFF | FAIR | GOOD DEAL | CAN'T SAY", "why": "asking is 17.9% above the estimate; …",
               "percent_vs_estimate": 17.9, "dollars_vs_estimate": 350, "comparable_median": 1895,
               "comparables_cheaper_than_asking": 3, "comparables_total": 5,
               "bed_bug_warning": "1 bed bug complaint(s) on record at this building" },
  "comparables": [ { "address": "669 Ellis St, Apt 7…", "rent": 1895, "bedrooms": 0, "sqft": 300, "miles": 0.1, "similarity": 0.98 } ],
  "bed_bug_complaints": { "same_building": 1, "nearby_total": 26, "within_metres": 150, "most_recent": "2026-10-19",
                          "reports_shown": [ { "id": "…", "date": "2020-03-12", "status": "Closed", "address": "640 Eddy St", "meters_away": 0, "same_building": true } ] },
  "owners": [ { "name": "…", "type": "Organization", "other_listings_checked": [] } ],
  "web": [ { "title": "…", "url": "…", "published": "…", "excerpt": "…" } ],
  "receipt": { "lookups": [ { "source": "rent_estimate", "what": "RentCast rent estimate + comparables", "paid": 0.2,
                              "bought_by_process": "2bd2f1b2", "bought_at": "…", "reused_after_restart": 1, "simulated": false } ],
               "total_paid": 0.207, "times_a_restart_would_have_paid_again": 1, "saved_by_not_paying_twice": 0.2,
               "crashes_survived": [ { "process_that_died": "981ff037", "died_after_step": "rent_estimate", "at": "…", "cause": "CRASH_DEMO: …" } ],
               "processes_involved": [ "2bd2f1b2", "ca766d0c" ] },
  "graph": { "nodes": [ { "id": "640-eddy-st-…", "type": "Listing | Owner | RentEstimate | Comparable | Complaint | WebPage | Purchase", "label": "…", "props": {} } ],
             "edges": [ { "from": "…", "to": "…", "type": "OWNED_BY | HAS_ESTIMATE | COMPARABLE_TO | NEAR | MENTIONED_IN | PAID_FOR | BOUGHT_IN" } ] } }
```

`verdict.bed_bug_warning` and `receipt.lookups[].possible_double_charge` appear only when they apply.
`receipt.crashes_survived` is empty unless a crash was recorded for that address.

**`GET /api/trace?session=…`** — Nasiko's numbers for the job's `session`.

```json
{ "session": "ses_…", "traces": 1, "tokens": 18067, "prompt_tokens": 17609, "completion_tokens": 458,
  "model_cost_usd": 0.0199, "view_url": "https://app.nasiko.com/sessions/ses_…" }
```

**`GET /api/health`** — `{ "ok": true, … }`.

### The public backend (api.bedbuggin.com)

The same server also runs on Fly.io as the app `bedbuggin-api`, so the page at bedbuggin.com can run
live checks. It is protected by one shared passphrase: no users, no database.

```
bedbuggin.com (GitHub Pages, static)  →  api.bedbuggin.com (Fly.io, bedbuggin/web.py)  →  Nasiko → agent
```

**What the page must do**

1. Pick the API base: same origin on `localhost` (`uv run web`), otherwise `https://api.bedbuggin.com`.
2. `GET /api/health` returns `"login_required": true` on the public backend.
3. `POST /api/login` with `{ "passphrase": "…" }` returns `{ "token": "…", "expires": "…" }`, or `401`.
   Keep the token in `sessionStorage` and send it on every other call as
   `Authorization: Bearer <token>`. It lasts 12 hours. No cookies are used.
4. Any endpoint answers `401` with `"login_required": true` when the token is missing or expired:
   ask for the passphrase again.
5. `POST /api/check` can answer `429` when the server has used its allowance of new addresses (each
   new address buys two RentCast lookups; addresses already checked are always allowed). Show the
   `error` text.
6. If the API can't be reached at all, fall back to sample mode (`web/samples/`).

The page does all six in `frontend/src/api.js` (`liveApi` and `connect`); the passphrase field is in
`frontend/src/App.jsx`. The token is kept under the `bedbuggin_token` key.

**Running it**

```bash
fly deploy --app bedbuggin-api --remote-only      # after changing bedbuggin/web.py
fly logs --app bedbuggin-api
```

Its secrets (set with `fly secrets`): `WEB_PASSPHRASE`, `WEB_SECRET` (signs tokens),
`DIAGRID_API_KEY` (read-only, project-scoped), `NASIKO_CONFIG_B64` (the `nasiko` CLI's login), and the
deployed agent's four `DAPR_*` values for reading the ledger. Two of these expire on 2026-12-18: the
Diagrid key and the Nasiko login. Other settings: `WEB_MAX_NEW_ADDRESSES` (default 8, counted since
the server started) and `WEB_ALLOWED_ORIGINS`.

The passphrase is in Dean's local `.env` as `BEDBUGGIN_SITE_PASSPHRASE`. Change it with
`fly secrets set WEB_PASSPHRASE=… --app bedbuggin-api`.

### Which panel shows which sponsor

| Panel | Data | Sponsor it shows |
| --- | --- | --- |
| Verdict and answer | `case.verdict`, `job.answer` | CrewAI (the Judge's answer) |
| The team and its handoffs | `job.run.agents` | CrewAI + Diagrid |
| Run timeline | `job.run.steps`, `job.workflow_id` | Diagrid |
| Case-file graph | `case.graph` | Relate by Neo4j |
| Tokens and cost | `/api/trace` | Nasiko |
| Receipt | `case.receipt` | the ledger (Diagrid state store) |

### Building the page without the server

The server needs Dean's `nasiko` and `diagrid` logins, so it runs on his laptop. To build the page
anywhere else, use the real responses saved in `web/samples/`:

| File | What it is |
| --- | --- |
| `web/samples/job-restarting.json` | `GET /api/job/{id}` mid-crash: the agent is down, step 4 still `running` |
| `web/samples/job-done-recovered.json` | the same job finished after the restart (`recovered: true`; step 4, Records' `rent_estimate`, took 39 seconds) |
| `web/samples/case.json` | `GET /api/case` for 111 Jones St, with a crash on the receipt and the full graph |
| `web/samples/trace.json` | `GET /api/trace` for that job's session |

Fetch them with relative URLs (`samples/case.json`) while developing, then switch to `/api/...`.

### What a check costs

Every check buys its lookups: two RentCast requests (50 free a month, then $0.20 each) and one Exa
search. The page always starts a check fresh (`"fresh": true` on `POST /api/check` forgets what was on
file for the address first), so the same address can be re-run and behaves the same each time. The
public backend stops after `WEB_MAX_PAID_RUNS` (default 15) until it is restarted.

Each crash makes Nasiko wait longer before restarting the container (25 seconds, then 90, then
minutes), and the wait resets after about ten minutes without a crash, so don't crash it repeatedly
right before recording.

**Per-run diagnostics.** `GET /api/case?…&workflow=<job.workflow_id>` adds two fields for that run
alone: `run_receipt` (each lookup with `times_bought`, `paid`, the process that bought it, and
`crashes_survived`) and `savings` (`kept_by_diagrid`: the finished steps, model calls and paid lookups
that were not repeated; `rerun_step`: the one step that ran again).

## Where things live

| File | What it is |
| --- | --- |
| `bedbuggin/agent.py` | The three agents: role, goal, instructions, tools |
| `bedbuggin/tools.py` | The six tools. Start here to add a source |
| `bedbuggin/sources.py` | One function per outside API, plus the canned data |
| `bedbuggin/ledger.py` | The purchase ledger: a record of every lookup, the receipt, the crash record |
| `bedbuggin/graph.py` | Ledger → graph, the case file, and the verdict arithmetic |
| `bedbuggin/db.py` | The only code that touches Relate |
| `bedbuggin/durable.py` | The parent workflow that chains the agents; each agent as a Diagrid workflow; the crash demo |
| `bedbuggin/server.py` | The A2A server Nasiko talks to |
| `bedbuggin/web.py` | Local server for the demo page: `/api/*` and the files in `web/` |
| `web/` | The demo page (static files), published to bedbuggin.com by `.github/workflows/pages.yml` |
| `Dockerfile.web`, `fly.toml` | The public backend on Fly.io (`bedbuggin-api`) |
| `AgentCard.json` | Name, description, skills, version |

To add a data source: write the fetch function in `sources.py`, a `@tool` in `tools.py` that calls it
through `_lookup(...)`, an `ingest` branch in `graph.py`, and add the tool to one agent in `agent.py`.

## What is real and what is simulated

- **Real:** SF 311 bed bug data (live city open data), Diagrid workflows, the ledger, the graph, the
  restart and the recovery. The kill is triggered by the agent itself, on request.
- **Real when a key is set, otherwise canned and labelled `simulated`:** RentCast and Exa.
- **Verdict:** plain arithmetic in `graph.verdict()` (asking rent against the estimate's range), so
  the same facts always give the same call and a restart can't change it.
- **Scope:** bed bug data covers San Francisco only.

## Credits

Started from [jpadams/durable-agents-starter-repo](https://github.com/jpadams/durable-agents-starter-repo)
(the event's starter). From it we kept the Nasiko A2A server, the Diagrid runner wiring, trace
propagation, same-turn crash recovery, and the container setup. Built at the hack day: the apartment
domain, all tools and data sources, the purchase ledger, the writable graph and its rebuild from the
ledger, the verdict, and the crash point that lands after a paid call. The ledger idea follows
[nasiko-ankit/brief-graph-diagrid](https://github.com/nasiko-ankit/brief-graph-diagrid).

Diagrid's `diagrid` package is BUSL-1.1; the other pieces are open source.
