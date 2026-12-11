import { useEffect, useState } from "react";
import Graph from "./Graph";
import { AGENTS, TOOLS, agentOf, cents, clock, isDown, safeUrl } from "./util";

// Everything here is for the hackathon judges, not for someone checking an apartment:
// how the run is made durable, what it cost, and where each sponsor's product sits.
const Card = ({ title, by, wide, children }) => (
  <section className={`h-card${wide ? " wide" : ""}`}>
    <h3>{title}<em>{by}</em></h3>
    {children}
  </section>
);
const Tile = ({ value, label, tone }) => <div className={`h-tile ${tone || ""}`}><b>{value}</b><span>{label}</span></div>;
const tail = id => (id && id.length > 18 ? "…" + id.slice(-14) : id || "—");

function Team({ job }) {
  const agents = job?.run?.agents?.length ? job.run.agents : AGENTS.map(name => ({ name, status: "waiting", steps: 0 }));
  const what = { Records: "property record, rent estimate", Street: "bed bug complaints, web search", Judge: "case file, verdict" };
  return (
    <div className="h-team">
      {agents.map((a, i) => (
        <div key={a.name} className={`h-agent is-${a.status}`}>
          <div className="h-agent-top"><b>{a.name}</b><span className="h-pill">{a.status}</span></div>
          <p>{what[a.name] || ""}</p>
          <code title={a.workflow_id}>{a.workflow_id ? `child workflow ${tail(a.workflow_id)}` : "child workflow: not started"}</code>
          <small>{a.steps || 0} step{a.steps === 1 ? "" : "s"} saved</small>
          {i < agents.length - 1 && <i className="h-arrow">→</i>}
        </div>
      ))}
    </div>
  );
}

function Steps({ job, crashN }) {
  const steps = job?.run?.steps || [];
  if (!steps.length) return <p className="h-empty">Run a check to watch each model call and tool call get saved as a step.</p>;
  const groups = [];
  for (const s of steps) {
    const who = agentOf(s) || "Agent";
    if (!groups.length || groups[groups.length - 1].who !== who) groups.push({ who, steps: [] });
    groups[groups.length - 1].steps.push(s);
  }
  return (
    <div className="h-steps">
      {groups.map(g => (
        <div className="h-row" key={g.who + g.steps[0].n}>
          <b>{g.who}</b>
          <div>
            {g.steps.map(s => {
              const isCrash = s.n === crashN;
              const cls = isCrash ? (s.state === "running" && isDown(job) ? "dead" : s.state === "done" ? "resumed" : "running") : s.state;
              const label = s.kind === "tool" ? TOOLS[s.tool]?.name || s.tool : "model";
              const time = s.seconds != null ? `${s.seconds}s` : cls === "dead" ? "died here" : "running";
              return (
                <span key={s.n} className={`h-step ${s.kind} ${cls}`} title={`Step ${s.n}`}>
                  <i>{s.n}</i>{label}<em>{isCrash && s.state === "done" ? `died, resumed · ${time}` : time}</em>
                </span>
              );
            })}
          </div>
        </div>
      ))}
    </div>
  );
}

// What this ONE run bought. Earlier checks of the same address don't count here.
function Ledger({ r }) {
  if (!r) return <p className="h-empty">The receipt appears when the run finishes.</p>;
  const twice = (r.bought_more_than_once || []).length;
  return (
    <>
      <div className="h-tiles">
        <Tile value={cents(r.total_paid ?? 0)} label="paid for lookups in this run" />
        <Tile value={r.bought ?? 0} label="purchases made" />
        <Tile value={twice} label="lookups bought twice" tone={twice ? "bad" : "ok"} />
        <Tile value={(r.crashes_survived || []).length} label="crashes in this run" tone={(r.crashes_survived || []).length ? "bad" : ""} />
      </div>
      <table className="h-table">
        <thead><tr><th>Lookup</th><th className="num">Times bought</th><th className="num">Paid in this run</th><th>Bought by process</th><th>At</th></tr></thead>
        <tbody>
          {(r.lookups || []).map((k, i) => (
            <tr key={i}>
              <td>{k.what || k.source}{k.simulated && <span className="h-pill">simulated</span>}{k.times_bought > 1 && <span className="h-pill bad">bought twice</span>}</td>
              <td className="num">{k.this_run === "on_file" ? "on file" : `${k.times_bought ?? 1}×`}</td>
              <td className="num">{cents(k.paid)}</td><td><code>{k.bought_by_process}</code></td><td>{clock(k.bought_at)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <p className="h-note" style={{ marginTop: 12, marginBottom: 0 }}>This is a record, not a safeguard: the app does not check it before buying. Each lookup was bought once because Diagrid did not run its step again.</p>
      {(r.crashes_survived || []).map((k, i) => (
        <p className="h-crashline" key={i}>Process <code>{k.process_that_died}</code> died as <b>{TOOLS[k.died_after_step]?.name.toLowerCase() || k.died_after_step}</b> started, at {clock(k.at)}. {k.cause}</p>
      ))}
    </>
  );
}

// What durable execution saved when the run crashed.
function Savings({ s }) {
  if (!s) return <p className="h-empty">Appears when the run finishes.</p>;
  if (!s.crashed) return <p className="h-empty">This run did not crash, so there was nothing to save. Use “Check and kill agent mid-run” to see it.</p>;
  const k = s.kept_by_diagrid || {}, r = s.rerun_step || {}, w = s.restart_from_scratch_would_have_repeated || {};
  const name = t => TOOLS[t]?.name.toLowerCase() || t;
  const kept = (k.paid_lookups_not_rebought || []).map(l => `${name(l.source)} (${cents(l.paid)})`).join(" and ");
  return (
    <>
      <div className="h-tiles">
        <Tile value={k.steps_not_rerun ?? 0} label="finished steps Diagrid did not run again" tone="ok" />
        <Tile value={k.model_calls_not_repeated ?? 0} label="model calls not repeated" tone="ok" />
        <Tile value={cents(k.dollars ?? 0)} label="of paid lookups not bought again" tone="ok" />
        <Tile value={`${r.times_bought ?? 0}×`} label={`${name(r.source)}: the one step that ran again`} />
      </div>
      <table className="h-table">
        <thead><tr><th>What happened</th><th>What Diagrid did</th><th className="num">Not repeated</th></tr></thead>
        <tbody>
          <tr>
            <td>{k.steps_not_rerun} steps had finished before the process died{kept ? `, including the paid ${kept}` : ""}.</td>
            <td>Replayed them from the workflow history. None ran again, so nothing was paid for twice.</td>
            <td className="num">{k.model_calls_not_repeated} model calls{k.dollars ? ` + ${cents(k.dollars)}` : ""}</td>
          </tr>
          <tr>
            <td>The {name(r.source)} step was starting when the process died, so it had no saved result.</td>
            <td>Ran it on the new process, then carried on with the rest of the run.</td>
            <td className="num">—</td>
          </tr>
        </tbody>
      </table>
      <p className="h-note" style={{ marginTop: 12, marginBottom: 0 }}>The app does no deduplication of its own. Without durable execution, a restart would have started the question over: {w.model_calls} model calls repeated and {cents(w.dollars_of_lookups ?? 0)} of lookups bought a second time.</p>
    </>
  );
}

function Trace({ t }) {
  if (!t) return <p className="h-empty">Token counts appear when the run finishes.</p>;
  if (t.error || t.tokens == null) return <p className="h-empty">Nasiko has no numbers for this session yet.</p>;
  return (
    <>
      <div className="h-tiles">
        <Tile value={t.tokens.toLocaleString()} label={`tokens (${(t.prompt_tokens ?? 0).toLocaleString()} in, ${(t.completion_tokens ?? 0).toLocaleString()} out)`} />
        <Tile value={"$" + (t.model_cost_usd ?? 0).toFixed(4)} label="model cost" />
        <Tile value={t.traces ?? "—"} label="traces" />
      </div>
      {t.view_url && <a className="h-link" href={safeUrl(t.view_url)} target="_blank" rel="noopener noreferrer">Open the session in Nasiko ↗</a>}
    </>
  );
}

export default function Hood({ job, crashN, data }) {
  const [open, setOpen] = useState(() => localStorage.getItem("bb.hood") === "1");
  // A run opens the panel: the process is the thing to watch.
  useEffect(() => { if (job?.id) setOpen(true); }, [job?.id]);
  const c = data?.caseFile?.found ? data.caseFile : null;
  return (
    <details className="hood" open={open} onToggle={e => { setOpen(e.currentTarget.open); localStorage.setItem("bb.hood", e.currentTarget.open ? "1" : "0"); }}>
      <summary>
        <span className="hood-title">Under the hood</span>
        <span className="hood-sub">For the hackathon judges: how the run survives a crash, and what it cost</span>
        <span className="hood-tags"><i>CrewAI</i><i>Diagrid Catalyst</i><i>Relate by Neo4j</i><i>Nasiko</i></span>
      </summary>
      <div className="hood-body">
        <Card title="Crash test" by="Nasiko restarts it · Diagrid resumes it" wide>
          <p className="h-note" style={{ marginBottom: 0 }}><b>“Check and kill agent mid-run”</b> runs the same check, and the agent’s process exits after both paid lookups have finished, as the next agent’s first step starts. Nasiko restarts the container and Diagrid hands the same workflow to the new process. The finished steps, paid lookups included, are replayed from Diagrid’s history and not run again; the app does no deduplication of its own. The kill is ours (the agent exits on purpose, like an out-of-memory kill); the restart and the recovery are real.</p>
        </Card>
        <Card title="The team" by="CrewAI agents · each a Diagrid child workflow" wide>
          <Team job={job} />
          {job?.workflow_id && <p className="h-meta">Parent workflow{job.crash ? " (the same before and after the crash)" : ""} <code>{job.workflow_id}</code></p>}
        </Card>
        <Card title="Saved steps" by="Diagrid Catalyst" wide><Steps job={job} crashN={crashN} /></Card>
        <Card title="What the crash did not cost" by="Diagrid Catalyst" wide><Savings s={c?.savings} /></Card>
        <Card title="This run’s receipt" by="A record of purchases · Diagrid state store"><Ledger r={c?.run_receipt} /></Card>
        <Card title="Tokens and cost" by="Nasiko"><Trace t={job?.status === "done" ? data?.trace : null} /></Card>
        <Card title="Case-file graph" by="Relate by Neo4j" wide>
          <p className="h-note">Everything the team found, stored as a graph: the listing in the middle, each purchase around it, and the facts that purchase paid for. It is how the Judge reads the case, and how a second apartment links to this one through a shared owner, comparable or complaint.</p>
          {c ? <Graph graph={c.graph || { nodes: [], edges: [] }} /> : <p className="h-empty">The graph appears when the run finishes.</p>}
        </Card>
      </div>
    </details>
  );
}
