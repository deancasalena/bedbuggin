import { useEffect, useRef, useState } from "react";
import { TOOLS, isDown, isOver } from "./util";

// A floor plan seen from above. The agent is the big bug on the bed; each lookup
// it makes is one errand: a small bug walks out to the source and carries a slip back.
const HOME = { x: 550, y: 160 };
const DEST = {
  rentcast: { x: 140, y: 92, label: "RentCast", sub: "property record · rent estimate", path: "M550,160 C440,90 300,70 186,88" },
  sf311: { x: 960, y: 92, label: "SF 311", sub: "bed bug complaints", path: "M550,160 C660,90 800,70 914,88" },
  exa: { x: 830, y: 272, label: "Exa", sub: "web search", path: "M550,160 C630,230 720,268 784,270" },
  relate: { x: 270, y: 272, label: "Relate", sub: "case-file graph", path: "M550,160 C470,230 380,268 316,270" },
  ledger: { x: 550, y: 322, label: "Purchase ledger", sub: "Diagrid state store", path: "M550,160 C562,215 540,255 550,286" },
};
const IDLE = { mode: "hidden", carrying: false, active: null, marks: {}, ledger: 0, dark: false, stamp: null, corpse: null, reused: false };

export function Defs() {
  return (
    <defs>
      <pattern id="hatch" width="2.6" height="2.6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
        <line x1="0" y1="0" x2="0" y2="2.6" stroke="var(--ink)" style={{ strokeWidth: 0.55 }} />
      </pattern>
      <pattern id="hatch-fine" width=".8" height=".8" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
        <line x1="0" y1="0" x2="0" y2=".8" stroke="var(--ink)" style={{ strokeWidth: 0.16 }} />
      </pattern>
      <pattern id="cross" width="4" height="4" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
        <path d="M0,0 V4 M0,0 H4" stroke="var(--ink)" style={{ strokeWidth: 0.7 }} fill="none" />
      </pattern>
    </defs>
  );
}

// Drawn pointing along +x so it can be rotated to follow a path.
export function Bug({ walking, carrying, dead, fine }) {
  return (
    <g className={`bug${walking ? " walking" : ""}${dead ? " dead" : ""}`}>
      <g className="legs a">
        <path d="M6,-4 L10,-10 L15,-11" /><path d="M2,5 L1,12 L-3,15" /><path d="M-3,-5 L-9,-12 L-15,-13" />
      </g>
      <g className="legs b">
        <path d="M6,4 L10,10 L15,11" /><path d="M2,-5 L1,-12 L-3,-15" /><path d="M-3,5 L-9,12 L-15,13" />
      </g>
      <path className="feeler" d="M14,-1.5 Q18,-5 21,-9" /><path className="feeler" d="M14,1.5 Q18,5 21,9" />
      <ellipse className="shell" cx="-5" cy="0" rx="10" ry="7.5" />
      <ellipse className="shade" cx="-5" cy="0" rx="10" ry="7.5" fill={`url(#${fine ? "hatch-fine" : "hatch"})`} />
      <path className="seg" d="M-10,-6.3 Q-8,0 -10,6.3 M-5,-7.5 Q-3,0 -5,7.5 M0,-6.5 Q2,0 0,6.5" />
      <ellipse className="shell" cx="7" cy="0" rx="3.6" ry="5" />
      <ellipse className="head" cx="12" cy="0" rx="2.6" ry="3" />
      {carrying && (
        <g transform="rotate(-8)">
          <rect className="slip" x="-11" y="-4.5" width="10" height="9" />
          <path className="slipline" d="M-9,-2 H-3 M-9,0 H-3 M-9,2 H-5" />
        </g>
      )}
    </g>
  );
}

const ICONS = {
  rentcast: (
    <g>
      <path d="M16,-22 L25,-16 V24 H16 Z" fill="url(#hatch)" />
      <rect x="-22" y="-22" width="38" height="46" className="fillpaper" />
      {[-14, 2].map(x => [-13, -1].map(y => <rect key={x + "," + y} x={x} y={y} width="7" height="7" />))}
      <rect x="-6" y="13" width="7" height="11" fill="var(--ink)" />
    </g>
  ),
  sf311: (
    <g>
      <path d="M0,-8 H12 Q11,-27 0,-31 Z" fill="url(#hatch)" stroke="none" />
      <path d="M-12,-8 Q-11,-27 0,-31 Q11,-27 12,-8 Z" className="fillnone" />
      <path d="M0,-31 V-38 H6 V-35 H0" />
      <rect x="-28" y="-1" width="56" height="25" className="fillpaper" />
      <path d="M-14,-8 H14 M-17,5 V24 M-6,5 V24 M6,5 V24 M17,5 V24" />
    </g>
  ),
  exa: (
    <g>
      <circle cx="-4" cy="-4" r="20" className="fillpaper" />
      <path d="M-4,-24 A20,20 0 0 1 -4,16 A9,20 0 0 0 -4,-24" fill="url(#hatch)" stroke="none" />
      <path d="M-24,-4 H16" />
      <ellipse cx="-4" cy="-4" rx="9" ry="20" className="fillnone" />
      <path d="M10.5,10.5 L26,26" style={{ strokeWidth: 4 }} />
    </g>
  ),
  relate: (
    <g>
      <path d="M0,0 L-21,-15 M0,0 L18,-19 M0,0 L24,9 M0,0 L-13,21" />
      <circle cx="0" cy="0" r="6" fill="var(--ink)" />
      {[[-21, -15], [18, -19], [24, 9], [-13, 21]].map(([x, y], i) => <circle key={i} cx={x} cy={y} r="4.5" className="fillpaper" />)}
    </g>
  ),
  ledger: (
    <g>
      <path d="M0,-12 Q12,-19 25,-13 V15 Q12,9 0,15 Z" fill="url(#hatch)" />
      <path d="M0,-12 Q-12,-19 -25,-13 V15 Q-12,9 0,15 Z" className="fillpaper" />
      <path d="M0,-12 Q12,-19 25,-13 V15 Q12,9 0,15 Z" className="fillnone" />
      <path d="M-20,-6 Q-11,-10 -5,-6 M-20,2 Q-11,-2 -5,2" />
    </g>
  ),
};

function Stop({ id, mark, active, note }) {
  const d = DEST[id], r = id === "ledger" ? 32 : 40;
  return (
    <g className={`stop${active ? " active" : ""}`} transform={`translate(${d.x},${d.y})`}>
      <circle r={r} className="ring" />
      <g className="icon" transform={`scale(${id === "ledger" ? 0.74 : 0.9})`}>{ICONS[id]}</g>
      {mark > 0 && (
        <g className="mark" transform={`translate(${r * 0.72},${-r * 0.72})`}>
          <g className="pop" key={mark}>
            <circle r="9" />
            {id === "ledger" ? <text y="3.6">{mark}</text> : mark > 1 ? <text y="3.6">×{mark}</text> : <path d="M-4.5,0 L-1.2,3.6 L5,-3.6" />}
          </g>
        </g>
      )}
      <text className="lab" y={r + 17}>{d.label}</text>
      <text className="sub" y={r + 31}>{note || d.sub}</text>
    </g>
  );
}

export default function Scene({ job, crashN, onSettled }) {
  const jobRef = useRef(job), crashRef = useRef(crashN), settledRef = useRef(onSettled);
  jobRef.current = job; crashRef.current = crashN; settledRef.current = onSettled;
  const paths = useRef({}), bug = useRef(null), pos = useRef({ ...HOME, ang: -90 });
  const [s, setS] = useState(IDLE);

  useEffect(() => {
    setS(IDLE);
    if (!job?.id) return;
    let cancelled = false;
    const patch = p => { if (!cancelled) setS(o => ({ ...o, ...(typeof p === "function" ? p(o) : p) })); };
    const wait = ms => new Promise(r => setTimeout(r, ms));
    const tools = () => (jobRef.current?.run?.steps || []).filter(x => x.kind === "tool");
    const crawl = (key, from, to, ms) => new Promise(res => {
      const p = paths.current[key], g = bug.current;
      if (!p || !g) return res();
      const L = p.getTotalLength(), t0 = performance.now(), dir = to > from ? 1 : -1;
      let finished = false;
      const end = () => { if (!finished) { finished = true; res(); } };
      setTimeout(end, ms + 400);  // a hidden tab gets no animation frames: never wait on them alone
      const tick = now => {
        if (cancelled || finished) return end();
        const k = Math.min(1, (now - t0) / ms), e = k < 0.5 ? 2 * k * k : 1 - Math.pow(-2 * k + 2, 2) / 2;
        const at = (from + (to - from) * e) * L, a = p.getPointAtLength(at), b = p.getPointAtLength(Math.max(0, Math.min(L, at + dir * 3)));
        const ang = Math.hypot(b.x - a.x, b.y - a.y) > 0.01 ? (Math.atan2(b.y - a.y, b.x - a.x) * 180) / Math.PI : pos.current.ang;
        pos.current = { x: a.x, y: a.y, ang };
        g.setAttribute("transform", `translate(${a.x.toFixed(1)},${a.y.toFixed(1)}) rotate(${ang.toFixed(1)})`);
        k < 1 ? requestAnimationFrame(tick) : end();
      };
      requestAnimationFrame(tick);
    });

    (async () => {
      for (let i = 0; !cancelled; i++) {
        while (!cancelled && !tools()[i]) {
          if (isOver(jobRef.current)) { patch({ mode: "hidden", active: null }); settledRef.current?.(); return; }
          await wait(150);
        }
        if (cancelled) return;
        const key = TOOLS[tools()[i].tool]?.dest || "relate";
        patch({ mode: "walk", carrying: false, active: key });
        await crawl(key, 0, 1, 1000);
        patch({ mode: "wait" });
        await wait(350);
        while (!cancelled) {  // stand at the source until the step reports back, or the process dies
          const cur = tools()[i];
          if (cur.state !== "running" || (isDown(jobRef.current) && cur.n === crashRef.current)) break;
          await wait(150);
        }
        if (cancelled) return;
        patch(o => ({ ledger: o.ledger + 1 }));  // every lookup is written to the ledger before the step reports
        if (tools()[i].n === crashRef.current) {
          patch({ mode: "walk", carrying: true });
          await crawl(key, 1, 0.62, 520);
          patch({ mode: "hidden", corpse: { ...pos.current }, dark: true, stamp: "died" });
          await wait(1600);
          while (!cancelled && tools()[i]?.state === "running" && !isOver(jobRef.current)) await wait(200);
          if (cancelled) return;
          // The new process re-runs the step, finds its purchase in the ledger, and pays nothing.
          patch({ dark: false, stamp: "restarted", mode: "walk", carrying: false, active: "ledger" });
          await crawl("ledger", 0, 1, 900);
          patch({ mode: "wait", reused: true });
          await wait(1000);
          patch({ mode: "walk", carrying: true });
          await crawl("ledger", 1, 0, 900);
          patch({ stamp: null });
        } else {
          patch({ mode: "walk", carrying: true });
          await crawl(key, 1, 0, 1000);
        }
        patch(o => ({ mode: "hidden", active: null, marks: { ...o.marks, [key]: (o.marks[key] || 0) + 1 } }));
        await wait(250);
      }
    })();
    return () => { cancelled = true; };
  }, [job?.id]);

  const steps = job?.run?.steps || [], last = steps[steps.length - 1];
  const thinking = job && !isOver(job) && !isDown(job) && s.mode === "hidden" && (!last || last.kind === "model");

  return (
    <svg className={`scene${job && !isOver(job) ? " busy" : ""}`} viewBox="0 0 1100 392" role="img"
      aria-label="A floor plan with a large bug on a bed. Small bugs walk out to RentCast, SF 311, Exa and the case-file graph and carry their findings back.">
      <Defs />
      {Object.entries(DEST).map(([k, d]) => (
        <path key={k} ref={el => (paths.current[k] = el)} d={d.path} className={`trail${s.active === k ? " active" : ""}`} />
      ))}

      {/* the apartment */}
      <g className="room" transform="translate(190,-72)">
        <rect x="260" y="132" width="200" height="200" className="wall fillpaper" />
        <path d="M330,132 H390" className="gap" /><path d="M330,132 H390" className="pane" />
        <path d="M410,332 H446" className="gap" /><path d="M410,332 A36,36 0 0 1 446,296 V332" className="pane" />
        <rect x="318" y="160" width="84" height="142" rx="3" className="fillpaper" />
        <path d="M318,210 H402" />
        <rect x="329" y="168" width="62" height="27" rx="9" className="fillpaper" />
        <rect x="313" y="153" width="94" height="8" rx="4" fill="url(#hatch)" />
      </g>

      <g ref={bug} className="runner" transform={`translate(${HOME.x},${HOME.y}) rotate(-90)`} style={{ display: s.mode === "hidden" ? "none" : null }}>
        <Bug walking={s.mode === "walk"} carrying={s.carrying} />
      </g>
      {s.corpse && (
        <g className="corpse" transform={`translate(${s.corpse.x},${s.corpse.y}) rotate(${s.corpse.ang + 160})`}>
          <Bug dead carrying /><path className="cross" d="M-9,-9 L9,9 M9,-9 L-9,9" />
        </g>
      )}

      <g className={`agent${s.dark ? " down" : ""}${thinking ? " thinking" : ""}`} transform={`translate(${HOME.x},${HOME.y + 6}) rotate(-90) scale(3.5)`}>
        <Bug fine dead={s.dark} />
      </g>
      {thinking && <g className="dots">{[0, 1, 2].map(i => <circle key={i} cx={542 + i * 8} cy="46" r="1.8" style={{ animationDelay: i * 0.2 + "s" }} />)}</g>}

      <g transform="translate(190,-72)">
        <rect x="260" y="132" width="200" height="200" fill="url(#cross)" className={`blackout${s.dark ? " on" : ""}`} />
        {s.stamp && (
          <g className={`seal ${s.stamp}`} transform="translate(360,232) rotate(-9)">
            <g className="pop" key={s.stamp}>
              <rect x="-96" y="-19" width="192" height="38" rx="3" />
              <text y="7">{s.stamp === "died" ? "PROCESS DIED" : "RESTARTED"}</text>
            </g>
          </g>
        )}
        <text className="lab" x="360" y="352">The agent</text>
      </g>

      {["rentcast", "sf311", "exa", "relate"].map(k => <Stop key={k} id={k} mark={s.marks[k] || 0} active={s.active === k} />)}
      <Stop id="ledger" mark={s.ledger} active={s.active === "ledger"} note={s.reused ? "receipt found · $0 paid again" : null} />
    </svg>
  );
}
