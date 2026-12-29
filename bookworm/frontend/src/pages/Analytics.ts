import { analytics, books, type AnalyticsOverview, type Kind, type Pace, type Sitting, type StreakData } from "../api";
import { KINDS } from "../components/Book";
import { $, ACT, button, closeLayer, doRow, esc, fact, facts, failed, group, header, loading, openSheet, plural, press, problem, seg, setView } from "../family";

let pace: Pace;
let shown = -1; // the week picked on the chart

export function drawStats(): void {
  setView(`${header("Stats")}<main class="body" id="body"><div id="stats">${loading()}</div></main>`);
  shown = -1;
  load();
}
ACT["reload-stats"] = () => drawStats();

async function load(): Promise<void> {
  try {
    const [p, o, sessions, streak] = await Promise.all([
      analytics.pace(), analytics.overview(), analytics.sessions(), analytics.streak()]);
    pace = p;
    if ($("#stats")) $("#stats")!.innerHTML = page(o, sessions, streak);
  } catch (e) {
    if ($("#stats")) $("#stats")!.innerHTML = failed(e, "reload-stats");
  }
}

const meter = (name: string, value: string, share: number) =>
  `<div class="meter"><div><span>${esc(name)}</span><span>${esc(value)}</span></div><span class="bar"><i style="width:${Math.max(2, share)}%"></i></span></div>`;

// ── Speed ───────────────────────────────────────────────────────────────────
function speedNow(): string {
  const w = pace.weeks[shown];
  return `<h2><strong>${w.wpm}</strong> <span>words a minute, ${esc(w.name)}</span></h2><p class="muted">${esc(w.note)}</p>`;
}

function speed(): string {
  const { weeks, target } = pace, known = weeks.flatMap((w, i) => (w.wpm ? [i] : []));
  const aim = target ? `<p class="muted">Your target is ${target.wpm}, about a tenth faster than your usual ${target.usual}.</p>` : "";
  if (!known.length) return `<section class="speed streak"><strong>No speed yet</strong>
    <p class="muted">It shows once you’ve read for 10 minutes in a week, in sittings of 3 minutes or more.</p>${aim}</section>`;
  if (!weeks[shown]?.wpm) shown = known[known.length - 1];

  // Round numbers above and below everything on the chart, at most three steps apart.
  const all = [...known.map((i) => weeks[i].wpm!), ...(target ? [target.wpm] : [])];
  const span = Math.max(...all) - Math.min(...all), step = [10, 20, 50, 100, 200].find((s) => span <= s * 2) ?? 300;
  const low = Math.floor(Math.min(...all) / step) * step, high = Math.max(low + step, Math.ceil(Math.max(...all) / step) * step);
  const x = (i: number) => (i + .5) * 100 / weeks.length, y = (n: number) => 100 - (n - low) / (high - low) * 100;
  const lines: number[] = [];
  for (let n = low; n <= high; n += step) lines.push(n);
  // A week without enough reading leaves a gap, not a guess.
  const run = known.map((i) => `${weeks[i - 1]?.wpm ? "L" : "M"}${x(i)} ${y(weeks[i].wpm!)}`).join("");
  return `<section class="speed"><div id="speed-now" aria-live="polite">${speedNow()}</div>
    <div class="chart" role="group" aria-label="Speed by week"><svg viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true">
      <path class="grid" d="${lines.map((n) => `M0 ${y(n)}H100`).join("")}"/>${target ? `<path class="goal" d="M0 ${y(target.wpm)}H100"/>` : ""}
      <path class="run" d="${run}"/></svg>
      ${lines.map((n) => `<span class="y" style="top:${y(n)}%" aria-hidden="true">${n}</span>`).join("")}
      ${known.map((i) => `<button type="button" data-act="week" data-v="${i}" aria-pressed="${i === shown}" style="left:${i * 100 / weeks.length}%"
        aria-label="${esc(`${weeks[i].name}, ${weeks[i].wpm} words a minute`)}"><i style="top:calc(12px + (100% - 40px) * ${y(weeks[i].wpm!) / 100})"></i></button>`).join("")}
      ${[0, 3, weeks.length - 1].map((i) => `<span class="x" style="left:${x(i)}%" aria-hidden="true">${esc(weeks[i].label)}</span>`).join("")}</div>
    ${target ? `<p class="muted">The dashed line is your target, ${target.wpm}. That’s about a tenth faster than your usual ${target.usual}.</p>` : ""}</section>`;
}
ACT.week = (el) => {
  shown = Number(el.dataset.v);
  for (const b of el.parentElement!.querySelectorAll("button")) b.setAttribute("aria-pressed", String(b === el));
  $("#speed-now")!.innerHTML = speedNow();
};

function byKind(): string {
  const { kinds, untyped } = pace, fastest = Math.max(1, ...kinds.map((k) => k.wpm));
  const names: Record<Kind, string> = { fiction: "Fiction", general: "General nonfiction", dense: "Dense reading" };
  const rows = kinds.map((k) => meter(names[k.kind], String(k.wpm), k.wpm / fastest * 100));
  if (untyped.length) rows.push(doRow(`Choose a type for ${plural(untyped.length, "book")}`, "untyped"));
  return rows.length ? group("Speed by type of book, words a minute", rows) : "";
}
ACT.untyped = () => {
  openSheet("Types of book", `<p class="note">Dense is philosophy, criticism and technical books.</p>${pace.untyped.map((b) =>
    `<h3 class="kind">${esc(b.title)}</h3>${seg(b.title, "set-kind", KINDS, null, "", `data-id="${b.id}"`)}`).join("")}
    <div class="btns">${button("Done", "close")}</div>`)
    .addEventListener("close", () => load(), { once: true });
};
ACT["set-kind"] = async (el) => {
  try {
    await books.update(Number(el.dataset.id), { kind: el.dataset.v as Kind });
    press(el);
  } catch (e) { await closeLayer(); problem(e); }
};

// ── The page ────────────────────────────────────────────────────────────────
function page(o: AnalyticsOverview, sessions: Sitting[], s: StreakData): string {
  const days = s.heatmap.filter((d) => d.active).length;
  const time = (min: number) => min < 60 ? `${min} min` : `${Math.floor(min / 60)} h ${min % 60} min`;
  return `${speed()}${byKind()}
    <section class="streak"><strong>${s.current_streak ? `${plural(s.current_streak, "day")} in a row` : "No streak yet"}</strong>
      <p class="muted">${esc(facts(s.current_streak > 0 && !s.today_active && "Read today to keep it going",
        s.longest_streak > s.current_streak && `${s.current_streak && !s.today_active ? "your" : "Your"} best is ${s.longest_streak}`)) || (s.current_streak ? "Your best yet" : "Read today to start one")}</p>
      <div class="beads" role="img" aria-label="You read on ${days} of the last 30 days">${s.heatmap.map((d, i) =>
        `<i class="${d.active ? "on" : ""} ${i === s.heatmap.length - 1 ? "today" : ""}"></i>`).join("")}</div>
      <p class="muted" style="margin-top:12px">Last 30 days, ending today</p></section>
    ${group("Books", [fact("Finished this month", o.books_this_month), fact("Finished in all", o.books_read),
      fact("Reading now", o.books_reading), fact("Time spent", `${o.total_hours_read} h`)])}
    ${sessions.length ? group("Lately", sessions.slice(0, 10).map((x) =>
      `<div class="row"><div class="name">${esc(x.book_title)}<p class="muted" style="font-size:15px;font-weight:400">${esc(facts(x.day, x.left_out ? "too quick to be reading, so left out" : x.wpm > 0 && `${x.wpm} words a minute`))}</p></div><span class="val">${time(x.duration_minutes)}</span></div>`)) : ""}`;
}
