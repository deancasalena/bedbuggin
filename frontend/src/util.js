export const sleep = ms => new Promise(ok => setTimeout(ok, ms));
export const dollars = v => (v == null ? "—" : "$" + Math.round(v).toLocaleString("en-US"));
export const cents = v => (v == null ? "—" : "$" + (Math.round(v * 1000) % 10 ? v.toFixed(3) : v.toFixed(2)));
export const clock = iso => (iso ? new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" }) : "");
export const bedsLabel = b => (b == null ? "—" : +b === 0 ? "Studio" : +b + " bed");
export const safeUrl = u => (/^https?:\/\//i.test(u || "") ? u : "#");
export const dur = s => (s < 60 ? `${Math.round(s)}s` : `${Math.floor(s / 60)}m ${String(Math.round(s % 60)).padStart(2, "0")}s`);
export const short = (s, n) => { s = String(s ?? ""); return s.length > n ? s.slice(0, n - 1) + "…" : s; };

export const PRESETS = [
  { address: "640 Eddy St, San Francisco, CA 94109", rent: 2300, beds: "0", baths: "1" },
  { address: "1450 Franklin St, San Francisco, CA 94109", rent: 3400, beds: "1", baths: "1" },
  { address: "111 Jones St, San Francisco, CA 94102", rent: 2600, beds: "0", baths: "1" },
  { address: "950 Pine St, San Francisco, CA 94108", rent: 2900, beds: "1", baths: "1" },
];

// The team's tools: which agent calls each, and where that errand goes in the drawing.
export const AGENTS = ["Records", "Street", "Judge"];
export const TOOLS = {
  property_record: { name: "Property record", src: "RentCast", dest: "rentcast", agent: "Records" },
  rent_estimate: { name: "Rent estimate", src: "RentCast", dest: "rentcast", agent: "Records" },
  bedbug_reports: { name: "Bed bug complaints", src: "SF 311", dest: "sf311", agent: "Street" },
  web_search: { name: "Web search", src: "Exa", dest: "exa", agent: "Street" },
  case_file: { name: "Case file", src: "Relate", dest: "relate", agent: "Judge" },
  run_cypher: { name: "Graph query", src: "Relate", dest: "relate", agent: "Judge" },
};
export const agentOf = step => step?.agent || TOOLS[step?.tool]?.agent || null;

export const isDown = job => job?.status === "crashed" || job?.status === "restarting";
export const isOver = job => job?.status === "done" || job?.status === "failed";

export function statusText(job, crashTool) {
  const steps = job.run?.steps || [], now = steps[steps.length - 1];
  const tool = TOOLS[crashTool]?.name.toLowerCase() || "paid lookup";
  switch (job.status) {
    case "running":
      return ["Checking", !now ? "Waking the team…" : now.kind === "tool" ? `${agentOf(now) || "The agent"} is getting the ${(TOOLS[now.tool]?.name || now.tool).toLowerCase()}` : `${agentOf(now) || "The agent"} is deciding what to do next`];
    case "crashed":
      if (!steps.some(s => s.kind === "tool" && s.tool === crashTool && s.state === "done"))
        return ["The agent's process died", `Killed as the ${tool} step started, after both paid lookups had finished. Nasiko is restarting the container; Diagrid is holding the workflow.`];
    // falls through: the new process is up and working
    case "restarting":
      if (steps.some(s => s.kind === "tool" && s.tool === crashTool && s.state === "done"))
        return ["The new process picked up the workflow", "Steps that had finished were replayed from Diagrid's history, not run again."];
      return ["Nasiko is restarting the container", "Diagrid is holding the workflow. The new process picks it up from the last checkpoint."];
    case "done":
      return job.recovered
        ? ["Recovered after a restart", "Same workflow, finished by a new process. Diagrid did not re-run the finished steps, so nothing was bought twice."]
        : ["Done", "The verdict is below."];
    default:
      return ["The check failed", job.detail || "No detail from the server."];
  }
}
