import { useEffect, useRef, useState } from "react";
import { connect } from "./api";
import Scene from "./Scene";
import Results from "./Results";
import { PRESETS, TOOLS, dur, isDown, isOver, sleep, statusText } from "./util";

const BEDS = [["0", "Studio"], ["1", "1"], ["2", "2"], ["3", "3"], ["4", "4"]];
const BATHS = ["1", "1.5", "2", "3"];
const SAVED = "bb.job";

// The tool step that was open when the agent's process died.
function findCrashStep(job, known) {
  if (known != null) return known;
  const steps = job.run?.steps || [];
  if (isDown(job)) {
    const r = steps.find(s => s.state === "running" && s.kind === "tool");
    if (r) return r.n;
  }
  if (job.crashed_at) {
    const c = Date.parse(job.crashed_at);
    const hit = steps.filter(s => s.kind === "tool" && Date.parse(s.started) <= c + 1000 && (!s.finished || Date.parse(s.finished) >= c - 1000)).pop();
    if (hit) return hit.n;
  }
  return null;
}

function Elapsed({ job }) {
  const [, tick] = useState(0);
  useEffect(() => {
    if (job.finished) return;
    const t = setInterval(() => tick(n => n + 1), 1000);
    return () => clearInterval(t);
  }, [job.finished]);
  const end = job.finished ? Date.parse(job.finished) : Date.now();
  return <span className="elapsed">{dur(Math.max(0, (end - Date.parse(job.started)) / 1000))}</span>;
}

function Checkpoints({ job, crashN }) {
  const steps = job.run?.steps || [], seen = new Set(steps.map(s => s.tool));
  const pending = isOver(job) ? [] : Object.entries(TOOLS).filter(([k]) => !seen.has(k));
  return (
    <ol className="ticks">
      {steps.map(s => {
        if (s.kind !== "tool") return <li key={s.n} className={`tick model ${s.state}`} title={`Model call${s.seconds != null ? ` · ${s.seconds}s` : ""}`}><i /></li>;
        const t = TOOLS[s.tool] || { name: s.tool };
        let cls = s.state, line = s.state === "done" ? `${s.seconds}s` : s.state === "failed" ? "failed" : "running";
        if (s.n === crashN) {
          if (s.state === "running" && isDown(job)) { cls = "dead"; line = "died here"; }
          else if (s.state === "running") line = "re-running";
          else { cls = "resumed"; line = `died, resumed · ${s.seconds}s`; }
        }
        return <li key={s.n} className={`tick tool ${cls}`}><i /><b>{t.name}</b><span>{line}</span></li>;
      })}
      {pending.map(([k, t]) => [
        <li key={k + "m"} className="tick model pending"><i /></li>,
        <li key={k} className="tick tool pending"><i /><b>{t.name}</b><span>waiting</span></li>,
      ])}
    </ol>
  );
}

export default function App() {
  const [conn, setConn] = useState(null);
  const [form, setForm] = useState({ address: PRESETS[0].address, rent: String(PRESETS[0].rent), beds: "0", baths: "1", crash: false });
  const [job, setJob] = useState(null);
  const [body, setBody] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [settled, setSettled] = useState(false);
  const [data, setData] = useState(null);
  const crash = useRef({ id: null, n: null });
  const resultsRef = useRef(null), heroRef = useRef(null);

  if (job && crash.current.id !== job.id) crash.current = { id: job.id, n: null };
  if (job) crash.current.n = findCrashStep(job, crash.current.n);
  const crashN = job ? crash.current.n : null;

  const begin = (j, b) => { setJob(j); setBody(b); setBusy(!isOver(j)); setSettled(false); setData(null); };

  useEffect(() => {
    let off = false;
    connect().then(async c => {
      if (off) return;
      setConn(c);
      if (!c.live) return;
      let saved = null;
      try { saved = JSON.parse(localStorage.getItem(SAVED)); } catch { /* nothing saved */ }
      if (!saved?.id) return;
      const j = await c.api.job(saved.id).catch(() => null);
      if (off || !j || j.error) return localStorage.removeItem(SAVED);
      const b = saved.body;
      setForm({ address: b.address, rent: String(b.asking_rent), beds: String(b.bedrooms), baths: String(b.bathrooms), crash: !!b.crash });
      begin(j, b);
    });
    return () => { off = true; };
  }, []);

  // Poll the job every two seconds until it is done or has failed.
  useEffect(() => {
    if (!conn || !job?.id || !busy) return;
    let off = false;
    (async () => {
      while (!off) {
        await sleep(conn.live ? 2000 : 400);
        if (off) return;
        const j = await conn.api.job(job.id).catch(() => null);
        if (off || !j || j.error) continue;
        setJob(j);
        if (isOver(j)) return setBusy(false);
      }
    })();
    return () => { off = true; };
  }, [conn, job?.id, busy]);

  // When the run is done, read the case file and the trace.
  const doneId = job?.status === "done" ? job.id : null;
  useEffect(() => {
    if (!doneId || !conn) return;
    let off = false;
    const failsafe = setTimeout(() => setSettled(true), 14000);
    (async () => {
      let c = null;
      for (let i = 0; i < 4 && !off && !(c && c.found); i++) {
        if (i) await sleep(2000);
        c = await conn.api.caseFile(body.address, body.asking_rent).catch(() => null);
      }
      if (off) return;
      setData({ caseFile: c, trace: null });
      if (!job.session) return setData({ caseFile: c, trace: { error: true } });
      let t = null;
      for (let i = 0; i < 3 && !off && !(t && t.tokens != null); i++) {
        if (i) await sleep(4000);
        t = await conn.api.trace(job.session).catch(() => null);
      }
      if (!off) setData({ caseFile: c, trace: t || { error: true } });
    })();
    return () => { off = true; clearTimeout(failsafe); };
  }, [doneId, conn]);

  const show = job?.status === "done" && settled && data;
  useEffect(() => { if (show) resultsRef.current?.scrollIntoView({ behavior: "smooth", block: "start" }); }, [!!show]);

  async function submit(ev) {
    ev.preventDefault();
    if (busy || !conn) return;
    const b = { address: form.address.trim(), asking_rent: +form.rent, bedrooms: +form.beds, bathrooms: +form.baths, crash: form.crash };
    if (!b.address) return setError("Enter the apartment's address.");
    if (!(b.asking_rent > 0)) return setError("Enter the asking rent in dollars a month.");
    setError("");
    setBusy(true);
    try {
      const j = await conn.api.check(b);
      if (conn.live) localStorage.setItem(SAVED, JSON.stringify({ id: j.id, body: b }));
      begin(j, b);
      heroRef.current?.scrollIntoView({ behavior: "smooth", block: "start" });
    } catch (e) {
      setBusy(false);
      setError(e.message || "Could not start the check.");
    }
  }

  const set = patch => setForm(f => ({ ...f, ...patch }));
  const crashTool = job?.run?.steps.find(s => s.n === crashN)?.tool;
  const [title, sub] = job ? statusText(job, crashTool) : [];

  return (
    <>
      <header className="mast">
        <span className="mast-title">bedbuggin</span>
        <span className="mast-sub">An agent that never pays for the same lookup twice</span>
        <span className={`conn ${conn ? (conn.live ? "live" : "mock") : ""}`}>
          {!conn ? "connecting…" : conn.live ? `Live · agent “${conn.agent}” on Nasiko` : "Sample data · server not connected"}
        </span>
      </header>

      <main>
        <section className="hero" ref={heroRef}>
          <figure className="stage">
            <Scene job={job} crashN={crashN} onSettled={() => setSettled(true)} />
          </figure>

          {job && (
            <div className="run">
              <div className={`status ${job.status}`} aria-live="polite">
                <span className="pulse" />
                <div><strong>{title}</strong><span>{sub}</span></div>
                <Elapsed job={job} />
              </div>
              <div>
                <Checkpoints job={job} crashN={crashN} />
                <p className="wf">Checkpointed on Diagrid Catalyst{job.workflow_id && <>{job.crash ? " · same workflow before and after the crash" : ""} · <code>{job.workflow_id}</code></>}</p>
              </div>
            </div>
          )}

          <div className="ask">
            <div className="ask-head">
              <h1>Is this apartment a rip-off?</h1>
              <p className="lede">Enter a San Francisco listing. One agent runs five errands and comes back with a verdict and a receipt.</p>
            </div>
            <form onSubmit={submit} noValidate>
              <label className="field f-address">
                <span>Address</span>
                <input type="text" value={form.address} onChange={e => set({ address: e.target.value })} placeholder="640 Eddy St, San Francisco, CA 94109" autoComplete="off" />
              </label>
              <label className="field f-rent">
                <span>Rent, $ a month</span>
                <input type="number" min="1" step="1" inputMode="numeric" value={form.rent} onChange={e => set({ rent: e.target.value })} placeholder="2300" />
              </label>
              <fieldset className="field">
                <legend>Bedrooms</legend>
                <div className="seg">
                  {BEDS.map(([v, l]) => <label key={v}><input type="radio" name="beds" value={v} checked={form.beds === v} onChange={() => set({ beds: v })} />{l}</label>)}
                </div>
              </fieldset>
              <fieldset className="field">
                <legend>Bathrooms</legend>
                <div className="seg">
                  {BATHS.map(v => <label key={v}><input type="radio" name="baths" value={v} checked={form.baths === v} onChange={() => set({ baths: v })} />{v}</label>)}
                </div>
              </fieldset>
              <button className="go" type="submit" disabled={busy || !conn}>{busy ? "Checking…" : "Check this apartment"}</button>
              <div className="presets">
                <span>Try</span>
                {PRESETS.map(p => (
                  <button type="button" key={p.address} onClick={() => set({ address: p.address, rent: String(p.rent), beds: p.beds, baths: p.baths })}>{p.address.split(",")[0]}</button>
                ))}
              </div>
              <label className="kill">
                <input type="checkbox" checked={form.crash} onChange={e => set({ crash: e.target.checked })} />
                <span><b>Kill the agent mid-run</b> <small>Its process dies right after it pays for the rent estimate. Watch it recover.</small></span>
              </label>
              {error && <p className="form-error" role="alert">{error}</p>}
            </form>
          </div>
        </section>

        <div ref={resultsRef}>
          {show && <Results data={data} job={job} body={body} live={conn.live} />}
          {job?.status === "done" && !show && <p className="waiting">Writing up the case file…</p>}
        </div>
      </main>

      <footer className="foot">
        <span>Built at Durable Agents Hack Day with</span>
        <b>CrewAI</b><b>Diagrid Catalyst</b><b>Relate by Neo4j</b><b>Nasiko</b>
        <span>Data: RentCast, Exa, SF 311 open data.</span>
      </footer>
    </>
  );
}
