"""Durable execution: the CrewAI agent as a Dapr workflow on Diagrid.

Diagrid's `DaprWorkflowAgentRunner` turns the agent loop into a workflow: every
LLM call and every tool call is a workflow activity whose result is
checkpointed, so a turn survives a crash and resumes where it stopped. Each
turn shows up in the Diagrid Console under Monitor -> Workflows.

Connection: set the 4 values from the Diagrid Console (Agents -> your agent ->
Authentication details): DAPR_APP_ID, DAPR_GRPC_ENDPOINT, DAPR_HTTP_ENDPOINT,
DAPR_API_TOKEN. No local sidecar or `diagrid dev run` needed.

What we add on top of Diagrid's runner:
  - conversation history per A2A contextId (in memory; persisting it is a riff)
  - the inbound `traceparent` carried into the LLM activity (see trace.py)
  - `collect()`: a turn's outcome looked up by workflow instance id, for the
    A2A GetTask that finishes a task after a restart (see get_task.py)
"""

import asyncio
import logging
import os
import time
from dataclasses import dataclass
from typing import Any

from diagrid.agent.crewai import (
    AgentWorkflowInput,
    AgentWorkflowOutput,
    DaprWorkflowAgentRunner,
    Message,
    MessageRole,
    TaskConfig,
)
from diagrid.agent.crewai import workflow as crewai_workflow

from . import llm, recovery, telemetry, trace
from .agent import AGENT_NAME, ORDER, TEAM, create_agent, create_team

log = logging.getLogger("bedbuggin.durable")

REQUIRED_ENV = ("DAPR_APP_ID", "DAPR_GRPC_ENDPOINT", "DAPR_HTTP_ENDPOINT", "DAPR_API_TOKEN")
TURN_TIMEOUT_SECONDS = int(os.environ.get("INVOKE_TIMEOUT_SECONDS", "300"))
HISTORY_TURNS = 6


def missing_env() -> list[str]:
    return [k for k in REQUIRED_ENV if not os.environ.get(k)]


SETUP_HINT = (
    "Durable mode needs your Diagrid connection. In the Diagrid Console open "
    "Agents -> {agent} -> Authentication details and copy the values into these environment "
    "variables (on Nasiko: the agent's Settings -> Secrets, then restart): {missing}."
)


# ---------------------------------------------------------------- recovery log
# Every turn this process starts is recorded. When an activity runs for a turn
# that began elsewhere (a process that crashed or was replaced), the workflow
# was resumed from its last checkpoint: say so once per turn, at WARNING with a
# "RECOVERY:" prefix, so it's easy to find (`nasiko logs <agent-id> -n 1000 | grep RECOVERY`).
# Logs only: the answer the user sees is unchanged.
_begun_here: set[str] = set()  # workflow ids whose turn began in this process
_resumed: set[str] = set()  # workflow ids this process resumed (logged once)


def _note_resumed(instance_id: str, step: str) -> None:
    if instance_id in _begun_here or instance_id in _resumed:
        return
    _resumed.add(instance_id)
    log.warning(
        "RECOVERY: resuming workflow=%s at %s; its turn started in a process that is gone "
        "(crash or restart). Steps that finished before are not redone.",
        instance_id, step,
    )


def call_llm_with_trace(ctx: Any, input_data: dict[str, Any]) -> dict[str, Any]:
    """Diagrid's LLM activity, run with the turn's traceparent in scope.

    If Nasiko's router refuses the call because the turn's flow has ended (the
    process crashed and the original request is gone), wait for a new request
    in the same conversation and retry under its live flow (see recovery.py).
    """
    _note_resumed(ctx.workflow_id, "call_llm_activity")
    tp = trace.traceparent_from_workflow_id(ctx.workflow_id)
    session = trace.session_from_workflow_id(ctx.workflow_id)
    for _ in range(3):
        try:
            with trace.activity_scope(tp), telemetry.llm_span(tp, llm.model_name(), **{"workflow.id": ctx.workflow_id}):
                return crewai_workflow.call_llm_activity(ctx, input_data)
        except Exception as e:
            if recovery.DEAD_FLOW not in str(e) or not session:
                raise
            log.warning(
                "RECOVERY: flow for workflow=%s has ended; waiting up to %ss for a new message in this conversation",
                ctx.workflow_id, int(recovery.RECOVERY_WAIT_SECONDS),
            )
            new = recovery.wait_for_live_traceparent(session, ctx.workflow_id, tp)
            if not new:
                raise
            log.warning("RECOVERY: resuming workflow=%s under a new live flow", ctx.workflow_id)
            tp = new
    raise RuntimeError(f"workflow {ctx.workflow_id}: no live flow after 3 attempts")


# ---------------------------------------------------------------- crash demo
# CRASH_DEMO=1 plus "#crash" in a question kills this process (os._exit, like an
# OOM kill or a lost node) as the tool named by CRASH_AT_TOOL starts. The default
# is bedbug_reports, the Street agent's first tool: by then the Records agent has
# finished, so BOTH paid lookups (property record, rent estimate) are done and
# the handoff to Street has happened.
#
# Nothing in the app protects that progress: the ledger only records purchases.
# Diagrid does. Those steps are in the workflow history, so on the restarted
# process they are replayed, not run again, and nothing is paid for twice. The
# interrupted step has no result in the history, so Diagrid runs it on the new
# process. (What durable execution cannot cover is a kill INSIDE a paying step,
# after the payment and before the step reports back: that step is re-run and
# pays again. LEDGER_DEDUP=1 exists for that case; it is off.)
# Only the process that STARTED the question crashes.
CRASH_DEMO = os.environ.get("CRASH_DEMO", "").lower() in ("1", "true", "yes")
CRASH_AT_TOOL = os.environ.get("CRASH_AT_TOOL") or "bedbug_reports"
_started_here: set[str] = set()  # workflow ids whose turn began in this process


def execute_tool_maybe_crash(ctx: Any, input_data: dict[str, Any]) -> dict[str, Any]:
    _note_resumed(ctx.workflow_id, "execute_tool_activity")
    tp = trace.traceparent_from_workflow_id(ctx.workflow_id)
    tool = input_data.get("tool_call", {}).get("name") if isinstance(input_data, dict) else None
    from . import ledger as _ledger

    if CRASH_DEMO and ctx.workflow_id in _started_here and tool == CRASH_AT_TOOL:
        log.warning("CRASH_DEMO: killing the process as %s starts, after the paid lookups finished (workflow=%s)",
                    tool, ctx.workflow_id)
        try:  # put the crash on the durable record: a dying container's last log lines can be lost
            address = (input_data.get("tool_call", {}).get("args") or {}).get("address")
            if address:
                _ledger.note_crash(address, tool, ctx.workflow_id,
                                   cause="CRASH_DEMO: the agent killed its own process (os._exit) as this step "
                                         "started, to simulate an out-of-memory kill")
        except Exception as e:  # never let the bookkeeping stop the crash
            log.warning("CRASH_DEMO: could not record the crash (%s)", e)
        logging.shutdown()
        time.sleep(0.5)  # give the log shipper a moment to read the lines above
        os._exit(1)
    _ledger.set_run(trace.parent_id(ctx.workflow_id))  # purchases are tagged with their run
    try:
        with telemetry.tool_span(tp, tool, **{"workflow.id": ctx.workflow_id}):
            return crewai_workflow.execute_tool_activity(ctx, input_data)
    finally:
        _ledger.set_run(None)


# ---------------------------------------------------------------- the team
# One question = one parent workflow that runs the three agents in order. Each
# agent is Diagrid's own durable agent workflow (every model call and tool call
# a saved step), started as a CHILD workflow, so the handoff between agents is
# itself a saved step. After a crash, finished agents are replayed from history
# and the one that was working resumes at its interrupted step.
CASE_WORKFLOW = "bedbuggin.case.workflow"
_agent_workflow_name = ""  # Diagrid's name for the agent workflow; set by Runner


def case_workflow(ctx: Any, input_data: dict[str, Any]) -> Any:
    """Records -> Street -> Judge. Deterministic: it only calls child workflows."""
    import copy

    notes: list[str] = []
    iterations = 0
    out: dict[str, Any] = {}
    for n, key in enumerate(input_data["order"], start=1):
        child = copy.deepcopy(input_data["agents"][key])
        if notes:
            task = child["task_config"]
            task["context"] = "\n\n".join(
                x for x in (task.get("context"), "Handoff notes from the agents who worked before you:\n" + "\n\n".join(notes)) if x
            )
        out = yield ctx.call_child_workflow(
            input_data["agent_workflow"], input=child, instance_id=trace.child_id(ctx.instance_id, n)
        )
        if isinstance(out, str):
            out = _json_loads(out)
        iterations += int(out.get("iterations") or 0)
        if out.get("status") != "completed" or not out.get("final_response"):
            return {**out, "messages": [], "iterations": iterations}  # an agent failed: report it
        notes.append(f"[{TEAM[key]['name']}] {out['final_response']}")
    return {**out, "messages": [], "iterations": iterations}  # the Judge's answer


class Runner(DaprWorkflowAgentRunner):
    def _register_workflow_components(self) -> None:
        # Diagrid's registration, with our wrapper in place of its LLM activity
        # under the same name, so the workflow's call_activity() lands here.
        global _agent_workflow_name
        _agent_workflow_name = self.workflow_name
        rt = self._workflow_runtime
        rt.register_workflow(case_workflow, name=CASE_WORKFLOW)
        rt.register_workflow(crewai_workflow.agent_workflow, name=self.workflow_name)
        rt.register_activity(call_llm_with_trace, name="call_llm_activity")
        rt.register_activity(execute_tool_maybe_crash, name="execute_tool_activity")


# Workflow states that end a turn; any other state means it is still going.
FINISHED, LOST = "COMPLETED", ("FAILED", "TERMINATED")


@dataclass(frozen=True)
class Collected:
    """A finished turn's outcome: the answer, or (ok=False) why there is none."""

    text: str
    ok: bool = True


def current_message(prompt: str) -> str:
    """The renter's newest message. Nasiko sends follow-ups as the conversation
    so far plus "Current message: ...", so the history must not be mistaken for
    what was just asked (an old "#crash" would crash the run again)."""
    marker = "Current message:"
    return prompt.rsplit(marker, 1)[1].strip() if marker in prompt else prompt.strip()


def _turn_key(skey: str) -> str:
    return f"turn-{skey}"


def remember_turn(skey: str, instance_id: str) -> None:
    """Note this conversation's newest turn in the Diagrid state store, so a
    "continue" after a crash finds it even when it arrives before the resumed
    run asks for help (and even though this process has just restarted)."""
    try:
        from . import ledger

        st = ledger.store()
        _, etag = st.get(_turn_key(skey))
        st.put(_turn_key(skey), {"workflow": instance_id}, etag)
    except Exception as e:  # bookkeeping only
        log.warning("could not note the turn for %s (%s)", skey, e)


def last_turn(skey: str) -> str | None:
    try:
        from . import ledger

        doc, _ = ledger.store().get(_turn_key(skey))
        return (doc or {}).get("workflow")
    except Exception:
        return None


class DurableAgent:
    def __init__(self) -> None:
        self._runner: Runner | None = None
        self._histories: dict[str, list[Message]] = {}
        self._live: set[str] = set()  # instance ids a request in this process is waiting on
        self._answered: set[str] = set()  # turns whose answer this process already returned

    def start(self) -> None:
        missing = missing_env()
        if missing:
            raise RuntimeError(SETUP_HINT.format(agent=AGENT_NAME, missing=", ".join(missing)))
        llm.install()
        self._runner = Runner(agent=create_agent(), name=AGENT_NAME)
        # Each team member's serializable definition (role, goal, instructions, tools).
        self._configs = {}
        for key, member in create_team().items():
            self._runner._agent = member
            self._configs[key] = self._runner._get_agent_config()
        self._runner._agent = create_agent()
        self._runner.start()
        log.info("durable runtime started: workflow=%s model=%s", self._runner.workflow_name, llm.describe())

    def shutdown(self) -> None:
        if self._runner:
            self._runner.shutdown()

    @staticmethod
    def new_instance_id(session_id: str, traceparent: str | None) -> str:
        """The workflow instance id for a new turn (carries the traceparent, see trace.py)."""
        return trace.workflow_id(session_id, trace.valid(traceparent))

    async def ask(
        self,
        prompt: str,
        session_id: str,
        traceparent: str | None = None,
        instance_id: str | None = None,
        context: str | None = None,
    ) -> str:
        """Run one turn as a workflow and return the answer text.

        `instance_id` comes from new_instance_id() when the caller records it
        first (server.py stores it on the A2A task); `context` is extra text for
        the model that isn't part of the question (e.g. the current date)."""
        if self._runner is None:
            raise RuntimeError("Runner not started")
        r = self._runner
        client = r._workflow_client
        assert client is not None
        skey = trace.session_key(session_id)
        traceparent = trace.valid(traceparent)
        recovery.note_request(skey, traceparent)

        # A question from this conversation was interrupted by a crash and is
        # waiting for a live flow: this request provides it. Return that answer.
        orphan = recovery.waiting_workflow(skey)
        said = current_message(prompt)
        if not orphan and said.lower().rstrip(".!") == "continue":
            # "continue" can arrive before the resumed run is waiting for it. Find
            # the conversation's newest turn: if it hasn't been answered here, this
            # request finishes it instead of starting a new question.
            last = last_turn(skey)
            if last and last not in self._answered:
                state = await asyncio.to_thread(client.get_workflow_state, last, fetch_payloads=False)
                if state is not None and state.runtime_status.name not in LOST:
                    orphan = last
        if orphan:
            orphan = trace.parent_id(orphan)  # an agent is waiting; the answer comes from its turn
            self._answered.add(orphan)
            log.warning("RECOVERY: turn attach workflow=%s (\"continue\" picked up an interrupted question)", orphan)
            question, answer = await self._result(orphan, with_question=True)
            self._remember(session_id, question or prompt, answer)
            return (
                "↻ Recovered after a restart. Your earlier question"
                + (f" (“{question}”)" if question else "")
                + " was finished from its last checkpoint:\n\n"
                + answer
            )

        history = self._histories.get(session_id, [])
        messages = [*history, Message(role=MessageRole.USER, content=prompt)]
        agents = {
            key: AgentWorkflowInput(
                agent_config=self._configs[key],
                task_config=TaskConfig(description=prompt, expected_output=TEAM[key]["expected_output"], context=context or None),
                messages=messages,
                session_id=session_id,
                iteration=0,
                max_iterations=r._max_iterations,
            ).to_dict()
            for key in ORDER
        }
        # task_config at the top level is what collect() reads the question from.
        wf_input = {"task_config": {"description": prompt}, "order": list(ORDER), "agents": agents,
                    "agent_workflow": r.workflow_name}
        instance_id = instance_id or trace.workflow_id(session_id, traceparent)
        ids = [instance_id, *(trace.child_id(instance_id, n) for n in range(1, len(ORDER) + 1))]
        if CRASH_DEMO and "#crash" in said:
            _started_here.update(ids)
        _begun_here.update(ids)
        await asyncio.to_thread(remember_turn, skey, instance_id)
        log.info("turn start workflow=%s traceparent=%s", instance_id, "yes" if traceparent else "MISSING")
        self._live.add(instance_id)
        try:
            await asyncio.to_thread(
                client.schedule_new_workflow,
                workflow=case_workflow,
                input=wf_input,
                instance_id=instance_id,
            )
            _, answer = await self._result(instance_id)
            self._answered.add(instance_id)
        finally:
            self._live.discard(instance_id)
        self._remember(session_id, prompt, answer)
        return answer

    async def collect(self, instance_id: str, session_id: str) -> Collected | None:
        """The outcome of a turn whose request is gone (the process that took it
        died), or None while it is still running or a request here waits on it.

        Diagrid resumes the workflow on the restarted process; this only reads
        its state, so the platform's GetTask can be answered as often as it asks."""
        if self._runner is None:
            raise RuntimeError("Runner not started")
        if instance_id in self._live:
            return None
        client = self._runner._workflow_client
        assert client is not None
        state = await asyncio.to_thread(client.get_workflow_state, instance_id, fetch_payloads=True)
        if state is None:
            return Collected(f"Agent error: workflow {instance_id} not found (it never started)", ok=False)
        status = state.runtime_status.name
        if status != FINISHED and status not in LOST:
            return None
        try:
            question, answer = _outcome(instance_id, state, with_question=True)
        except RuntimeError as e:
            return Collected(f"Agent error: {e}", ok=False)
        log.warning("RECOVERY: turn collected workflow=%s (finished after a restart; answer handed back via GetTask)", instance_id)
        self._remember(session_id, question or "", answer)
        return Collected(answer)

    async def _result(self, instance_id: str, with_question: bool = False) -> tuple[str | None, str]:
        """Wait for a workflow to finish; return (its question, its answer)."""
        client = self._runner._workflow_client  # type: ignore[union-attr]
        state = await asyncio.to_thread(
            client.wait_for_workflow_completion, instance_id, timeout_in_seconds=TURN_TIMEOUT_SECONDS
        )
        if state is None:
            raise TimeoutError(f"workflow {instance_id} did not finish in {TURN_TIMEOUT_SECONDS}s")
        return _outcome(instance_id, state, with_question)

    def _remember(self, session_id: str, prompt: str, answer: str) -> None:
        self._histories[session_id] = [
            *self._histories.get(session_id, []),
            Message(role=MessageRole.USER, content=prompt),
            Message(role=MessageRole.ASSISTANT, content=answer),
        ][-HISTORY_TURNS * 2 :]


def _outcome(instance_id: str, state: Any, with_question: bool = False) -> tuple[str | None, str]:
    """(question, answer) of a finished workflow; RuntimeError if it has no answer."""
    status = state.runtime_status.name
    if status != FINISHED:
        detail = state.failure_details.message if state.failure_details else status
        raise RuntimeError(f"workflow {instance_id} {status}: {detail}")
    out = AgentWorkflowOutput.from_dict(_json_loads(state.serialized_output))
    if out.status != "completed" or not out.final_response:
        raise RuntimeError(out.error or f"agent finished with status {out.status}")
    log.info("turn done workflow=%s iterations=%s", instance_id, out.iterations)
    question = None
    if with_question:
        try:
            question = _json_loads(state.serialized_input)["task_config"]["description"]
        except (KeyError, TypeError, ValueError):
            pass
    return question, out.final_response


def _json_loads(s: str | None) -> dict[str, Any]:
    import json

    v = json.loads(s or "{}")
    return json.loads(v) if isinstance(v, str) else v
