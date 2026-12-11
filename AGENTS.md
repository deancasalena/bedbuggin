> **bedbuggin note.** This file came from the hackathon starter and still describes its setup flow, which is unchanged. For what this project does and how its code is laid out, read README.md first. Starter commands that no longer exist here: `uv run bench`, `uv run graph-build`.

# AGENTS.md: guide for coding agents

You're helping someone at the hackathon run, change or deploy this starter. Read this first;
`README.md` is the human walkthrough, `BUILD_NOTES.md` explains why the code looks the way it does.

**What it is:** a CrewAI agent (`bedbuggin/`) that answers on-call questions from a Neo4j Relate
graph (`data/orbital.rl`, opened read-only in process). Each question runs as a durable workflow on
**Diagrid** (say "Diagrid" / "Diagrid Console"), and the agent is deployed on **Nasiko**, which
serves it over A2A and routes its LLM calls.

## Rules

- **Never show or ask for secret values.** Don't ask the user to paste a token or API key into the
  chat, and don't `cat`, `echo` or print `.env`, `DAPR_API_TOKEN` or API keys. Use the helper
  commands below (they print names only), or let the user type the value into `.env` or a console.
- **Interactive sign-ins are the user's to run.** `nasiko auth login` and `diagrid login` open a
  browser. Ask the user to run them (in Claude Code: type `! nasiko auth login`). Wait for them to
  confirm.
- **Ask before anything that creates or changes cloud resources:** creating a Diagrid agent,
  uploading, starting/stopping, setting secrets, creating LLM configs.
- **Never `nasiko upload .` (a directory).** It zips everything, including `.env`. Upload a zip made
  with `git archive` (tracked files only), or have the user deploy their GitHub fork from the console.
- **Never pass `--writable`** on the free plan. Nasiko refuses it and the agent stays marked writable.
- **One Diagrid agent (app id) per running copy.** A local run and the deployed agent with the same
  `DAPR_APP_ID` steal each other's work. Use `bedbuggin` for Nasiko and
  `bedbuggin-dev` for local runs.
- **Nasiko CLI quirk: name vs id.** `nasiko secrets` only accepts the agent's **name**.
  `nasiko stop`/`start` can refuse the name with "you don't have permission", so give them the
  **id** (`nasiko ps` lists both). `logs` and `chat -a` take either.

## Install the CLIs (once)

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh                      # uv (Python 3.12 is pinned)
curl -fsSL https://registry.nasiko.com/r/nasiko/install | bash        # nasiko
curl -o- https://downloads.diagrid.io/cli/install.sh | bash           # diagrid
uv sync
```

Check with `uv --version`, `nasiko --version`, `diagrid version`. Only install what's missing,
and ask first.

## Path A: try it locally

1. No keys needed: `uv run tools-demo` (calls every graph tool) and
   `uv run graph-query "MATCH (s:Service) RETURN s.name LIMIT 5"`.
2. Ask the user to run `diagrid login`. Then, with their OK, create a **dev** Diagrid agent and write
   its values into `.env`:
   ```bash
   diagrid agent create bedbuggin-dev --project default --wait
   uv run diagrid-env bedbuggin-dev
   ```
3. The user adds an LLM key to `.env` themselves (`OPENAI_API_KEY=…`; see `.env.example` for
   others). Don't read it back. Check it exists without showing it:
   `grep -c '^OPENAI_API_KEY=.' .env`.
4. `uv run ask "Who is on call for the team that owns checkout-api?"`, or `uv run serve` (A2A on
   :8000) and `nasiko chat http://localhost:8000 "…"`.

## Path B: deploy to Nasiko (free plan)

Do these in order, and confirm each step with the user.

1. **Sign in.** Ask the user to run `nasiko auth login` and `diagrid login`. `nasiko clusters` should
   show `https://free.app.nasiko.com` as active. If it doesn't, have them run
   `nasiko connect https://free.app.nasiko.com` (it registers it and signs in).
2. **Diagrid agent.** With their OK: `diagrid agent create bedbuggin --project default --wait`
   (skip if `diagrid agent list --project default` already shows it).
3. **Package the code.** *Alternative without a zip:* if the user's code is pushed to their GitHub
   fork, they can deploy it themselves in the console (Deploy → From GitHub → Connect GitHub → pick
   the fork and branch, name it `bedbuggin`); then continue at step 5 with the id from
   `nasiko ps`. Otherwise, from here: commit the user's changes first (`git archive` only includes commits), and
   bump `"version"` in `AgentCard.json` for every deploy. Then:
   ```bash
   git archive --format=zip -o bedbuggin.zip HEAD
   ```
4. **Upload.** Always pass the name. Without `-n` the CLI names the agent after the zip file. The free
   plan allows 2 agents (HTTP 402 means one has to be removed first, so ask the user).
   ```bash
   nasiko upload -n bedbuggin bedbuggin.zip
   nasiko ps                 # the agent's ID and NAME (stop/start want the ID)
   ```
   The first build takes several minutes. It deploys the agent once the build succeeds.
5. **Secrets.** Copy the Diagrid values straight into the agent (names printed, values not). Add
   `--crash-demo` for the `#crash` demo:
   ```bash
   uv run nasiko-secrets bedbuggin bedbuggin   # Nasiko agent (name or id), then Diagrid agent
   ```
6. **LLM.** Deployed agents call models through Nasiko's router, using an LLM config attached to
   the agent. `nasiko llm-config list` shows the user's configs; a config marked `(default)` is used
   when none is attached. If they have none, the user provides the key. Have them run this
   themselves, or set `OPENAI_API_KEY` in their shell first; never put the key on the command line
   yourself:
   ```bash
   nasiko llm-config create --name my-openai --provider openai --model gpt-6.1-terra \
     --api-key-secret OPENAI_API_KEY --secret-value "$OPENAI_API_KEY"
   nasiko llm-config attach bedbuggin my-openai
   ```
   `gpt-5-mini` was shut down on 2026-12-11. If a config still says it:
   `nasiko llm-config update <config> --model gpt-6.1-terra`.
7. **Restart so the secrets apply,** then wait for startup:
   ```bash
   nasiko stop <AGENT_ID> && nasiko start <AGENT_ID>
   nasiko logs bedbuggin -n 200    # want: "durable runtime started" and "listening on"
   ```
   For a minute or two the agent may be *Pending*, and chats get `503 agent workload is not
   running`. Wait and retry.
8. **Test it.**
   `nasiko chat -a bedbuggin --new "If redis-sessions goes down, what breaks, and has that happened before?"`
   Then point the user to the web console: Fleet → Agents → bedbuggin → **Try it**, and the
   Diagrid Console (Monitor → Workflows) to watch the run.

**Redeploy after changes:** commit, bump the version, then steps 3, 4 and 7. Secrets and the LLM
config stay with the agent.

**Crash demo** (needs `--crash-demo` in step 5): ask a question containing `#crash` in Try it. The
process dies mid tool call, Nasiko restarts it, Diagrid resumes the workflow, and the answer arrives in
the same chat turn. Look for `RECOVERY:` lines in `nasiko logs bedbuggin -n 1000`.

## Changing the agent

- **Tools** are in `bedbuggin/tools.py`: a Cypher query in a CrewAI `@tool`. Give every optional
  argument a Python default and return a JSON string. Keep results small, and don't add
  `from __future__ import annotations` there.
- **Instructions** are in `bedbuggin/agent.py`. **Data** is in `data/seed` + `data/docs`; rebuild with
  `uv run graph-build`.
- **Check your work:** `uv run pytest -q` (no keys needed), then `uv run bench` (needs `.env`).
- Nasiko containers have a read-only filesystem: don't write to disk at runtime. The only writable
  place is `/dev/shm` (memory, gone on restart). See BUILD_NOTES item 8.

## When something breaks

See the troubleshooting table at the end of `README.md`. The usual suspects:
- the agent says *Durable mode needs your Diagrid connection*: secrets missing, or no restart since
  they were set;
- a question hangs: another process uses the same Diagrid app id;
- `you don't have permission` on stop/start: use the agent id; `not found` on secrets: use the name;
- *model … deprecated*: update the LLM config's model.
