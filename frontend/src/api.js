// Two sources with the same four calls: the local server (`uv run web`), or the
// recorded responses in web/samples replayed on a timer when no server answers.
import sampleDone from "../../web/samples/job-done-recovered.json";
import sampleCase from "../../web/samples/case.json";
import sampleTrace from "../../web/samples/trace.json";
import { dollars } from "./util";

const params = new URLSearchParams(location.search);
const SPEED = Math.max(0.25, +params.get("speed") || 1);

// The public backend (api.bedbuggin.com) sits behind one shared passphrase: POST /api/login
// trades it for a token that goes on every other call. On a laptop there is no passphrase.
const TOKEN = "bedbuggin_token";
function liveApi(base) {
  let token = sessionStorage.getItem(TOKEN) || "";
  const call = async (path, opts = {}) => {
    const r = await fetch(base + path, { cache: "no-store", ...opts, headers: { ...(opts.headers || {}), ...(token ? { authorization: "Bearer " + token } : {}) } });
    if (r.status === 401) {  // no token, or it expired
      token = "";
      sessionStorage.removeItem(TOKEN);
      throw Object.assign(new Error("Enter the passphrase to run a live check."), { code: "login" });
    }
    return r;
  };
  const get = async path => (await call(path)).json();
  return {
    signedIn: () => !!token,
    async login(passphrase) {
      const r = await fetch(base + "/api/login", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ passphrase }) });
      if (!r.ok) throw new Error(r.status === 401 ? "That passphrase is not right." : `The server answered ${r.status}`);
      token = (await r.json()).token || "";
      if (token) sessionStorage.setItem(TOKEN, token);
    },
    async check(body) {
      const r = await call("/api/check", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body) });
      const j = await r.json();
      if (!r.ok) throw new Error(j.error || `The server answered ${r.status}`);
      return j;
    },
    job: id => get("/api/job/" + encodeURIComponent(id)),
    // `workflow` scopes the receipt and the savings to that one run.
    caseFile: (address, rent, workflow) => get(`/api/case?address=${encodeURIComponent(address)}&asking_rent=${encodeURIComponent(rent)}${workflow ? "&workflow=" + encodeURIComponent(workflow) : ""}`),
    trace: session => get("/api/trace?session=" + encodeURIComponent(session)),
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
      const beds = c.body.bedrooms, baths = c.body.bathrooms;
      const unit = beds == null ? "" : ` It is a ${beds === 0 ? "studio" : beds + " bedroom"}${baths ? ` with ${baths} bath` : ""}.`;
      const job = {
        id: c.id, address: c.body.address, asking_rent: c.body.asking_rent, crash: !!c.body.crash,
        question: `${c.body.crash ? "#crash " : ""}Is ${c.body.address} a rip-off at ${dollars(c.body.asking_rent)} a month?${unit}`,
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
  };
}

export const SAMPLE = { address: sampleCase.listing?.address, rent: sampleCase.listing?.asking_rent };

export async function connect() {
  // On a laptop the page and the API share an origin (uv run web). Anywhere else, the API is the public backend.
  const local = ["localhost", "127.0.0.1"].includes(location.hostname);
  const asked = /^http:\/\/(localhost|127\.0\.0\.1)(:\d+)?$/.test(params.get("api") || "") ? params.get("api") : null;
  const base = asked ?? (local ? "" : "https://api.bedbuggin.com");
  let health = null;
  try {
    const r = await fetch(base + "/api/health", { cache: "no-store" });
    health = r.ok && (r.headers.get("content-type") || "").includes("json") ? await r.json() : null;
  } catch { health = null; }
  const up = !!(health && health.ok), live = up && !params.has("mock");
  return { live, up, loginRequired: live && !!health.login_required, agent: live ? health.nasiko_agent : null, api: live ? liveApi(base) : sampleApi() };
}
