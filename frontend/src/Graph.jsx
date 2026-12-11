import { useMemo, useState } from "react";
import { short } from "./util";

// One ink, so node types are told apart by shape and shading, not colour.
const GLYPH = {
  Listing: r => <circle r={r + 7} fill="var(--ink)" />,
  Purchase: r => <><circle r={r + 3} fill="var(--paper)" /><circle r={r - 1} fill="var(--ink)" stroke="none" /></>,
  Comparable: r => <circle r={r} fill="var(--paper)" />,
  Complaint: r => <><circle r={r} fill="var(--paper)" /><circle r={r} fill="url(#cross)" /></>,
  WebPage: r => <rect x={-r} y={-r} width={2 * r} height={2 * r} fill="var(--paper)" />,
  Owner: r => <path d={`M0,${-r - 2} L${r + 2},${r} L${-r - 2},${r} Z`} fill="url(#hatch)" />,
  RentEstimate: r => <path d={`M0,${-r - 2} L${r + 2},0 L0,${r + 2} L${-r - 2},0 Z`} fill="var(--paper)" />,
};
const glyph = type => (GLYPH[type] || GLYPH.Comparable)(5.5);
const R1 = 92, R2 = 190;

function layout(graph) {
  const nodes = graph.nodes || [], byId = new Map(nodes.map(n => [n.id, n]));
  const edges = (graph.edges || []).filter(e => byId.has(e.from) && byId.has(e.to) && e.from !== e.to);
  const hub = nodes.find(n => n.type === "Listing") || nodes[0];
  const pos = new Map();
  if (!hub) return { nodes, edges, hub, pos };
  const purchases = nodes.filter(n => n.type === "Purchase"), facts = nodes.filter(n => n !== hub && n.type !== "Purchase");
  const boughtIn = new Map(edges.filter(e => e.type === "BOUGHT_IN").map(e => [e.from, e.to]));
  const groups = purchases.map(p => ({ p, items: facts.filter(f => boughtIn.get(f.id) === p.id) }));
  const loose = facts.filter(f => !boughtIn.has(f.id));
  if (loose.length) groups.push({ p: null, items: loose });
  // Each purchase sits on an inner ring; the facts it paid for fan out behind it.
  const total = groups.reduce((s, g) => s + g.items.length + 1.5, 0);
  pos.set(hub.id, { x: 0, y: 0, a: 0 });
  let a = -Math.PI / 2;
  for (const g of groups) {
    const span = (2 * Math.PI * (g.items.length + 1.5)) / total;
    if (g.p) pos.set(g.p.id, { x: R1 * Math.cos(a + span / 2), y: R1 * Math.sin(a + span / 2), a: a + span / 2 });
    g.items.forEach((f, i) => { const t = a + (span * (i + 1)) / (g.items.length + 1); pos.set(f.id, { x: R2 * Math.cos(t), y: R2 * Math.sin(t), a: t }); });
    a += span;
  }
  return { nodes, edges, hub, pos };
}

export default function Graph({ graph }) {
  const { nodes, edges, hub, pos } = useMemo(() => layout(graph), [graph]);
  const [sel, setSel] = useState(null);
  if (!hub) return <p className="empty">The graph is empty.</p>;
  const picked = nodes.find(n => n.id === sel);
  const near = new Set(picked ? [picked.id] : []);
  if (picked) edges.forEach(e => { if (e.from === picked.id || e.to === picked.id) { near.add(e.from); near.add(e.to); } });
  const counts = {}; nodes.forEach(n => (counts[n.type] = (counts[n.type] || 0) + 1));
  const rels = {}; if (picked) edges.forEach(e => { if (e.from === picked.id || e.to === picked.id) rels[e.type] = (rels[e.type] || 0) + 1; });
  const props = picked ? Object.entries(picked.props || {}).filter(([, v]) => v != null && v !== "" && typeof v !== "object") : [];

  return (
    <div className="graphwrap">
      <svg className="graph" viewBox="-325 -325 650 650" role="group" aria-label="The case file as a graph" onClick={e => { if (!e.target.closest(".node")) setSel(null); }}>
        {edges.map((e, i) => {
          const p = pos.get(e.from), q = pos.get(e.to), on = picked && (e.from === picked.id || e.to === picked.id);
          const tree = e.type === "PAID_FOR" || e.type === "BOUGHT_IN";
          if (!tree && !on) return null;
          return <line key={i} className={`${e.type}${picked ? (on ? " hl" : " dim") : ""}`} x1={p.x} y1={p.y} x2={q.x} y2={q.y} />;
        })}
        {nodes.map(n => {
          const p = pos.get(n.id), isHub = n === hub;
          const deg = (p.a * 180) / Math.PI, flip = Math.cos(p.a) < 0;
          return (
            <g key={n.id} className={`node${n.id === sel ? " sel" : ""}${picked && !near.has(n.id) ? " dim" : ""}`} tabIndex={0} role="button" aria-label={`${n.type}: ${n.label}`}
              onClick={() => setSel(n.id)} onKeyDown={e => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); setSel(n.id); } }}>
              <g transform={`translate(${p.x},${p.y})`}>{glyph(n.type)}</g>
              {isHub ? <text className="halo" textAnchor="middle" y="30">{short(n.label.split(",")[0], 26)}</text>
                : n.type === "Purchase" ? <text className="halo" textAnchor="middle" x={p.x} y={p.y + 22}>{short(n.label, 24)}</text>
                : <text transform={`rotate(${flip ? deg + 180 : deg}) translate(${flip ? -(R2 + 12) : R2 + 12},0)`} textAnchor={flip ? "end" : "start"} dy="0.32em">{short(n.label, 24)}</text>}
            </g>
          );
        })}
      </svg>
      <div className="ginfo">
        <p className="glegend">
          {Object.entries(counts).map(([t, n]) => (
            <span key={t}><svg viewBox="-12 -12 24 24" width="18" height="18"><g className="keyglyph">{(GLYPH[t] || GLYPH.Comparable)(t === "Listing" ? 0 : 5.5)}</g></svg>{t} × {n}</span>
          ))}
        </p>
        <p className="gnote">{nodes.length} nodes, {edges.length} relationships. Each fact hangs off the purchase that paid for it; select one to see its other links.</p>
        {!picked ? <p className="empty">Select a node to see what it holds and which purchase paid for it.</p> : (
          <>
            <h3>{picked.label}</h3>
            <dl>
              <dt>type</dt><dd>{picked.type}</dd>
              {props.map(([k, v]) => <div key={k} style={{ display: "contents" }}><dt>{k}</dt><dd>{/^https?:\/\//.test(v) ? <a href={v} target="_blank" rel="noopener noreferrer">{short(v, 60)}</a> : short(v, 220)}</dd></div>)}
              <dt>relationships</dt><dd>{Object.entries(rels).map(([t, k]) => `${t} × ${k}`).join(", ") || "none"}</dd>
            </dl>
          </>
        )}
      </div>
    </div>
  );
}
