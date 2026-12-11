import { useState } from "react";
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

function Ledger({ r }) {
  if (!r) return <p className="h-empty">The receipt appears when the run finishes.</p>;
  return (
    <>
      <div className="h-tiles">
        <Tile value={cents(r.total_paid ?? 0)} label="paid for lookups" />
        <Tile value={cents(r.saved_by_not_paying_twice ?? 0)} label="not paid twice" tone="ok" />
        <Tile value={r.times_a_restart_would_have_paid_again ?? 0} label="lookups reused from the ledger" tone="ok" />
        <Tile value={(r.crashes_survived || []).length} label="crashes survived" tone={(r.crashes_survived || []).length ? "bad" : ""} />
      </div>
      <table className="h-table">
        <thead><tr><th>Lookup</th><th className="num">Paid</th><th>Bought by process</th><th>At</th><th className="num">Reused</th></tr></thead>
        <tbody>
          {(r.lookups || []).map((k, i) => (
            <tr key={i}>
              <td>{k.what || k.source}{k.simulated && <span className="h-pill">simulated</span>}{k.possible_double_charge && <span className="h-pill bad">possible double charge</span>}</td>
              <td className="num">{cents(k.paid)}</td><td><code>{k.bought_by_process}</code></td><td>{clock(k.bought_at)}</td>
              <td className="num">{k.reused_after_restart ? `${k.reused_after_restart}×` : "—"}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {(r.crashes_survived || []).map((k, i) => (
        <p className="h-crashline" key={i}>Process <code>{k.process_that_died}</code> died after <b>{TOOLS[k.died_after_step]?.name.toLowerCase() || k.died_after_step}</b> at {clock(k.at)}. {k.cause}</p>
      ))}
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

export default function Hood({ job, crashN, data, crash, setCrash, busy }) {
  const [open, setOpen] = useState(() => localStorage.getItem("bb.hood") === "1");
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
          <label className="h-switch">
            <input type="checkbox" checked={crash} disabled={busy} onChange={e => setCrash(e.target.checked)} />
            <span><b>Kill the agent mid-run</b>The process exits right after it pays for the rent estimate and before Diagrid hears the step finished. Nasiko restarts the container, Diagrid hands the same workflow to the new process, and the re-run step finds its purchase in the ledger instead of paying again.</span>
          </label>
        </Card>
        <Card title="The team" by="CrewAI agents · each a Diagrid child workflow" wide>
          <Team job={job} />
          {job?.workflow_id && <p className="h-meta">Parent workflow{job.crash ? " (the same before and after the crash)" : ""} <code>{job.workflow_id}</code></p>}
        </Card>
        <Card title="Saved steps" by="Diagrid Catalyst" wide><Steps job={job} crashN={crashN} /></Card>
        <Card title="Purchase ledger" by="Diagrid state store"><Ledger r={c?.receipt} /></Card>
        <Card title="Tokens and cost" by="Nasiko"><Trace t={job?.status === "done" ? data?.trace : null} /></Card>
        <Card title="Case-file graph" by="Relate by Neo4j" wide>
          <p className="h-note">Everything the team found, stored as a graph: the listing in the middle, each purchase around it, and the facts that purchase paid for. It is how the Judge reads the case, and how a second apartment links to this one through a shared owner, comparable or complaint.</p>
          {c ? <Graph graph={c.graph || { nodes: [], edges: [] }} /> : <p className="h-empty">The graph appears when the run finishes.</p>}
        </Card>
      </div>
    </details>
  );
}
