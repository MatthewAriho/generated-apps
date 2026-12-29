import { analytics, type AnalyticsOverview, type Sitting, type StreakData } from "../api";
import { $, ACT, esc, fact, facts, failed, group, header, loading, plural, setView } from "../family";

export function drawStats(): void {
  setView(`${header("Stats")}<main class="body" id="body"><div id="stats">${loading()}</div></main>`);
  load();
}
ACT["reload-stats"] = () => drawStats();

async function load(): Promise<void> {
  try {
    const [o, speed, genres, sessions, streak] = await Promise.all([
      analytics.overview(), analytics.speed(), analytics.genres(), analytics.sessions(), analytics.streak()]);
    if ($("#stats")) $("#stats")!.innerHTML = page(o, speed, genres, sessions, streak);
  } catch (e) {
    if ($("#stats")) $("#stats")!.innerHTML = failed(e, "reload-stats");
  }
}

const meter = (name: string, value: string, share: number) =>
  `<div class="meter"><div><span>${esc(name)}</span><span>${esc(value)}</span></div><span class="bar"><i style="width:${Math.max(2, share)}%"></i></span></div>`;

function page(o: AnalyticsOverview, speed: { label: string; wpm: number }[],
  genres: { genre: string; count: number; percentage: number }[], sessions: Sitting[], s: StreakData): string {
  const known = speed.filter((w) => w.wpm > 0).slice(-8), fastest = Math.max(1, ...known.map((w) => w.wpm));
  const days = s.heatmap.filter((d) => d.active).length;
  const time = (min: number) => min < 60 ? `${min} min` : `${Math.floor(min / 60)} h ${min % 60} min`;
  return `<section class="streak"><strong>${s.current_streak ? `${plural(s.current_streak, "day")} in a row` : "No streak yet"}</strong>
      <p class="muted">${esc(facts(s.current_streak > 0 && !s.today_active && "Read today to keep it going",
        s.longest_streak > s.current_streak && `${s.current_streak && !s.today_active ? "your" : "Your"} best is ${s.longest_streak}`)) || (s.current_streak ? "Your best yet" : "Read today to start one")}</p>
      <div class="beads" role="img" aria-label="You read on ${days} of the last 30 days">${s.heatmap.map((d, i) =>
        `<i class="${d.active ? "on" : ""} ${i === s.heatmap.length - 1 ? "today" : ""}"></i>`).join("")}</div>
      <p class="muted" style="margin-top:12px">Last 30 days, ending today</p></section>
    ${group("Books", [fact("Finished this month", o.books_this_month), fact("Finished in all", o.books_read),
      fact("Reading now", o.books_reading), fact("Waiting to be read", o.books_backlog)])}
    ${group("Reading", [fact("Time spent", `${o.total_hours_read} h`),
      fact("Usual speed", o.usual_wpm ? `${o.usual_wpm} words a minute` : "Not known yet")])}
    ${known.length > 1 ? group("Speed by week, words a minute", known.map((w) => meter(w.label, String(w.wpm), w.wpm / fastest * 100))) : ""}
    ${genres.length ? group("What’s in your library", genres.slice(0, 8).map((g) => meter(g.genre, plural(g.count, "book"), g.percentage))) : ""}
    ${sessions.length ? group("Lately", sessions.slice(0, 10).map((x) =>
      `<div class="row"><div class="name">${esc(x.book_title)}<p class="muted" style="font-size:15px;font-weight:400">${esc(facts(x.day, x.left_out ? "too quick to be reading, so left out" : x.wpm > 0 && `${x.wpm} words a minute`))}</p></div><span class="val">${time(x.duration_minutes)}</span></div>`)) : ""}`;
}
