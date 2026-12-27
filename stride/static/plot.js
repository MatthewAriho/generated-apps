/* The chart of one run. Drag along it to read out any moment. Every number comes
   ready from the server; this only places them. */
"use strict";

const PLOT = { left: 40, right: 8, tall: { pace: 104, speed: 104, heart: 46, height: 30 } };

function plot(c) {
  return `<section class="plot" id="plot"><div class="read" id="read" aria-hidden="true"></div>
    <div class="lines" id="lines" role="slider" tabindex="0" aria-label="Move through the run" aria-valuemin="0" aria-valuemax="${c.say.length - 1}" aria-valuenow="0">
      ${c.lines.map((l) => `<p class="sub">${l.name}</p>${panel(l)}`).join("")}
      <i class="band-on" id="marked" hidden></i><i class="cursor" id="cursor" hidden></i></div>
    <div class="along sub" aria-hidden="true">${c.along.map(([x, t]) => `<span style="left:${(x * 100).toFixed(2)}%">${t}</span>`).join("")}</div></section>
    <div class="pad">${seg("Chart", "show", [["pace", "Pace by distance"], ["speed", "Speed by time"]], c.show)}</div>`;
}

const trace = (ps) => `M${ps.map((p) => p.join(" ")).join("L")}`;
function routeMap(m) {
  return `<div class="pad"><svg class="map" id="map" viewBox="0 0 ${m.wide} ${m.high}" role="img" aria-label="The shape of your route, shaded by pace">
      <path class="picked" id="picked"/>${m.pieces.map((p) => `<path class="shade${p.shade}" d="${trace(p.line)}"/>`).join("")}
      ${m.signs.map((s) => `<g transform="translate(${s.x} ${s.y})"><circle r="10"/><text y="4.7">${s.km}</text></g>`).join("")}<circle class="me" id="me" r="8" hidden/></svg>
    <p class="key sub">Slower<span>${[0, 1, 2, 3, 4].map((n) => `<i class="shade${n}"></i>`).join("")}</span>Faster</p></div>`;
}

function panel(l) {
  const h = PLOT.tall[l.key], n = l.y.length - 1, y = (v) => ((1 - v) * h).toFixed(1);
  let d = "", up = true;
  l.y.forEach((v, i) => { if (v === null) up = true; else { d += `${up ? "M" : "L"}${(i / n * 1000).toFixed(1)} ${y(v)}`; up = false; } });
  return `<div class="panel" style="height:${h}px">${l.ticks.map(([at, t]) => `<span class="sub" style="bottom:${(at * 100).toFixed(1)}%">${t}</span><b style="bottom:${(at * 100).toFixed(1)}%"></b>`).join("")}
    <svg viewBox="0 0 1000 ${h}" preserveAspectRatio="none" aria-hidden="true"><path class="${l.key}" d="${d}"/></svg><i class="dot" data-key="${l.key}" hidden></i></div>`;
}

function startPlot(r) {
  const c = r.chart, box = $("#lines"), cursor = $("#cursor"), read = $("#read"), last = c.say.length - 1;
  let now = 0;
  const x = (f) => `calc(${PLOT.left}px + ${(f * 100).toFixed(2)}% - ${(f * (PLOT.left + PLOT.right)).toFixed(1)}px)`;
  const words = (i) => { const [far, time, speed, heart, high] = c.say[i]; return [speed, far, time, heart && `heart ${heart}`, high && `${high} high`].filter(Boolean); };
  const move = (i) => {
    now = Math.max(0, Math.min(last, i));
    const [far, time, speed, heart, high] = c.say[now];
    read.innerHTML = `<strong>${speed}</strong><span>${facts(`${far}`, time, heart && `heart ${heart}`, high && `${high} high`)}</span>`;
    box.setAttribute("aria-valuenow", now);
    box.setAttribute("aria-valuetext", words(now).join(", "));
    cursor.hidden = false;
    if (c.map) { const me = $("#me"); me.removeAttribute("hidden"); me.setAttribute("cx", c.map.at[now][0]); me.setAttribute("cy", c.map.at[now][1]); }
    cursor.style.left = x(now / last);
    box.querySelectorAll(".dot").forEach((dot) => {
      const v = c.lines.find((l) => l.key === dot.dataset.key).y[now];
      dot.hidden = v === null;
      dot.style.left = x(now / last);
      dot.style.bottom = `${v * 100}%`;
    });
  };
  read.innerHTML = '<span>Drag along the chart to read any moment</span>';
  const from = (e) => { const b = box.getBoundingClientRect(); move(Math.round((e.clientX - b.left - PLOT.left) / (b.width - PLOT.left - PLOT.right) * last)); };
  box.addEventListener("pointerdown", (e) => { box.setPointerCapture(e.pointerId); from(e); });
  box.addEventListener("pointermove", (e) => { if (e.pointerType === "mouse" || box.hasPointerCapture(e.pointerId)) from(e); });
  box.addEventListener("keydown", (e) => {
    const by = { ArrowRight: 1, ArrowUp: 1, ArrowLeft: -1, ArrowDown: -1, PageUp: 12, PageDown: -12, Home: -last, End: last }[e.key];
    if (by) { e.preventDefault(); move(now + by); }
  });
  // A tap on the route goes to the nearest moment of the run.
  $("#map")?.addEventListener("click", (e) => {
    const b = $("#map").getBoundingClientRect(), k = c.map.wide / b.width, far = c.map.at.map(([px, py]) => Math.hypot(px - (e.clientX - b.left) * k, py - (e.clientY - b.top) * k));
    move(far.indexOf(Math.min(...far)));
  });
  r.mark = (b) => {
    if (c.map) $("#picked").setAttribute("d", b ? trace(c.map.at.slice(Math.floor(b.from * last), Math.ceil(b.to * last) + 1)) : "");
    const m = $("#marked");
    m.hidden = !b;
    if (b) { m.style.left = x(b.from); m.style.width = `calc(${((b.to - b.from) * 100).toFixed(2)}% - ${((b.to - b.from) * (PLOT.left + PLOT.right)).toFixed(1)}px)`; }
  };
}
