// Two sources with the same four calls: the local server (`uv run web`), or the
// recorded responses in web/samples replayed on a timer when no server answers.
import sampleDone from "../../web/samples/job-done-recovered.json";
import sampleCase from "../../web/samples/case.json";
import sampleTrace from "../../web/samples/trace.json";
import { dollars } from "./util";

const params = new URLSearchParams(location.search);
const SPEED = Math.max(0.25, +params.get("speed") || 1);

function liveApi(base) {
  const get = async path => (await fetch(base + path, { cache: "no-store" })).json();
  return {
    async check(body) {
      const r = await fetch(base + "/api/check", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body) });
      const j = await r.json();
      if (!r.ok) throw new Error(j.error || `The server answered ${r.status}`);
      return j;
    },
    job: id => get("/api/job/" + encodeURIComponent(id)),
    caseFile: (address, rent) => get(`/api/case?address=${encodeURIComponent(address)}&asking_rent=${encodeURIComponent(rent)}`),
    trace: session => get("/api/trace?session=" + encodeURIComponent(session)),
    // Reading a listing page can be slow or refused: give up after 20 seconds and keep what the link gave.
    listing: async link => (await fetch(base + "/api/listing?url=" + encodeURIComponent(link), { cache: "no-store", signal: AbortSignal.timeout(20000) })).json(),
  };
}

function sampleApi() {
  let cur = null;
  const at = (c, t) => new Date(c.t0 + (t * 1000) / SPEED).toISOString().slice(0, 19) + "Z";
  return {
    async check(body) {
      let t = 1.5, crashT = null;
      const sched = sampleDone.run.steps.map(s => {
        const spans = s.tool === "rent_estimate";
        const seconds = spans && !body.crash ? 1.4 : s.seconds;
        const a = t, b = t + (spans && body.crash ? 16 : seconds);
        if (spans && body.crash) crashT = a + 1.2;
        t = b + 0.2;
        return { s, a, b, seconds };
      });
      cur = { body, sched, crashT, doneT: t + 0.5, t0: Date.now(), id: "sample-" + Date.now() };
      return this.job();
    },
    async job() {
      const c = cur, t = ((Date.now() - c.t0) / 1000) * SPEED, finished = t >= c.doneT, crashed = c.crashT != null && t >= c.crashT;
      const beds = +c.body.bedrooms;
      const job = {
        id: c.id, address: c.body.address, asking_rent: c.body.asking_rent, crash: !!c.body.crash,
        question: `${c.body.crash ? "#crash " : ""}Is ${c.body.address} a rip-off at ${dollars(c.body.asking_rent)} a month? It is a ${beds === 0 ? "studio" : beds + " bedroom"} with ${+c.body.bathrooms} bath.`,
        started: at(c, 0), status: finished ? "done" : !crashed ? "running" : t < c.crashT + 4 ? "crashed" : "restarting",
        answer: null, workflow_id: t > 1.5 ? sampleDone.workflow_id : null, session: t > 1.5 ? sampleDone.session : null,
      };
      if (crashed) job.crashed_at = at(c, c.crashT);
      if (finished) {
        job.finished = at(c, c.doneT);
        job.answer = c.body.crash ? sampleDone.answer : sampleDone.answer.replace(/^↻[^\n]*\n\n/, "");
        if (c.body.crash) job.recovered = true;
      }
      if (t > 1.5) {
        const steps = c.sched.filter(x => t >= x.a).map(x => t >= x.b
          ? { ...x.s, started: at(c, x.a), finished: at(c, x.b), seconds: x.seconds, state: "done" }
          : { ...x.s, started: at(c, x.a), finished: null, seconds: null, state: "running" });
        const agents = (sampleDone.run.agents || []).map(a => {
          const mine = steps.filter(x => x.agent === a.name), all = c.sched.filter(x => x.s.agent === a.name).length;
          const complete = mine.length === all && mine.every(x => x.state === "done");
          return { ...a, steps: mine.length, status: complete ? "completed" : mine.length ? "running" : "waiting" };
        });
        job.run = { workflow_id: sampleDone.workflow_id, status: finished ? "completed" : "running", agents, steps };
      }
      return job;
    },
    caseFile: async () => sampleCase,
    trace: async () => sampleTrace,
    listing: async () => null,
  };
}

export const SAMPLE = { address: sampleCase.listing?.address, rent: sampleCase.listing?.asking_rent };

export async function connect() {
  const base = /^http:\/\/(localhost|127\.0\.0\.1)(:\d+)?$/.test(params.get("api") || "") ? params.get("api") : "";
  let health = null;
  try { health = await (await fetch(base + "/api/health", { cache: "no-store" })).json(); } catch { health = null; }
  const up = !!(health && health.ok), live = up && !params.has("mock");
  const api = live ? liveApi(base) : sampleApi();
  // ?mock replays a recorded run, but reading a listing link is not part of a run and spends
  // no lookups, so it still goes to the server whenever one is answering.
  if (!live && up) api.listing = liveApi(base).listing;
  return { live, up, agent: live ? health.nasiko_agent : null, api };
}
