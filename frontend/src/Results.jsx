import { SAMPLE } from "./api";
import { bedsLabel, dollars, safeUrl } from "./util";

const Head = ({ children, by }) => <h2 className="sec"><span>{children}</span>{by && <em>{by}</em>}</h2>;

// The agent's markdown: bold, bullets, paragraphs.
function Prose({ text }) {
  const inline = s => s.split(/\*\*(.+?)\*\*/g).map((part, i) => (i % 2 ? <strong key={i}>{part}</strong> : part));
  const blocks = [];
  let list = null;
  for (const raw of String(text || "").split("\n")) {
    const line = raw.trim(), item = /^[-*]\s+(.*)/.exec(line);
    if (/^\**receipt\b/i.test(item ? item[1] : line)) break;  // the receipt and crash notes live under the hood
    if (item) { if (!list) blocks.push((list = [])); list.push(item[1]); continue; }
    list = null;
    if (line && !/^(↻|Recovered after a restart)/.test(line)) blocks.push(line);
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
    ["Asking", dollars(l.asking_rent) + " a month"], ["Unit", body?.bedrooms != null ? bedsLabel(body.bedrooms) + (body.bathrooms ? `, ${body.bathrooms} bath` : "") : null],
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
      {job.answer && <><h4>The Judge’s write-up</h4><Prose text={job.answer} /></>}
    </article>
  );
}

function Comps({ c }) {
  const ask = c.listing?.asking_rent, comps = [...(c.comparables || [])].sort((a, b) => (a.rent ?? 0) - (b.rent ?? 0));
  if (!comps.length) return <p className="empty">No similar units came back for this address.</p>;
  const cheaper = comps.filter(k => k.rent != null && ask != null && k.rent < ask).length;
  return (
    <>
      <p className="intro">{comps.length} similar units nearby. {ask != null && <><b>{cheaper} of them rent for less</b> than the {dollars(ask)} asked here.</>}</p>
      <table>
        <thead><tr><th>Address</th><th>Unit</th><th className="num">Distance</th><th className="num">Their rent</th><th>Compared with this one</th></tr></thead>
        <tbody>
          {comps.map((k, i) => {
            const d = ask != null && k.rent != null ? k.rent - ask : null;
            return (
              <tr key={i}>
                <td>{k.address}</td><td>{bedsLabel(k.bedrooms)}{k.sqft ? `, ${k.sqft.toLocaleString()} sq ft` : ""}</td>
                <td className="num">{k.miles != null ? k.miles + " mi" : "—"}</td><td className="num"><b>{dollars(k.rent)}</b></td>
                <td className={d < 0 ? "cheaper" : ""}>{d == null ? "" : d === 0 ? "the same rent" : d < 0 ? `${dollars(-d)} a month cheaper` : `${dollars(d)} a month more`}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </>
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

export default function Results({ data, job, body, live }) {
  const c = data.caseFile;
  if (!c || !c.found) {
    return (
      <section className="results">
        <Head>The verdict</Head>
        {job.answer && <Prose text={job.answer} />}
        <p className="empty">No case file for this address yet: the team bought no lookups.</p>
      </section>
    );
  }
  const web = c.web || [];
  return (
    <section className="results">
      {!live && <p className="sample-note"><b>Sample replay.</b> Everything below is the recorded run for {SAMPLE.address?.split(",")[0]} at {dollars(SAMPLE.rent)}, whatever was typed in the form.</p>}
      <Head>The verdict</Head>
      <Verdict c={c} job={job} body={body} />

      <Head by="Source: RentCast">Similar units nearby</Head>
      <Comps c={c} />

      <div className="cols">
        <div><Head by="Source: SF 311 open data">Bed bug complaints</Head><Complaints b={c.bed_bug_complaints} /></div>
        <div>
          <Head by="Source: Exa">On the web</Head>
          {web.length === 0 ? <p className="empty">Nothing found on the web.</p> : (
            <ul className="web">
              {web.map((w, i) => {
                const text = String(w.excerpt || "").replace(/[#*\n]+/g, " ").replace(/\s+/g, " ").trim();
                return <li key={i}><a href={safeUrl(w.url)} target="_blank" rel="noopener noreferrer">{w.title || w.url}</a><p>{text.slice(0, 190)}{text.length > 190 ? "…" : ""}</p></li>;
              })}
            </ul>
          )}
        </div>
      </div>
    </section>
  );
}
