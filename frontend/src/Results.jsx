import Graph from "./Graph";
import { TOOLS, bedsLabel, cents, clock, dollars, safeUrl } from "./util";

const Head = ({ children, by }) => <h2 className="sec"><span>{children}</span>{by && <em>{by}</em>}</h2>;

// The agent's markdown: bold, bullets, paragraphs.
function Prose({ text }) {
  const inline = s => s.split(/\*\*(.+?)\*\*/g).map((part, i) => (i % 2 ? <strong key={i}>{part}</strong> : part));
  const blocks = [];
  let list = null;
  for (const raw of String(text || "").replace(/^↻\s*/, "").split("\n")) {
    const line = raw.trim(), item = /^[-*]\s+(.*)/.exec(line);
    if (item) { if (!list) blocks.push((list = [])); list.push(item[1]); continue; }
    list = null;
    if (line) blocks.push(line);
  }
  return (
    <div className="prose">
      {blocks.map((b, i) => (Array.isArray(b) ? <ul key={i}>{b.map((li, k) => <li key={k}>{inline(li)}</li>)}</ul> : <p key={i}>{inline(b)}</p>))}
    </div>
  );
}

function Range({ c }) {
  const l = c.listing || {}, v = c.verdict || {}, comps = (c.comparables || []).filter(x => x.rent);
  if (l.estimate == null || l.asking_rent == null) return null;
  const vals = [l.asking_rent, l.estimate, l.estimate_low, l.estimate_high, ...comps.map(x => x.rent)].filter(x => x != null);
  const lo = Math.min(...vals), hi = Math.max(...vals), pad = (hi - lo) * 0.06 || 100;
  const x = val => (((val - (lo - pad)) / (hi - lo + 2 * pad)) * 100).toFixed(2) + "%";
  const band = l.estimate_low != null && l.estimate_high != null;
  return (
    <>
      <div className="range" role="img" aria-label={`Asking rent ${dollars(l.asking_rent)} against an estimate of ${dollars(l.estimate)}`}>
        <div className="track" />
        {band && <div className="band" style={{ left: x(l.estimate_low), width: `calc(${x(l.estimate_high)} - ${x(l.estimate_low)})` }} />}
        {band && <div className="lab" style={{ left: x(l.estimate_low) }}><b>{dollars(l.estimate_low)}</b>low</div>}
        {band && <div className="lab" style={{ left: x(l.estimate_high) }}><b>{dollars(l.estimate_high)}</b>high</div>}
        <div className="est" style={{ left: x(l.estimate) }} />
        <div className="lab" style={{ left: x(l.estimate) }}><b>{dollars(l.estimate)}</b>estimate</div>
        {comps.map((k, i) => <div key={i} className="comp" style={{ left: x(k.rent) }} title={`${k.address}: ${dollars(k.rent)}`} />)}
        <div className="askline" style={{ left: x(l.asking_rent) }} />
        <div className="asklab" style={{ left: x(l.asking_rent) }}>asking {dollars(l.asking_rent)}</div>
      </div>
      <p className="keyline">
        <span><i className="k-band" />RentCast estimate range</span>
        {comps.length > 0 && <span><i className="k-comp" />comparable units: {v.comparables_cheaper_than_asking ?? "?"} of {v.comparables_total ?? comps.length} cost less than asking{v.comparable_median ? `, median ${dollars(v.comparable_median)}` : ""}</span>}
      </p>
    </>
  );
}

function Verdict({ c, job, body }) {
  const v = c.verdict || {}, l = c.listing || {}, d = v.dollars_vs_estimate;
  const call = v.call || "CAN'T SAY";
  const headline = d == null ? "No estimate to compare against" : d === 0 ? "Right at the estimate"
    : `${dollars(Math.abs(d))} (${Math.abs(v.percent_vs_estimate)}%) ${d > 0 ? "above" : "below"} the estimate`;
  const facts = [
    ["Asking", dollars(l.asking_rent) + " a month"], ["Unit", body ? `${bedsLabel(body.bedrooms)}, ${body.bathrooms} bath` : null],
    ["Built", l.year_built], ["Size", l.sqft && l.sqft.toLocaleString() + " sq ft"], ["Type", l.property_type],
    ["Units", l.units_in_building], ["Last sold", l.last_sale_date && String(l.last_sale_date).slice(0, 10)],
    ["Owner", (c.owners || []).map(o => o.name).filter(Boolean).join(", ")],
  ].filter(([, val]) => val != null && val !== "");
  return (
    <article className={`verdict${call === "RIP-OFF" ? " bad" : ""}`}>
      <p className="dateline">{l.address || job.address}</p>
      <div className="call">
        <div className="stamp">{call}</div>
        <div>
          <h3>{headline}</h3>
          <p className="why">{v.why}</p>
          {v.bed_bug_warning && <p className="warn">{v.bed_bug_warning}</p>}
        </div>
      </div>
      <Range c={c} />
      <p className="facts">{facts.map(([k, val]) => <span key={k}><i>{k}</i> {val}</span>)}</p>
      {job.answer && <><h4>What the agent said</h4><Prose text={job.answer} /></>}
    </article>
  );
}

function Receipt({ r }) {
  const lookups = r.lookups || [];
  return (
    <aside className="receipt">
      <div className="r-title">RECEIPT</div>
      <div className="r-sub">purchase ledger · Diagrid state store</div>
      {lookups.length === 0 && <p>No lookups bought.</p>}
      {lookups.map((k, i) => (
        <div className="r-item" key={i}>
          <div className="r-row"><span>{k.what || k.source}</span><span>{cents(k.paid)}</span></div>
          <div className="r-note">
            bought by {k.bought_by_process} at {clock(k.bought_at)}
            {k.reused_after_restart > 0 && <b>reused {k.reused_after_restart}× instead of bought again</b>}
            {k.simulated && <span>simulated: canned data, no key set</span>}
            {k.possible_double_charge && <b className="red">possible double charge: the process died mid-purchase</b>}
          </div>
        </div>
      ))}
      <div className="r-rule" />
      <div className="r-row r-total"><span>TOTAL PAID</span><span>{cents(r.total_paid ?? 0)}</span></div>
      {r.times_a_restart_would_have_paid_again > 0 && (
        <div className="r-saved">
          <b>{cents(r.saved_by_not_paying_twice)} NOT PAID TWICE</b>
          {r.times_a_restart_would_have_paid_again} time(s) a restart or a repeat check reused a lookup from the ledger.
        </div>
      )}
      {(r.crashes_survived || []).map((k, i) => (
        <div className="r-crash" key={i}>CRASH SURVIVED: process {k.process_that_died} died after {TOOLS[k.died_after_step]?.name.toLowerCase() || k.died_after_step} at {clock(k.at)}</div>
      ))}
      {(r.processes_involved || []).length > 0 && <div className="r-note">processes: {r.processes_involved.join(" · ")}</div>}
      <div className="r-thanks">* * * nothing paid twice * * *</div>
    </aside>
  );
}

function Comps({ c }) {
  const ask = c.listing?.asking_rent, comps = [...(c.comparables || [])].sort((a, b) => (a.rent ?? 0) - (b.rent ?? 0));
  if (!comps.length) return <p className="empty">No comparables came back for this address.</p>;
  return (
    <table>
      <thead><tr><th>Address</th><th>Unit</th><th className="num">Sq ft</th><th className="num">Away</th><th className="num">Rent</th><th className="num">vs asking</th></tr></thead>
      <tbody>
        {comps.map((k, i) => {
          const d = ask != null && k.rent != null ? k.rent - ask : null;
          return (
            <tr key={i}>
              <td>{k.address}</td><td>{bedsLabel(k.bedrooms)}</td><td className="num">{k.sqft ? k.sqft.toLocaleString() : "—"}</td>
              <td className="num">{k.miles != null ? k.miles + " mi" : "—"}</td><td className="num"><b>{dollars(k.rent)}</b></td>
              <td className={`num ${d < 0 ? "cheaper" : ""}`}>{d == null ? "" : d < 0 ? "−" + dollars(-d) : "+" + dollars(d)}</td>
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}

function Complaints({ b = {} }) {
  const rows = b.reports_shown || [];
  return (
    <>
      <div className="stats">
        <div className={b.same_building ? "hot" : ""}><b>{b.same_building ?? 0}</b><span>at this building</span></div>
        <div><b>{b.nearby_total ?? 0}</b><span>within {b.within_metres ?? "?"} m</span></div>
        <div><b>{b.most_recent || "—"}</b><span>most recent</span></div>
      </div>
      {rows.length === 0 ? <p className="empty">No complaints on record nearby.</p> : (
        <table>
          <thead><tr><th>Date</th><th>Address</th><th className="num">Away</th><th>Status</th></tr></thead>
          <tbody>
            {rows.map((r, i) => (
              <tr key={i} className={r.same_building ? "same" : ""}>
                <td>{r.date}</td><td>{r.address}{r.same_building ? " · this building" : ""}</td>
                <td className="num">{r.meters_away != null ? r.meters_away + " m" : "—"}</td><td>{r.status}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </>
  );
}

function Trace({ t }) {
  if (!t) return <p className="empty">Reading the trace from Nasiko…</p>;
  if (t.error || t.tokens == null) return <p className="empty">Nasiko has no numbers for this session yet.</p>;
  return (
    <>
      <div className="stats">
        <div><b>{t.tokens.toLocaleString()}</b><span>tokens: {(t.prompt_tokens ?? 0).toLocaleString()} in, {(t.completion_tokens ?? 0).toLocaleString()} out</span></div>
        <div><b>${(t.model_cost_usd ?? 0).toFixed(4)}</b><span>model cost</span></div>
        <div><b>{t.traces ?? "—"}</b><span>trace(s)</span></div>
      </div>
      {t.view_url && <a href={safeUrl(t.view_url)} target="_blank" rel="noopener noreferrer">Open the session in Nasiko</a>}
    </>
  );
}

export default function Results({ data, job, body, live }) {
  const c = data.caseFile;
  if (!c || !c.found) {
    return (
      <section className="results">
        <Head>The verdict</Head>
        {job.answer && <Prose text={job.answer} />}
        <p className="empty">No case file for this address yet: the agent bought no lookups.</p>
      </section>
    );
  }
  const web = c.web || [];
  return (
    <section className="results">
      {!live && <p className="sample-note"><b>Sample replay.</b> The server is not connected, so everything below is the recorded run for 640 Eddy St at $2,300, whatever was typed in the form.</p>}
      <Head by="CrewAI agent">The verdict</Head>
      <div className="front">
        <Verdict c={c} job={job} body={body} />
        <Receipt r={c.receipt || {}} />
      </div>

      <div className="cols">
        <div><Head by="RentCast">Comparable units</Head><Comps c={c} /></div>
        <div><Head by="SF 311 open data">Bed bug complaints</Head><Complaints b={c.bed_bug_complaints} /></div>
      </div>

      <Head by="Relate by Neo4j">The case file, as a graph</Head>
      <Graph graph={c.graph || { nodes: [], edges: [] }} />

      <div className="cols wide">
        <div>
          <Head by="Exa">On the web</Head>
          {web.length === 0 ? <p className="empty">Nothing found on the web.</p> : (
            <ul className="web">
              {web.map((w, i) => {
                const text = String(w.excerpt || "").replace(/[#*\n]+/g, " ").replace(/\s+/g, " ").trim();
                return <li key={i}><a href={safeUrl(w.url)} target="_blank" rel="noopener noreferrer">{w.title || w.url}</a><p>{text.slice(0, 190)}{text.length > 190 ? "…" : ""}</p></li>;
              })}
            </ul>
          )}
        </div>
        <div><Head by="Nasiko">Tokens and cost</Head><Trace t={data.trace} /></div>
      </div>
    </section>
  );
}
