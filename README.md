# bedbuggin

**Is this apartment a rip-off?** Give it an address and the asking rent. An agent buys the property
record and a rent estimate, checks San Francisco bed bug complaints and the web, and answers with a
verdict and a receipt.

Kill it halfway through and it finishes the same run, **without paying for any lookup twice**.

Built at Durable Agents Hack Day (2026-12-11) with CrewAI, Diagrid Catalyst, Relate by Neo4j and Nasiko.

> Example: *"Is 1450 Franklin St, San Francisco, CA 94109 a rip-off at $3,400 a month? 1 bed, 1 bath."*

## How it works

```mermaid
flowchart LR
    you([You, in Nasiko chat]) --> nasiko[Nasiko<br/>hosts the agent · traces · tokens]
    nasiko --> agent[CrewAI agent<br/>bedbuggin/agent.py]
    agent <-- every step checkpointed --> diagrid[Diagrid Catalyst<br/>durable workflow]
    agent --> tools[tools.py]
    tools --> ledger[(Purchase ledger<br/>Diagrid state store)]
    tools --> graph[(Case-file graph<br/>Relate)]
    tools --> rentcast[RentCast<br/>paid]
    tools --> exa[Exa<br/>paid]
    tools --> sf311[SF 311<br/>free]
```

One question is one Diagrid workflow. The agent calls these tools in order:

| Step | Tool | Source | Cost |
| --- | --- | --- | --- |
| 1 | `property_record` | RentCast | paid ($0.20 list price) |
| 2 | `rent_estimate` | RentCast | paid ($0.20 list price) |
| 3 | `bedbug_reports` | SF 311 open data | free |
| 4 | `web_search` | Exa | paid (about $0.007) |
| 5 | `case_file` | the graph | free: verdict + receipt |

### What each sponsor's product does here

- **Diagrid Catalyst** runs the agent loop as a durable workflow. Every model call and tool call is a
  saved step. After a crash, finished steps are replayed from history, not re-run
  (`bedbuggin/durable.py`). Its state store also holds the purchase ledger.
- **Relate by Neo4j** holds the case file as a graph: listing, owner, rent estimate, comparable units,
  bed bug complaints, web pages, and the purchase that paid for each fact (`bedbuggin/graph.py`).
  Check two apartments and they link up wherever they share an owner, a comparable or a complaint.
- **Nasiko** hosts the container, restarts it when it dies, and traces every model and tool call with
  token counts.
- **CrewAI** defines the agent and its tools (`bedbuggin/agent.py`, `bedbuggin/tools.py`).

### Why there is a ledger as well as Diagrid

Diagrid guarantees a step runs *at least once*. The step that was running when the process died runs
again. For a paid lookup that would mean paying twice. So every lookup goes through `ledger.buy()`
(`bedbuggin/ledger.py`), which checks the ledger first and reuses what was already bought.

The receipt in every answer shows which process bought each lookup and how many times a restart
reused one instead of buying it again. A crash in the instant between the provider answering and the
ledger write can't be detected; the ledger marks a lookup "in flight" first, so that case shows up on
the receipt as a *possible double charge* instead of being hidden.

The graph is rebuilt from the ledger whenever it is missing (`graph.sync()`), because a Nasiko
container on the free plan has no disk that survives a restart.

## The recovery demo

1. Set `CRASH_DEMO=1` on the agent (a Nasiko secret, or in `.env` locally) and restart it.
2. Ask a question containing `#crash`:
   *"#crash Is 1450 Franklin St, San Francisco, CA 94109 a rip-off at $3,400 a month? 1 bed, 1 bath."*
3. The agent buys the property record, then the rent estimate. Right after the rent estimate is paid
   for and written to the ledger, and **before Diagrid hears the step finished**, the process kills
   itself (`os._exit`, like an out-of-memory kill).
4. The chat shows *"The connection to the agent was lost before it finished replying."* Nasiko
   restarts the container (20 to 90 seconds). Diagrid hands the same workflow to the new process:
   - the first model call and `property_record` are **not** re-run (replayed from history);
   - `rent_estimate` **is** re-run (it never reported back), finds its purchase in the ledger, and
     pays nothing;
   - the next model call is refused by Nasiko's router, because the chat turn that started the run
     is over, so the workflow waits for a new message in the same conversation.
5. Type **continue** in the same chat (confirm *Send anyway*). The run finishes under the new turn
   and answers *"↻ Recovered after a restart…"* with the verdict. Its receipt says the rent estimate
   was reused after a restart and nothing was paid twice.

Verified on Nasiko's hosted free cluster on 2026-12-11 with real RentCast, Exa and SF 311 data. The
starter documents a same-turn recovery (no "continue" needed); on our deployment the web chat ended
the turn as failed, so the demo uses "continue".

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

`tools-demo` works with no keys at all. Run it twice: the second run reuses everything from the
ledger. The ledger is then a local file (`data/ledger.json`) and the graph is `data/bedbuggin-graph`;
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

## Where things live

| File | What it is |
| --- | --- |
| `bedbuggin/agent.py` | The agent: role, goal, instructions |
| `bedbuggin/tools.py` | The six tools. Start here to add a source |
| `bedbuggin/sources.py` | One function per outside API, plus the canned data |
| `bedbuggin/ledger.py` | The purchase ledger: pay once, reuse after a restart, the receipt |
| `bedbuggin/graph.py` | Ledger → graph, the case file, and the verdict arithmetic |
| `bedbuggin/db.py` | The only code that touches Relate |
| `bedbuggin/durable.py` | Runs each question as a Diagrid workflow; the crash demo |
| `bedbuggin/server.py` | The A2A server Nasiko talks to |
| `AgentCard.json` | Name, description, skills, version |

To add a data source: write the fetch function in `sources.py`, a `@tool` in `tools.py` that calls it
through `_lookup(...)`, an `ingest` branch in `graph.py`, and a line in the agent's instructions.

## What is real and what is simulated

- **Real:** SF 311 bed bug data (live city open data), Diagrid workflows, the ledger, the graph, the
  crash and recovery.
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
