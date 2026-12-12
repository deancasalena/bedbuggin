# bedbuggin

**Is this apartment a rip-off?** Give it a San Francisco address and the asking rent. A team of three
AI agents works the case: **Records** buys the property record and a rent estimate, **Street** checks
bed bug complaints and the web, and **Judge** answers with a verdict and a receipt.

Kill it halfway through, after it has paid for its lookups, and the same run finishes **without buying
anything twice**. That is Diagrid's durable execution alone: the app does no deduplication of its own.

Built at Durable Agents Hack Day (2026-12-11) with CrewAI, Diagrid Catalyst, Relate by Neo4j and Nasiko.

- **Try it:** <https://bedbuggin.com> (live checks need the passphrase)
- **Example:** *"Is 111 Jones St, San Francisco, CA 94102 a rip-off at $2,600 a month? It is a studio with 1 bath."*

## How it works

```mermaid
flowchart LR
    page([bedbuggin.com]) --> api[Backend on Fly.io<br/>bedbuggin/web.py]
    api --> nasiko[Nasiko<br/>hosts the agent · restarts it · counts tokens]
    nasiko --> team[CrewAI team<br/>Records → Street → Judge]
    team <-- every step saved --> diagrid[Diagrid Catalyst<br/>parent workflow + one child per agent]
    team --> tools[tools.py]
    tools --> rentcast[RentCast<br/>paid]
    tools --> exa[Exa<br/>paid]
    tools --> sf311[SF 311<br/>free]
    tools --> ledger[(Purchase record<br/>Diagrid state store)]
    tools --> graph[(Case-file graph<br/>Relate)]
```

One question is one parent workflow on Diagrid that runs three CrewAI agents in order. Each agent is
its own child workflow, so every model call, every tool call and every handoff is a saved step.

| Agent | Tools | Source | Cost |
| --- | --- | --- | --- |
| **Records** | `property_record`, `rent_estimate` | RentCast | $0.20 each at list price |
| **Street** | `bedbug_reports`, `web_search` | SF 311 open data, Exa | free, and about $0.007 |
| **Judge** | `case_file`, `run_cypher` | the graph | free: verdict and receipt |

Each agent ends with a short handoff note, which the next agent gets in its context. The verdict is
plain arithmetic (`graph.verdict()`: asking rent against the estimate's range), so the same facts
always give the same call.

### What each sponsor's product does

- **Diagrid Catalyst** runs each agent's loop as a durable workflow, and the handoffs between agents
  as a parent workflow (`case_workflow` in `bedbuggin/durable.py`). After a crash it hands the same
  workflow to the new process and replays the finished steps from history. Its state store holds the
  purchase record.
- **CrewAI** defines the three agents (role, goal, instructions) and their tools
  (`bedbuggin/agent.py`, `bedbuggin/tools.py`). Diagrid's runner wraps one CrewAI agent at a time, so
  the team is three durable agent workflows chained by a parent workflow, not a CrewAI `Crew` object.
- **Nasiko** hosts the agent's container, restarts it when it dies, routes model calls (the model key
  never sits in the container), and traces each run with token counts.
- **Relate by Neo4j** holds the case file as an embedded graph: the listing, linked to its owner, rent
  estimate, comparable units, bed bug complaints, web pages, and the purchase that paid for each fact
  (`bedbuggin/graph.py`). The Judge reads it to write the verdict.

## The recovery demo

1. On the page, press **Check and kill agent mid-run**. (In a chat, start a *new* conversation and put
   `#crash` in the question. The agent needs the `CRASH_DEMO=1` secret; the deployed one has it.)
2. Records buys the property record and the rent estimate, finishes, and hands off to Street.
3. As Street's first tool (`bedbug_reports`) starts, the agent kills its own process (`os._exit`, like
   an out-of-memory kill). Both paid lookups are done and saved in Diagrid's history by then.
4. Nasiko restarts the container (25 to 90 seconds). Diagrid hands the same workflow to the new process:
   - everything Records did, both paid lookups included, is replayed from history, **not** run again;
   - the handoff to Street is **not** repeated;
   - `bedbug_reports`, which never reported back, runs on the new process, then the rest of the run.
5. The run finishes with the same verdict. Its receipt shows every lookup bought exactly once, by two
   different processes, and the crash record. (In a Nasiko chat, type `continue` to collect the
   answer; the page's backend does that for you.)

Verified on Nasiko's hosted free cluster on 2026-12-11 with real RentCast, Exa and SF 311 data: a kill
11 seconds in, recovery in 43 to 68 seconds, one workflow ID before and after.

**Where to see it**

| Where | What shows the crash |
| --- | --- |
| The page | The stepper turns red at "Agent killed"; under "Saved steps" the bed bug step reads "died here", then "died, resumed"; "What the crash did not cost" lists what was not repeated |
| Diagrid Console → Monitor → Workflows | The parent workflow (ID ending `00`) completed, with three children (`01`, `02`, `03`). In Street's child, the bed bug step takes about 30 seconds while the others take one to three. Diagrid has no "crashed" label: it only sees a step that did not report back |
| Nasiko → agent → Logs | Search `RECOVERY`: the new process picking the run up, next to a fresh "Started server process" |
| The run's receipt | The crash record: which process died, at which step, when, and why. The agent writes it to Diagrid's state store just before it exits |

### What durable execution covers, and what it doesn't

Every lookup is written to a ledger in Diagrid's state store (`bedbuggin/ledger.py`): what was bought,
by which process, in which run, and what it cost. It is a **record**. The app does not check it before
buying, so it is not what stops a second payment. Diagrid is: a step that finished is in the workflow
history and is replayed after a crash, never run again.

The ledger does three jobs: the receipt, the crash record, and rebuilding the graph after a restart
(`graph.sync()`), because a Nasiko container on the free plan has no disk that survives one.

What durable execution cannot cover is a kill *inside* a paying step, after the payment and before the
step reports back. Diagrid runs a step at least once, so that step is re-run and pays again; the run's
receipt would show the lookup bought twice. `LEDGER_DEDUP=1` turns the ledger into an idempotency check
for that case. It is off, and the demo does not rely on it.

## What is real and what is simulated

- **Real:** the SF 311 bed bug data, the RentCast and Exa lookups, the Diagrid workflows, the container
  restart, and the recovery.
- **Triggered by us:** the kill. The agent exits its own process on request.
- **Canned when a key is missing:** RentCast and Exa return fixture data marked `simulated` if their
  key is not set (`BEDBUGGIN_FIXTURES=1` forces it). The deployed agent has real keys.
- **Not billed so far:** RentCast's free plan covers 50 requests a month; the $0.20 on the receipt is
  the list price per request.
- **Scope:** bed bug data covers San Francisco only.

## Run it locally

You need Python 3.12 and [uv](https://docs.astral.sh/uv/).

```bash
uv sync
cp .env.example .env
uv run tools-demo        # every tool, no model, no Diagrid; paid sources return canned data
uv run pytest -q
```

`tools-demo` works with no keys. The ledger is then a local file (`data/ledger.json`) and the graph is
`data/bedbuggin-graph`; delete both to start again.

For a full durable run you need a model key and a Diagrid connection:

```bash
diagrid login
uv run diagrid-env bedbuggin-dev     # writes the four DAPR_* values into .env without printing them
uv run ask "Is 111 Jones St, San Francisco, CA 94102 a rip-off at \$2,600 a month? It is a studio with 1 bath."
```

Use the `bedbuggin-dev` Diagrid agent for local runs and `bedbuggin` for the deployed one. Two
processes on the same agent name take each other's work.

### Keys

All keys go in `.env`, which git ignores. **Never commit a key or paste one into chat or an issue.**

| Variable | Needed for | Without it |
| --- | --- | --- |
| `OPENAI_API_KEY` | the model (`uv run ask`, `uv run serve`) | the agent can't run; `tools-demo` still works |
| `DAPR_*` (four values) | durable runs on Diagrid | `ask` and `serve` explain what is missing |
| `RENTCAST_API_KEY` | real property and rent data | canned data, marked `simulated` |
| `EXA_API_KEY` | real web search | canned data, marked `simulated` |

Every real check uses two RentCast requests and one Exa search.

## Deploying

There are three pieces. Only the page deploys automatically.

| Piece | Runs on | How to deploy |
| --- | --- | --- |
| The agent (`bedbuggin/`, `Dockerfile`) | Nasiko | by hand, below |
| The backend (`bedbuggin/web.py`, `Dockerfile.web`, `fly.toml`) | Fly.io app `bedbuggin-api`, at `api.bedbuggin.com` | `fly deploy --app bedbuggin-api --remote-only` |
| The page (`web/`) | GitHub Pages, at `bedbuggin.com` | automatic: `.github/workflows/pages.yml` publishes `web/` on every push to `main` that touches it |

### The agent, on Nasiko

```bash
# bump "version" in AgentCard.json first
git archive --format=zip -o bedbuggin.zip HEAD      # committed files only, so .env is never included
nasiko upload -n bedbuggin bedbuggin.zip
uv run nasiko-secrets bedbuggin bedbuggin --crash-demo   # DAPR_* values, data keys and CRASH_DEMO, never printed
nasiko llm-config attach bedbuggin <your-llm-config>     # once
nasiko ps                                           # the agent's id
nasiko stop <agent-id> && nasiko start <agent-id>   # so it picks up the new version and secrets
```

Things that cost us time:

- **The old container keeps answering for a few minutes after a restart.** A question sent straight
  after `stop`/`start` can land on the previous version. Wait, or check the process id on the receipt.
- **Each crash makes Nasiko wait longer before restarting** (25 seconds, then 90, then minutes). The
  wait resets after about ten minutes without a crash.
- **Nasiko labels a recovered session "failed".** After the restart, the resumed run's first model
  calls carry the ended chat turn's ID and are refused; they succeed once `continue` opens a new turn.
  The run completes, but the session view keeps the refused attempts as errors.
- **In a chat, `#crash` only fires in a new conversation.** In an old one the agents see the earlier
  answer and skip the lookups, so the kill point is never reached.

`STARTER_README.md` and `BUILD_NOTES.md` are the starter's own documents, with the long version of the
Nasiko and Diagrid setup and every problem its authors hit.

### The backend, on Fly.io

`bedbuggin/web.py` gives the page a JSON API. It asks the deployed agent through the `nasiko` CLI and
reads workflow history through the `diagrid` CLI, so no key reaches the browser. It is protected by
one shared passphrase: no users, no database.

Its secrets (set with `fly secrets`): `WEB_PASSPHRASE`, `WEB_SECRET` (signs tokens), `DIAGRID_API_KEY`
(read-only, project-scoped), `NASIKO_CONFIG_B64` (the `nasiko` CLI's login), and the deployed agent's
four `DAPR_*` values for reading the ledger. The Diagrid key and the Nasiko login expire on
**2026-12-18**; the public backend stops working then unless they are renewed.

Settings: `WEB_MAX_PAID_RUNS` (default 15, counted since the server started), `WEB_TOKEN_HOURS`
(default 12), `WEB_ALLOWED_ORIGINS`. It runs one check at a time; `fly machine restart` clears a stuck one.

The same server runs on a laptop with `uv run web` (http://localhost:8787, no passphrase), using the
`nasiko` and `diagrid` logins on that machine.

### The page

The page's source is the React app in `frontend/` (Vite). `web/index.html` and `web/assets/` are its
build output, committed so that publishing needs no build step:

```bash
npm --prefix frontend install        # once
npm --prefix frontend run build      # writes web/
npm --prefix frontend run dev        # hot reload on :5173, proxying /api to the server on :8787
```

With no server answering, or with `?mock` in the URL, the page replays the responses saved in
`web/samples/`. Those were recorded before the per-run receipt existed, so in sample mode the receipt
and savings panels stay empty.

DNS for `bedbuggin.com` is at Hover: four `A` records and a `www` `CNAME` to GitHub Pages, and `A` and
`AAAA` records for `api` to Fly.io.

## API

On `localhost` the page and the API share an origin. Anywhere else the API is
`https://api.bedbuggin.com`, where every call except `/api/health` and `/api/login` needs
`Authorization: Bearer <token>` and answers `401` with `"login_required": true` without one.

**`GET /api/health`** returns `{ "ok": true, "login_required": true, … }`.

**`POST /api/login`** with `{ "passphrase": "…" }` returns `{ "token": "…", "expires": "…" }`, or `401`.
The token lasts 12 hours. No cookies are used. Ten wrong tries a minute are allowed.

**`POST /api/check`** starts one check on the deployed agent and returns `202` with the job.

```json
{ "address": "111 Jones St, San Francisco, CA 94102", "asking_rent": 2600,
  "bedrooms": 0, "bathrooms": 1, "crash": false, "fresh": true }
```

- `bedrooms: 0` means a studio; `bedrooms` and `bathrooms` are optional.
- `crash: true` puts `#crash` in the question, so the agent kills its process as Street's first step starts.
- `fresh: true` forgets what is on file for the address first, so the run buys every lookup itself.
  The page always sends it.
- `409` if a check is already running. `429` if the server has used its allowance of paid runs.

**`GET /api/job/{id}`** — poll every 2 seconds.

```json
{ "id": "01882b7491",
  "status": "running | crashed | restarting | done | failed",
  "address": "…", "asking_rent": 2600, "crash": true, "fresh": true,
  "question": "#crash Is 111 Jones St… a rip-off at $2,600 a month? It is a studio with 1 bath.",
  "started": "…", "crashed_at": "…", "finished": "…",
  "answer": "↻ Recovered after a restart… **RIP-OFF** — …markdown from the Judge…",
  "recovered": true,
  "workflow_id": "bb-ses_…00", "session": "ses_…",
  "run": { "workflow_id": "bb-ses_…00", "status": "running | completed | failed",
           "agents": [ { "key": "records", "name": "Records", "workflow_id": "bb-…01", "status": "completed", "steps": 5 },
                       { "key": "street", "name": "Street", "workflow_id": "bb-…02", "status": "running", "steps": 2 },
                       { "key": "judge", "name": "Judge", "workflow_id": "bb-…03", "status": "waiting", "steps": 0 } ],
           "steps": [ { "n": 1, "agent": "Records", "kind": "model", "tool": null, "started": "…", "finished": "…", "seconds": 1.8, "state": "done" },
                      { "n": 2, "agent": "Records", "kind": "tool", "tool": "property_record", "seconds": 1.3, "state": "done" },
                      { "n": 7, "agent": "Street", "kind": "tool", "tool": "bedbug_reports", "seconds": null, "state": "running" } ] } }
```

- `status`: `running` → `done` for a normal check. With `crash: true`: `running` → `crashed` (the
  agent died) → sometimes `restarting` → `done` with `recovered: true`. The server sends `continue`
  itself. The status can stay `crashed` while the new process is already working; `run.steps` is the
  live picture.
- `run` is Diagrid's own history: `run.agents` is the team in order, and `run.steps` is every model
  call and tool call across the three agents, about 13 for a full check. The step that spans the
  crash stays `running` while the agent is down, then finishes with a large `seconds`.
- `answer` is the Judge's prose. For numbers, use `/api/case`.

**`GET /api/case?address=…&asking_rent=…&workflow=…`** — the structured result, read from the
deployed agent's ledger and built into a Relate graph by the server. `{"found": false}` until the
first lookup is bought. Pass the job's `workflow_id` as `workflow` to get the two per-run fields.

```json
{ "found": true,
  "listing": { "address": "…", "asking_rent": 2600, "bedrooms": 0, "estimate": 2170, "estimate_low": 1820, "estimate_high": 2520 },
  "verdict": { "call": "RIP-OFF | FAIR | GOOD DEAL | CAN'T SAY", "why": "asking is 19.8% above the estimate; …",
               "percent_vs_estimate": 19.8, "dollars_vs_estimate": 430, "comparable_median": 1695,
               "comparables_cheaper_than_asking": 3, "comparables_total": 5 },
  "comparables": [ { "address": "…", "rent": 1695, "bedrooms": 0, "sqft": 300, "miles": 0.1, "similarity": 0.98 } ],
  "bed_bug_complaints": { "same_building": 0, "nearby_total": 22, "within_metres": 150, "most_recent": "2026-12-01",
                          "reports_shown": [ { "id": "…", "date": "…", "status": "Closed", "address": "…", "meters_away": 121, "same_building": false } ] },
  "owners": [ { "name": "…", "type": "Organization", "other_listings_checked": [] } ],
  "web": [ { "title": "…", "url": "…", "published": "…", "excerpt": "…" } ],
  "graph": { "nodes": [ { "id": "…", "type": "Listing | Owner | RentEstimate | Comparable | Complaint | WebPage | Purchase", "label": "…", "props": {} } ],
             "edges": [ { "from": "…", "to": "…", "type": "OWNED_BY | HAS_ESTIMATE | COMPARABLE_TO | NEAR | MENTIONED_IN | PAID_FOR | BOUGHT_IN" } ] },

  "run_receipt": { "run": "bb-ses_…00", "total_paid": 0.407, "bought": 4, "bought_more_than_once": [],
                   "lookups": [ { "source": "rent_estimate", "what": "RentCast rent estimate + comparables", "this_run": "bought",
                                  "times_bought": 1, "paid": 0.2, "bought_by_process": "68759b33", "bought_at": "…", "simulated": false } ],
                   "crashes_survived": [ { "process_that_died": "68759b33", "died_at_step": "bedbug_reports", "at": "…", "cause": "CRASH_DEMO: …" } ],
                   "processes_involved": [ "1491fb24", "68759b33" ] },
  "savings": { "crashed": true, "died_at_step": "bedbug_reports", "process_that_died": "68759b33",
               "kept_by_diagrid": { "steps_not_rerun": 6, "model_calls_not_repeated": 4, "dollars": 0.4,
                                    "paid_lookups_not_rebought": [ { "source": "property_record", "what": "…", "paid": 0.2 },
                                                                   { "source": "rent_estimate", "what": "…", "paid": 0.2 } ] },
               "rerun_step": { "source": "bedbug_reports", "what": "SF 311 bed bug complaints", "times_bought": 1, "paid": 0.0 },
               "restart_from_scratch_would_have_repeated": { "model_calls": 4, "dollars_of_lookups": 0.4 } } }
```

- `run_receipt` covers that run alone. `times_bought` above 1 means a step was re-run after it had
  already paid.
- `savings` is `{ "crashed": false }` for a run with no crash.
- The response also has `receipt`, the same record for the address across all runs.

**`GET /api/trace?session=…`** — Nasiko's numbers for the job's `session`.

```json
{ "session": "ses_…", "traces": 2, "tokens": 13348, "prompt_tokens": 12593, "completion_tokens": 755,
  "model_cost_usd": 0.0164, "view_url": "https://app.nasiko.com/sessions/ses_…" }
```

### Which panel shows which sponsor

| Panel on the page | Data | Sponsor it shows |
| --- | --- | --- |
| Verdict and the Judge's write-up | `case.verdict`, `job.answer` | CrewAI |
| The team and its handoffs | `job.run.agents` | CrewAI and Diagrid |
| Saved steps | `job.run.steps`, `job.workflow_id` | Diagrid |
| What the crash did not cost | `case.savings` | Diagrid |
| This run's receipt | `case.run_receipt` | Diagrid state store |
| Tokens and cost | `/api/trace` | Nasiko |
| Case-file graph | `case.graph` | Relate by Neo4j |

## Where things live

| File | What it is |
| --- | --- |
| `bedbuggin/agent.py` | The three agents: role, goal, instructions, tools |
| `bedbuggin/tools.py` | The six tools. Start here to add a source |
| `bedbuggin/sources.py` | One function per outside API, plus the canned data |
| `bedbuggin/ledger.py` | The purchase record, the receipts, the crash record |
| `bedbuggin/graph.py` | Ledger → graph, the case file, and the verdict arithmetic |
| `bedbuggin/db.py` | The only code that touches Relate |
| `bedbuggin/durable.py` | The parent workflow that chains the agents; each agent as a Diagrid workflow; the kill |
| `bedbuggin/server.py` | The A2A server Nasiko talks to |
| `bedbuggin/web.py` | The page's backend: `/api/*`, passphrase login, and the files in `web/` |
| `frontend/` | The page's source (React, Vite) |
| `web/` | The built page, published to bedbuggin.com |
| `Dockerfile`, `AgentCard.json` | The agent's image and its card (name, skills, version) for Nasiko |
| `Dockerfile.web`, `fly.toml` | The backend's image and Fly.io config |
| `.github/workflows/pages.yml` | Publishes `web/` to GitHub Pages |

To add a data source: write the fetch function in `sources.py`, a `@tool` in `tools.py` that calls it
through `_lookup(...)`, an `ingest` branch in `graph.py`, and add the tool to one agent in `agent.py`.

## Known limits

- **One check at a time** on the backend, and jobs live in its memory: a backend restart forgets them.
- **The graph is rebuilt, not kept.** On Nasiko's free plan the container has no persistent disk, so
  the graph is held in memory and rebuilt from the ledger after a restart.
- **Apartments rarely link up.** Listings share graph nodes when they have an owner, comparable or
  complaint in common; none of the addresses we checked did.
- **Conversation history is in the agent's memory**, so a restart forgets earlier turns of a chat.
- **Bed bug matching is by street number and name**, and nearby means within 150 metres.

## Credits

Started from [jpadams/durable-agents-starter-repo](https://github.com/jpadams/durable-agents-starter-repo),
the event's starter: a single CrewAI agent answering questions from a read-only Relate graph, durable
on Diagrid, deployed on Nasiko. From it we kept the Nasiko A2A server, the Diagrid runner wiring, trace
propagation, the reply hand-back after a restart, and the container setup.

Built at the hack day: the apartment domain; the six tools and three data sources; the three-agent
team chained by a durable parent workflow; the purchase record and crash record; the writable
case-file graph and its rebuild; the verdict; the kill point after the paid lookups; the per-run
receipt and savings breakdown; the backend on Fly.io; and the page. The receipt idea follows
[nasiko-ankit/brief-graph-diagrid](https://github.com/nasiko-ankit/brief-graph-diagrid).

Diagrid's `diagrid` package is BUSL-1.1; the other pieces are open source.
