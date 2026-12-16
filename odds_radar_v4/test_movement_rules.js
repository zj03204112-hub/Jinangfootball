// Odds Radar V4 movement-rule regression tests.
// Run: node odds_radar_v4/test_movement_rules.js
// The production deriveMovementEvents() function is extracted from index.html,
// so tests exercise the page implementation rather than a copied algorithm.
const fs = require("fs");
const vm = require("vm");
const html = fs.readFileSync(require("path").join(__dirname, "index.html"), "utf8");
const start = html.indexOf("function deriveMovementEvents(){");
const end = html.indexOf("\nfunction render(){", start);
if (start < 0 || end < 0) throw new Error("deriveMovementEvents() not found in index.html");
const fnSource = html.slice(start, end);
const context = {
  db: { snapshots: [] },
  $("id") { return { value: "3" }; }
};
vm.createContext(context);
vm.runInContext(fnSource + "\nthis.runMovement = deriveMovementEvents;", context);

function snap(bookmaker_id, market, selection, value, time, line) {
  const latest = {};
  latest[selection] = value;
  if (market === "ah") latest.line = line || "-0.5";
  return {
    match_id: "TEST-1", bookmaker: "Book " + bookmaker_id,
    bookmaker_id, market, updated_at: time, latest, source: "synthetic"
  };
}
function run(name, snapshots, check) {
  context.db.snapshots = snapshots;
  const result = context.runMovement();
  const ok = check(result);
  console.log((ok ? "PASS " : "FAIL ") + name);
  if (!ok) {
    console.error(JSON.stringify(result, null, 2));
    process.exitCode = 1;
  }
}
const t0 = "2026-12-16T10:00:00Z";
const t1 = "2026-12-16T10:03:00Z";
const t2 = "2026-12-16T10:15:01Z";

// A1: single bookmaker >3% movement is detected.
run("A1 single-book +3.2% detected", [
  snap(1,"eu","home",2.00,t0), snap(1,"eu","home",2.064,t1)
], r => r.some(x => x.event_type === "consecutive_snapshot_move" && Math.abs(x.pct-0.032)<1e-8));

// A2: below threshold is ignored.
run("A2 single-book +2.9% ignored", [
  snap(1,"eu","home",2.00,t0), snap(1,"eu","home",2.058,t1)
], r => !r.some(x => x.event_type === "consecutive_snapshot_move"));

// B1: two of three books moving down => 2/3 downward consensus.
run("B1 two-of-three downward consensus", [
  snap(1,"eu","home",2.00,t0), snap(1,"eu","home",1.90,t1),
  snap(2,"eu","home",2.00,t0), snap(2,"eu","home",1.90,t1),
  snap(3,"eu","home",2.00,t0), snap(3,"eu","home",2.10,t1)
], r => r.some(x => x.event_type === "consecutive_snapshot_move" && x.signal === "降水共振"));

// B2: one bookmaker alone must not be called consensus.
run("B2 one bookmaker is not consensus", [
  snap(1,"eu","home",2.00,t0), snap(1,"eu","home",1.90,t1)
], r => !r.some(x => x.signal === "降水共振" || x.signal === "升水共振"));

// C1: movements in two market types inside 10 minutes create observation only.
run("C1 cross-market concurrence observed", [
  snap(1,"eu","home",2.00,t0), snap(1,"eu","home",1.90,t1),
  snap(2,"ou","over",2.00,t0), snap(2,"ou","over",1.90,t1)
], r => r.some(x => x.event_type === "cross_market_concurrence" &&
  String(x.selection).includes("eu") && String(x.selection).includes("ou") &&
  x.signal === "仅提示联动观察，不代表方向一致"));

// C2: markets outside the rolling 10-minute window do not concur.
run("C2 cross-market outside 10 minutes ignored", [
  snap(1,"eu","home",2.00,t0), snap(1,"eu","home",1.90,t1),
  snap(2,"ou","over",2.00,t0), snap(2,"ou","over",1.90,t2)
], r => !r.some(x => x.event_type === "cross_market_concurrence"));

if (process.exitCode) process.exit(process.exitCode);
