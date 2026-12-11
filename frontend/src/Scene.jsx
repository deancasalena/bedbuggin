import { useEffect, useRef, useState } from "react";
import { AGENTS, TOOLS, agentOf, isDown, isOver } from "./util";

// A floor plan seen from above: the apartment, with its big bug on the bed. The three agents
// (Records, Street, Judge) are the small bugs on the floor. Each lookup is one errand: the agent
// walks out to the source and carries a slip back. Every agent runs its own errands, so when
// two agents have steps open at once, two bugs are out at once.
const HOME = { x: 360, y: 232 };
const DEST = {
  rentcast: { x: 112, y: 96, label: "RentCast", sub: "property record · rent estimate", path: "M360,232 C300,150 236,98 162,98" },
  sf311: { x: 608, y: 96, label: "SF 311", sub: "bed bug complaints", path: "M360,232 C420,150 484,98 558,98" },
  exa: { x: 608, y: 404, label: "Exa", sub: "web search", path: "M360,232 C440,300 500,398 558,402" },
  relate: { x: 112, y: 404, label: "Relate", sub: "case-file graph", path: "M360,232 C280,300 220,398 162,402" },
  ledger: { x: 360, y: 470, label: "Purchase ledger", sub: "Diagrid state store", path: "M360,232 C374,300 346,372 360,426" },
};
const SPOT = { Records: { x: 289, y: 206 }, Judge: { x: 289, y: 291 }, Street: { x: 431, y: 240 } };  // where each agent waits
const IDLE = { agents: {}, trails: {}, finished: [], marks: {}, ledger: 0, dark: false, stamp: null, corpse: null, reused: false };

export function Defs() {
  return (
    <defs>
      <pattern id="hatch" width="2.6" height="2.6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
        <line x1="0" y1="0" x2="0" y2="2.6" stroke="var(--ink)" style={{ strokeWidth: 0.55 }} />
      </pattern>
      <pattern id="hatch-fine" width=".8" height=".8" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
        <line x1="0" y1="0" x2="0" y2=".8" stroke="var(--ink)" style={{ strokeWidth: 0.16 }} />
      </pattern>
      <pattern id="hatch-wide" width="5" height="5" patternUnits="userSpaceOnUse" patternTransform="rotate(-45)">
        <line x1="0" y1="0" x2="0" y2="5" stroke="var(--ink)" style={{ strokeWidth: 0.5 }} />
      </pattern>
      <pattern id="cross" width="4" height="4" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
        <path d="M0,0 V4 M0,0 H4" stroke="var(--ink)" style={{ strokeWidth: 0.7 }} fill="none" />
      </pattern>
      <pattern id="boards" width="64" height="13" patternUnits="userSpaceOnUse">
        <path d="M0,.5 H64 M20,.5 V13 M52,6.5 V13" stroke="var(--ink)" style={{ strokeWidth: 0.35 }} fill="none" opacity=".55" />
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
      <path d="M18,-22 L27,-16 V24 H18 Z" fill="url(#hatch)" />
      <rect x="-22" y="-22" width="40" height="46" className="fillpaper" />
      <path d="M-25,-22 H21 M-22,-17 H18" />
      {[-15, -5, 5].map(x => [-12, -2, 8].map(y => <rect key={x + "," + y} x={x} y={y} width="6" height="6.5" />))}
      <rect x="-5" y="15" width="6" height="9" fill="var(--ink)" />
    </g>
  ),
  sf311: (
    <g>
      <path d="M0,-8 Q13,-9 12,-8 Q11,-27 0,-31 Z" fill="url(#hatch)" stroke="none" />
      <path d="M-12,-8 Q-11,-27 0,-31 Q11,-27 12,-8" className="fillnone" />
      <path d="M0,-31 V-38 M0,-38 H6 V-35 H0" />
      <rect x="-14" y="-8" width="28" height="9" className="fillpaper" />
      <path d="M-30,6 H30 L24,1 H-24 Z" className="fillpaper" />
      <rect x="-28" y="6" width="56" height="18" className="fillpaper" />
      <path d="M-22,6 V24 M-15,6 V24 M-8,6 V24 M8,6 V24 M15,6 V24 M22,6 V24 M-31,24 H31" />
      <rect x="-3" y="13" width="6" height="11" fill="var(--ink)" />
    </g>
  ),
  exa: (
    <g>
      <circle cx="-4" cy="-4" r="20" className="fillpaper" />
      <path d="M-4,-24 A20,20 0 0 1 -4,16 A9,20 0 0 0 -4,-24" fill="url(#hatch)" stroke="none" />
      <path d="M-24,-4 H16 M-21,-14 H13 M-21,6 H13" />
      <ellipse cx="-4" cy="-4" rx="9" ry="20" className="fillnone" />
      <path d="M10.5,10.5 L26,26" style={{ strokeWidth: 4 }} />
    </g>
  ),
  relate: (
    <g>
      <path d="M0,0 L-21,-15 M0,0 L18,-19 M0,0 L24,9 M0,0 L-13,21 M0,0 L-27,7 M18,-19 L24,9 M-21,-15 L-27,7" />
      <circle cx="0" cy="0" r="6" fill="var(--ink)" />
      {[[-21, -15], [18, -19], [24, 9], [-13, 21], [-27, 7]].map(([x, y], i) => (
        <circle key={i} cx={x} cy={y} r="4.2" fill={i % 2 ? "url(#hatch)" : "var(--paper)"} />
      ))}
    </g>
  ),
  ledger: (
    <g>
      <path d="M0,-12 Q12,-19 25,-13 V15 Q12,9 0,15 Z" fill="url(#hatch-wide)" />
      <path d="M0,-12 Q-12,-19 -25,-13 V15 Q-12,9 0,15 Z" className="fillpaper" />
      <path d="M0,-12 Q12,-19 25,-13 V15 Q12,9 0,15 Z" className="fillnone" />
      <path d="M-20,-8 Q-11,-12 -5,-8 M-20,-3 Q-11,-7 -5,-3 M-20,2 Q-11,-2 -5,2 M-20,7 Q-11,3 -5,7" />
    </g>
  ),
};

function Stop({ id, mark, active, note }) {
  const d = DEST[id], r = id === "ledger" ? 38 : 44;
  return (
    <g className={`stop${active ? " active" : ""}`} transform={`translate(${d.x},${d.y})`}>
      <circle r={r} className="ring" />
      <circle r={r - 4} className="ring thin" />
      <g className="icon" transform={id === "ledger" ? "scale(.85)" : undefined}>{ICONS[id]}</g>
      {mark > 0 && (
        <g className="mark" transform={`translate(${r * 0.72},${-r * 0.72})`}>
          <g className="pop" key={mark}>
            <circle r="10" />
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
  const paths = useRef({}), bugs = useRef({}), tags = useRef({}), pos = useRef({});
  const [s, setS] = useState(IDLE);

  useEffect(() => {
    let cancelled = false;
    const patch = p => { if (!cancelled) setS(o => ({ ...o, ...(typeof p === "function" ? p(o) : p) })); };
    const setAgent = (name, a) => patch(o => ({ agents: { ...o.agents, [name]: { ...o.agents[name], ...a } } }));
    const trail = (key, by) => patch(o => ({ trails: { ...o.trails, [key]: (o.trails[key] || 0) + by } }));
    const wait = ms => new Promise(r => setTimeout(r, ms));
    const tools = () => (jobRef.current?.run?.steps || []).filter(x => x.kind === "tool");
    const place = (name, x, y, ang) => {
      pos.current[name] = { x, y, ang };
      bugs.current[name]?.setAttribute("transform", `translate(${x.toFixed(1)},${y.toFixed(1)}) rotate(${ang.toFixed(1)})`);
      tags.current[name]?.setAttribute("transform", `translate(${x.toFixed(1)},${(y - 22).toFixed(1)})`);
    };
    // Move one agent's bug for `ms`, asking `at(k)` where it is for k from 0 to 1.
    const move = (name, ms, at) => new Promise(res => {
      const t0 = performance.now();
      let finished = false;
      const end = () => { if (!finished) { finished = true; const p = at(1); place(name, p.x, p.y, p.ang ?? pos.current[name].ang); res(); } };
      setTimeout(end, ms + 400);  // a hidden tab gets no animation frames: never wait on them alone
      const tick = now => {
        if (cancelled || finished) return end();
        const k = Math.min(1, (now - t0) / ms), e = k < 0.5 ? 2 * k * k : 1 - Math.pow(-2 * k + 2, 2) / 2;
        const p = at(e);
        place(name, p.x, p.y, p.ang ?? pos.current[name].ang);
        k < 1 ? requestAnimationFrame(tick) : end();
      };
      requestAnimationFrame(tick);
    });
    const hop = (name, a, b, ms) => {
      const ang = (Math.atan2(b.y - a.y, b.x - a.x) * 180) / Math.PI;
      return move(name, ms, k => ({ x: a.x + (b.x - a.x) * k, y: a.y + (b.y - a.y) * k, ang }));
    };
    const crawl = (name, key, from, to, ms) => {
      const p = paths.current[key];
      if (!p) return Promise.resolve();
      const L = p.getTotalLength(), dir = to > from ? 1 : -1;
      return move(name, ms, k => {
        const d = (from + (to - from) * k) * L, a = p.getPointAtLength(d), b = p.getPointAtLength(Math.max(0, Math.min(L, d + dir * 3)));
        return { x: a.x, y: a.y, ang: Math.hypot(b.x - a.x, b.y - a.y) > 0.01 ? (Math.atan2(b.y - a.y, b.x - a.x) * 180) / Math.PI : undefined };
      });
    };
    const park = name => place(name, SPOT[name].x, SPOT[name].y, -90);

    setS(IDLE);
    AGENTS.forEach(park);
    if (!job?.id) return;

    // One loop per agent, over that agent's own tool steps. The loops run side by side.
    const runAgent = async name => {
      const mine = () => tools().filter(x => (agentOf(x) || "Judge") === name);
      const handedOff = () => isOver(jobRef.current) || jobRef.current?.run?.agents?.find(a => a.name === name)?.status === "completed";
      for (let i = 0; !cancelled; i++) {
        while (!cancelled && !mine()[i]) {
          if (handedOff()) { if (i > 0 || isOver(jobRef.current)) patch(o => ({ finished: [...o.finished, name] })); return; }
          await wait(150);
        }
        if (cancelled) return;
        const key = TOOLS[mine()[i].tool]?.dest || "relate";
        setAgent(name, { mode: "walk", carrying: false });
        trail(key, 1);
        await hop(name, SPOT[name], HOME, 280);
        await crawl(name, key, 0, 1, 1000);
        setAgent(name, { mode: "wait" });
        await wait(350);
        while (!cancelled) {  // stand at the source until the step reports back, or the process dies
          const cur = mine()[i];
          if (cur.state !== "running" || (isDown(jobRef.current) && cur.n === crashRef.current)) break;
          await wait(150);
        }
        if (cancelled) return;
        patch(o => ({ ledger: o.ledger + 1 }));  // every lookup is written to the ledger before the step reports
        if (mine()[i].n === crashRef.current) {
          setAgent(name, { mode: "walk", carrying: true });
          await crawl(name, key, 1, 0.62, 520);
          patch({ corpse: { ...pos.current[name] }, dark: true, stamp: "died" });
          setAgent(name, { mode: "gone" });
          trail(key, -1);
          await wait(1600);
          while (!cancelled && mine()[i]?.state === "running" && !isOver(jobRef.current)) await wait(200);
          if (cancelled) return;
          // The new process re-runs the step, finds its purchase in the ledger, and pays nothing.
          park(name);
          patch({ dark: false, stamp: "restarted" });
          setAgent(name, { mode: "walk", carrying: false });
          trail("ledger", 1);
          await hop(name, SPOT[name], HOME, 280);
          await crawl(name, "ledger", 0, 1, 900);
          setAgent(name, { mode: "wait" });
          patch({ reused: true });
          await wait(1000);
          setAgent(name, { mode: "walk", carrying: true });
          await crawl(name, "ledger", 1, 0, 900);
          trail("ledger", -1);
          patch({ stamp: null });
        } else {
          setAgent(name, { mode: "walk", carrying: true });
          await crawl(name, key, 1, 0, 1000);
          trail(key, -1);
        }
        await hop(name, HOME, SPOT[name], 280);
        park(name);
        setAgent(name, { mode: "idle", carrying: false });
        patch(o => ({ marks: { ...o.marks, [key]: (o.marks[key] || 0) + 1 } }));
        await wait(250);
      }
    };
    Promise.all(AGENTS.map(runAgent)).then(() => { if (!cancelled) settledRef.current?.(); });
    return () => { cancelled = true; };
  }, [job?.id]);

  const steps = job?.run?.steps || [], last = steps[steps.length - 1];
  const live = job && !isOver(job) && !isDown(job);
  const out = AGENTS.some(n => s.agents[n] && s.agents[n].mode !== "idle");
  const thinking = live && !out && (!last || last.kind === "model");
  const busyAgent = live ? job.run?.agents?.find(a => a.status === "running")?.name || agentOf(last) : null;

  return (
    <svg className={`scene${job && !isOver(job) ? " busy" : ""}`} viewBox="0 0 720 548" role="img"
      aria-label="A floor plan of an apartment with a large bug on the bed. Three small bugs, the agents Records, Street and Judge, walk out to RentCast, SF 311, Exa and the case-file graph and carry their findings back.">
      <Defs />
      {Object.entries(DEST).map(([k, d]) => (
        <path key={k} ref={el => (paths.current[k] = el)} d={d.path} className={`trail${s.trails[k] > 0 ? " active" : ""}`} />
      ))}

      {/* the apartment */}
      <g className="room">
        <rect x="260" y="132" width="200" height="200" fill="url(#boards)" className="wall" />
        <rect x="265" y="137" width="190" height="190" className="wall thin" />
        <path d="M328,132 H392" className="gap" /><path d="M328,129.5 H392 M328,132 H392 M328,134.5 H392" className="pane" />
        <path d="M410,332 H446" className="gap" /><path d="M410,332 A36,36 0 0 1 446,296 V332" className="pane" />
        <rect x="412" y="150" width="30" height="30" className="fillpaper" /><circle cx="427" cy="165" r="7" fill="url(#hatch)" /><circle cx="427" cy="165" r="2" />
        <rect x="318" y="160" width="84" height="142" rx="3" className="fillpaper" />
        <rect x="318" y="208" width="84" height="94" fill="url(#hatch-wide)" />
        <rect x="318" y="208" width="84" height="9" className="fillpaper" />
        <rect x="329" y="168" width="62" height="27" rx="9" className="fillpaper" />
        <rect x="313" y="153" width="94" height="8" rx="4" fill="url(#hatch)" />
        <rect x="313" y="301" width="94" height="6" rx="3" className="fillpaper" />
        {[[313, 157], [407, 157], [313, 304], [407, 304]].map(([x, y]) => <circle key={x + "," + y} cx={x} cy={y} r="3.6" className="fillpaper" />)}
      </g>

      {/* the three agents */}
      {AGENTS.map(name => {
        const a = s.agents[name] || { mode: "idle" };
        const mulling = busyAgent === name && a.mode === "idle" && !s.dark;
        return (
          <g key={name} ref={el => (bugs.current[name] = el)} transform={`translate(${SPOT[name].x},${SPOT[name].y}) rotate(-90)`}
            className={`runner${s.dark ? " agent down" : ""}${mulling ? " mulling" : ""}`} style={{ display: a.mode === "gone" ? "none" : null }}>
            <Bug walking={a.mode === "walk"} carrying={a.carrying} dead={s.dark} />
          </g>
        );
      })}
      {s.corpse && (
        <g className="corpse" transform={`translate(${s.corpse.x},${s.corpse.y}) rotate(${s.corpse.ang + 160})`}>
          <Bug dead carrying /><path className="cross" d="M-9,-9 L9,9 M9,-9 L-9,9" />
        </g>
      )}

      <g className={`agent${s.dark ? " down" : ""}${thinking ? " thinking" : ""}`} transform={`translate(${HOME.x},${HOME.y + 6}) rotate(-90) scale(3.5)`}>
        <Bug fine dead={s.dark} />
      </g>
      {AGENTS.map(name => (
        <text key={name} ref={el => (tags.current[name] = el)} transform={`translate(${SPOT[name].x},${SPOT[name].y - 22})`}
          className={`tag${busyAgent === name ? " on" : ""}`} style={{ display: s.agents[name]?.mode === "gone" ? "none" : null }}>
          {s.finished.includes(name) ? "✓ " : ""}{name}
        </text>
      ))}
      {thinking && <g className="dots">{[0, 1, 2].map(i => <circle key={i} cx={352 + i * 8} cy="118" r="1.8" style={{ animationDelay: i * 0.2 + "s" }} />)}</g>}

      <rect x="260" y="132" width="200" height="200" fill="url(#cross)" className={`blackout${s.dark ? " on" : ""}`} />
      {s.stamp && (
        <g className={`seal ${s.stamp}`} transform="translate(360,232) rotate(-9)">
          <g className="pop" key={s.stamp}>
            <rect x="-96" y="-19" width="192" height="38" rx="3" /><rect x="-92" y="-15" width="184" height="30" rx="2" className="inner" />
            <text y="7">{s.stamp === "died" ? "PROCESS DIED" : "RESTARTED"}</text>
          </g>
        </g>
      )}

      {["rentcast", "sf311", "exa", "relate"].map(k => <Stop key={k} id={k} mark={s.marks[k] || 0} active={s.trails[k] > 0} />)}
      <Stop id="ledger" mark={s.ledger} active={s.trails.ledger > 0} note={s.reused ? "receipt found · $0 paid again" : null} />
      <text className="lab" x="360" y="352">The apartment</text>
    </svg>
  );
}
