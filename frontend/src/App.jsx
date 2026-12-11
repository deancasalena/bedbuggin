import { useEffect, useRef, useState } from "react";
import { connect } from "./api";
import Scene from "./Scene";
import Results from "./Results";
import Hood from "./Hood";
import { PRESETS, addressFromUrl, dur, isDown, isOver, sleep, statusText } from "./util";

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

export default function App() {
  const [conn, setConn] = useState(null);
  const [form, setForm] = useState({ address: PRESETS[0].address, rent: String(PRESETS[0].rent), beds: "0", baths: "1", crash: false });
  const [job, setJob] = useState(null);
  const [body, setBody] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [settled, setSettled] = useState(false);
  const [data, setData] = useState(null);
  const [link, setLink] = useState("");
  const [linkNote, setLinkNote] = useState(null);
  const [reading, setReading] = useState(false);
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

  // Fill the form from a listing link. The address in the link itself goes in at once;
  // the rent and rooms follow if the server can read the listing page.
  const [lit, setLit] = useState([]);
  const flash = names => { setLit(names); setTimeout(() => setLit([]), 1800); };
  async function readLink(value = link) {
    let url = value.trim();
    if (!url || !conn || reading) return;
    if (!/^https?:\/\//i.test(url)) url = "https://" + url.replace(/^\/+/, "");
    let host = "";
    try { host = new URL(url).hostname; } catch { /* not a link */ }
    if (!host.includes(".")) return setLinkNote({ bad: true, text: "That doesn’t look like a link. Paste the listing’s web address." });
    setLink(url);
    const fromLink = addressFromUrl(url);
    if (fromLink) { set({ address: fromLink }); flash(["address"]); }
    setReading(true);
    setLinkNote({ busy: true, text: fromLink ? "Got the address from the link. Reading the listing for the rent…" : "Reading the listing…" });
    const r = (await conn.api.listing(url).catch(() => null)) || {};
    const patch = {}, filled = [], fromPage = [];
    const address = r.address || fromLink;
    if (address) { patch.address = address; filled.push("address"); }
    if (r.asking_rent) { patch.rent = String(Math.round(r.asking_rent)); filled.push("rent"); fromPage.push("rent"); }
    else if (address) patch.rent = "";  // a new address with the last listing's rent would be a wrong check
    if (r.bedrooms != null) { patch.beds = String(Math.min(4, Math.max(0, Math.round(r.bedrooms)))); filled.push("beds"); fromPage.push("bedrooms"); }
    if (r.bathrooms != null) { patch.baths = BATHS.reduce((best, v) => (Math.abs(+v - r.bathrooms) < Math.abs(+best - r.bathrooms) ? v : best)); filled.push("baths"); fromPage.push("bathrooms"); }
    set(patch);
    flash(filled);
    setReading(false);
    const missing = [!address && "the address", !r.asking_rent && "the rent"].filter(Boolean);
    setLinkNote(!filled.length
      ? { bad: true, text: "Couldn’t read that listing. Fill it in below." }
      : {
        bad: missing.length > 0,
        text: `Filled in ${filled.length === 1 ? "the address" : "what the listing shows"}.`
          + (fromPage.length ? ` The ${fromPage.join(", ")} came from the listing page, so check ${fromPage.length > 1 ? "them" : "it"}.` : "")
          + (missing.length ? ` Add ${missing.join(" and ")} below.` : ""),
      });
  }

  const crashTool = job?.run?.steps.find(s => s.n === crashN)?.tool;
  const [title, sub] = job ? statusText(job, crashTool) : [];

  return (
    <>
      <header className="mast">
        <div className="mast-top">
          <span>San Francisco, Calif.</span>
          <span>Durable Agents Hack Day · December 11, 2026</span>
          <span className={`conn ${conn ? (conn.live ? "live" : "mock") : ""}`}>
            {!conn ? "connecting…" : conn.live ? `Live · agent “${conn.agent}” on Nasiko` : conn.up ? "Sample replay · ?mock" : "Sample data · server not connected"}
          </span>
        </div>
        <div className="mast-title">bedbuggin</div>
        <div className="mast-sub">Three agents check the rent, the bed bugs and the web, and never pay for the same lookup twice</div>
      </header>

      <main>
        <section className="hero" ref={heroRef}>
          <div className="ask">
            <h1>Is this apartment a rip-off?</h1>
            <p className="lede">Paste a San Francisco listing, or type it in. Three agents buy the property record and a rent estimate, check bed bug complaints and the web, and come back with a verdict.</p>
            <form onSubmit={submit} noValidate>
              <div className="linkrow">
                <label className="field">
                  <span>Paste a listing link</span>
                  <input type="text" inputMode="url" className="linkinput" value={link} placeholder="https://… Craigslist, Zillow, Apartments.com"
                    onChange={e => setLink(e.target.value)}
                    onKeyDown={e => { if (e.key === "Enter") { e.preventDefault(); readLink(); } }}
                    onPaste={e => { const t = e.clipboardData.getData("text"); if (/^https?:\/\//i.test(t.trim())) { e.preventDefault(); setLink(t.trim()); readLink(t); } }} />
                </label>
                <button type="button" className="ghost" onClick={() => readLink()} disabled={!link.trim() || reading}>{reading ? "Reading…" : "Fill in"}</button>
                <p className={`linknote${linkNote?.bad ? " bad" : ""}${linkNote?.busy ? " busy" : ""}`} aria-live="polite">{linkNote ? linkNote.text : "or fill it in yourself:"}</p>
              </div>
              <label className={`field${lit.includes("address") ? " lit" : ""}`}>
                <span>Address</span>
                <input type="text" value={form.address} onChange={e => set({ address: e.target.value })} placeholder="640 Eddy St, San Francisco, CA 94109" autoComplete="off" />
              </label>
              <div className="presets">
                {PRESETS.map(p => (
                  <button type="button" key={p.address} onClick={() => set({ address: p.address, rent: String(p.rent), beds: p.beds, baths: p.baths })}>{p.address.split(",")[0]}</button>
                ))}
              </div>
              <label className={`field${lit.includes("rent") ? " lit" : ""}`}>
                <span>Asking rent, dollars a month</span>
                <input type="number" min="1" step="1" inputMode="numeric" value={form.rent} onChange={e => set({ rent: e.target.value })} placeholder="2300" />
              </label>
              <div className="pair">
                <fieldset className={`field${lit.includes("beds") ? " lit" : ""}`}>
                  <legend>Bedrooms</legend>
                  <div className="seg">
                    {BEDS.map(([v, l]) => <label key={v}><input type="radio" name="beds" value={v} checked={form.beds === v} onChange={() => set({ beds: v })} />{l}</label>)}
                  </div>
                </fieldset>
                <fieldset className={`field${lit.includes("baths") ? " lit" : ""}`}>
                  <legend>Bathrooms</legend>
                  <div className="seg">
                    {BATHS.map(v => <label key={v}><input type="radio" name="baths" value={v} checked={form.baths === v} onChange={() => set({ baths: v })} />{v}</label>)}
                  </div>
                </fieldset>
              </div>
              {error && <p className="form-error" role="alert">{error}</p>}
              <button className="go" type="submit" disabled={busy || !conn}>{busy ? "Checking…" : "Check this apartment"}</button>
            </form>
          </div>

          <figure className="stage">
            <Scene job={job} crashN={crashN} onSettled={() => setSettled(true)} />
            <figcaption>
              {!job ? (
                <p className="idle">Three agents, one small bug each. Every errand is a lookup: out to the source, and back with what it found.</p>
              ) : (
                <div className={`status ${job.status}`} aria-live="polite">
                  <span className="pulse" />
                  <div><strong>{title}</strong><span>{sub}</span></div>
                  <Elapsed job={job} />
                </div>
              )}
            </figcaption>
          </figure>
        </section>

        <Hood job={job} crashN={crashN} data={data} crash={form.crash} setCrash={v => set({ crash: v })} busy={busy} />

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
