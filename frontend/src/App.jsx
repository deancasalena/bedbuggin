import { useEffect, useRef, useState } from "react";
import { connect } from "./api";
import Scene from "./Scene";
import Results from "./Results";
import Hood from "./Hood";
import { PRESETS, dur, isDown, isOver, sleep, statusText } from "./util";

const SAVED = "bb.job";

// Where the run is: enter the listing, watch the team work (and, on a kill run, die and
// resume), then read the verdict. Finished stages stay lit, so the path taken is visible.
function Stepper({ job, show }) {
  const kill = !!job?.crash, down = isDown(job), done = job?.status === "done", failed = job?.status === "failed";
  const died = kill && (down || job?.recovered || job?.crashed_at);
  const stages = [
    { label: "Enter the listing", state: job ? "done" : "now" },
    { label: "The team works", state: !job ? "todo" : died || done || failed ? "done" : "now" },
    ...(kill ? [
      { label: "Agent killed", state: !job ? "todo" : down ? "now bad" : died ? "done bad" : "todo" },
      { label: "Same run resumes", state: !died || down ? "todo" : done || failed ? "done" : "now" },
    ] : []),
    { label: failed ? "Run failed" : "Verdict", state: done && show ? "now" : done || failed ? "now" : "todo" },
  ];
  return (
    <ol className="stepper" aria-label="Progress">
      {stages.map((st, i) => <li key={st.label} className={st.state}><i>{i + 1}</i><span>{st.label}</span></li>)}
    </ol>
  );
}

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

export default function App() {
  const [conn, setConn] = useState(null);
  const [form, setForm] = useState({ address: PRESETS[0].address, rent: String(PRESETS[0].rent), beds: "0", baths: "1", crash: false });
  const [job, setJob] = useState(null);
  const [body, setBody] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [settled, setSettled] = useState(false);
  const [data, setData] = useState(null);
  const [pass, setPass] = useState("");
  const [signedIn, setSignedIn] = useState(false);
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
      setSignedIn(!c.loginRequired || c.api.signedIn());
      let saved = null;
      try { saved = JSON.parse(localStorage.getItem(SAVED)); } catch { /* nothing saved */ }
      if (!saved?.id) return;
      const j = await c.api.job(saved.id).catch(() => null);
      if (off || !j || j.error) return localStorage.removeItem(SAVED);
      const b = saved.body;
      setForm({ address: b.address, rent: String(b.asking_rent), beds: String(b.bedrooms ?? ""), baths: String(b.bathrooms ?? ""), crash: !!b.crash });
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
        const j = await conn.api.job(job.id).catch(e => { if (e.code === "login") setSignedIn(false); return null; });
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
        c = await conn.api.caseFile(body.address, body.asking_rent, job.workflow_id).catch(e => { if (e.code === "login") setSignedIn(false); return null; });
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
  // The verdict appears below the run; the page stays on the process so it can still be read.

  async function submit(ev, crash = false) {
    ev.preventDefault();
    if (!conn) return;
    if (busy) {  // a run is going: the only thing to do here is sign in again if the token expired
      if (!(conn.loginRequired && !signedIn)) return;
      if (!pass.trim()) return setError("Enter the passphrase to keep watching this check.");
      try { await conn.api.login(pass.trim()); setSignedIn(true); setPass(""); setError(""); } catch (e) { setError(e.message); }
      return;
    }
    // Bedrooms and bathrooms are optional: left blank, the agents work from the address alone.
    const num = v => (String(v).trim() === "" ? null : +v);
    const b = { address: form.address.trim(), asking_rent: +form.rent, bedrooms: num(form.beds), bathrooms: num(form.baths), crash: !!crash, fresh: form.fresh !== false };
    if (!b.address) return setError("Enter the apartment's address.");
    if (!(b.asking_rent > 0)) return setError("Enter the asking rent in dollars a month.");
    if (b.bedrooms != null && !(b.bedrooms >= 0 && b.bedrooms <= 20)) return setError("Bedrooms should be a number from 0 (a studio) to 20.");
    if (b.bathrooms != null && !(b.bathrooms > 0 && b.bathrooms <= 20)) return setError("Bathrooms should be a number above 0, such as 1 or 2.5.");
    const mustSignIn = conn.loginRequired && !signedIn;
    if (mustSignIn && !pass.trim()) return setError("Enter the passphrase to run a live check.");
    setError("");
    setBusy(true);
    try {
      if (mustSignIn) { await conn.api.login(pass.trim()); setSignedIn(true); setPass(""); }
      const j = await conn.api.check(b);
      if (conn.live) localStorage.setItem(SAVED, JSON.stringify({ id: j.id, body: b }));
      begin(j, b);
      heroRef.current?.scrollIntoView({ behavior: "smooth", block: "start" });
    } catch (e) {
      setBusy(false);
      if (e.code === "login") setSignedIn(false);
      setError(e.message || "Could not start the check.");
    }
  }

  const set = patch => setForm(f => ({ ...f, ...patch }));

  const crashTool = job?.run?.steps.find(s => s.n === crashN)?.tool;
  const [title, sub] = job ? statusText(job, crashTool) : [];

  return (
    <>
      <header className="mast">
        <a className="mast-title" href="./">bedbuggin</a>
        <span className="mast-sub">Three agents check the rent, the bed bugs and the web</span>
        <span className={`conn ${conn ? (conn.live ? "live" : "mock") : ""}`}>
          {!conn ? "connecting…" : conn.live ? `Live · agent “${conn.agent}” on Nasiko${conn.loginRequired && !signedIn ? " · passphrase needed" : ""}` : conn.up ? "Sample replay · ?mock" : "Sample data · server not connected"}
        </span>
      </header>

      <Stepper job={job} show={!!show} />

      <main>
        <section className="hero" ref={heroRef}>
          <div className="ask">
            <h1>Is this apartment a <span className="q">rip-off?</span></h1>
            <p className="lede">Enter a San Francisco listing. Three agents buy the property record and a rent estimate, check bed bug complaints and the web, and come back with a verdict.</p>
            <form onSubmit={submit} noValidate>
              <label className="field">
                <span>Address</span>
                <input type="text" value={form.address} onChange={e => set({ address: e.target.value })} placeholder="640 Eddy St, San Francisco, CA 94109" autoComplete="off" />
              </label>
              <div className="presets">
                {PRESETS.map(p => (
                  <button type="button" key={p.address} onClick={() => set({ address: p.address, rent: String(p.rent), beds: p.beds, baths: p.baths })}>{p.address.split(",")[0]}</button>
                ))}
              </div>
              <label className="field">
                <span>Asking rent, dollars a month</span>
                <input type="number" min="1" step="1" inputMode="numeric" value={form.rent} onChange={e => set({ rent: e.target.value })} placeholder="2300" />
              </label>
              <div className="pair">
                <label className="field">
                  <span>Bedrooms</span>
                  <input type="number" min="0" max="20" step="1" inputMode="numeric" value={form.beds} onChange={e => set({ beds: e.target.value })} placeholder="0" />
                  <small>0 for a studio</small>
                </label>
                <label className="field">
                  <span>Bathrooms</span>
                  <input type="number" min="0" max="20" step="0.5" inputMode="decimal" value={form.baths} onChange={e => set({ baths: e.target.value })} placeholder="1" />
                  <small>halves are fine: 1.5, 2.5</small>
                </label>
              </div>
              {conn?.loginRequired && !signedIn && (
                <div className="signin">
                  <label className="field">
                    <span>Passphrase for the live demo</span>
                    <input type="password" value={pass} onChange={e => setPass(e.target.value)} autoComplete="off" />
                  </label>
                  <small>A live check spends real lookups, so it needs the passphrase.</small>
                </div>
              )}
              {error && <p className="form-error" role="alert">{error}</p>}
              <label className="fresh">
                <input type="checkbox" checked={form.fresh !== false} disabled={busy} onChange={e => set({ fresh: e.target.checked })} />
                <span><b>Start fresh.</b> Forget anything already on file for this address, so this run buys every lookup itself.</span>
              </label>
              <div className="actions">
                <button className="go" type="submit" disabled={!conn || (busy && !(conn.loginRequired && !signedIn))}>
                  {busy ? (conn?.loginRequired && !signedIn ? "Sign in again" : "Checking…") : "Check this apartment"}
                </button>
                {!busy && (
                  <button className="go kill" type="button" disabled={!conn} onClick={e => submit(e, true)}>
                    Check and kill agent mid-run
                  </button>
                )}
              </div>
            </form>
          </div>

          <figure className="stage">
            <Scene job={job} crashN={crashN} onSettled={() => setSettled(true)} />
            {job && (
              <figcaption>
                <div className={`status ${job.status}`} aria-live="polite">
                  <span className="pulse" />
                  <div><strong>{title}</strong><span>{sub}</span></div>
                  <Elapsed job={job} />
                </div>
              </figcaption>
            )}
          </figure>
        </section>

        <Hood job={job} crashN={crashN} data={data} />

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
