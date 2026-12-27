/* The running screen. The server has already worked out every part and made one
   sound file of the whole session.

   Usually that file plays from start to end and where it has got to IS the time,
   so it all carries on with the screen off. A phone gives sound to one app at a
   time, though, so that stops any music. With "Keep my music playing" the sounds
   are played one by one instead: under 5 seconds, a phone only turns the music
   down. Then the screen has to stay on, as timers sleep when it's off. */
"use strict";

const Timer = (() => {
  const SAVED = "stride-now";
  let s = null, audio = null, bytes = null, urls = [];
  let base = 0, since = 0, on = false, played = -1, tick = 0, awake = null, drawn = "", finished = false;

  const now = () => !s ? 0 : s.music ? base + (on ? (Date.now() - since) / 1000 : 0) : audio && audio.readyState ? audio.currentTime : base;
  const partAt = (t) => s.timeline.findIndex((p) => t < p.start + p.seconds);
  const mmss = (x) => {
    x = Math.max(0, Math.ceil(x - 0.02));
    const h = Math.floor(x / 3600), m = Math.floor(x / 60) % 60, sec = String(x % 60).padStart(2, "0");
    return h ? `${h}:${String(m).padStart(2, "0")}:${sec}` : `${m}:${sec}`;
  };
  const url = (blob) => { const u = URL.createObjectURL(blob); urls.push(u); return u; };

  async function open(id, at = 0) {
    const go = await api(`sessions/${id}/go`);
    let sound;
    try {
      const r = await fetch(`${API}/${go.track}`);
      if (!r.ok) throw 0;
      sound = await r.arrayBuffer();
    } catch { throw new Error("Couldn’t get the sounds for this session."); }
    close();
    s = go; bytes = sound; base = at; finished = false; drawn = "";
    if (!s.music) {
      audio = new Audio(url(new Blob([bytes], { type: "audio/mpeg" })));
      audio.preload = "auto";
      audio.onended = finish;
      // A call, or another app taking the sound, pauses it. Show that.
      audio.onpause = audio.onplay = () => { on = !audio.paused; keep(); keepAwake(); draw(true); };
      if (at) await new Promise((ok) => { audio.onloadedmetadata = ok; audio.onerror = ok; });
      if (at) audio.currentTime = at;
    }
    buttons();
    pushPage("timer");
  }

  async function play() {
    if (!s || finished) return;
    if (s.music) {
      since = Date.now(); on = true;
      // From here on, only what is still to come.
      played = s.cues.filter((c) => c.at < base - 0.3).length - 1;
      sounds();
    } else {
      try { await audio.play(); } catch { snack("Tap play to start.", { kind: "warn" }); }
      on = !audio.paused;
    }
    clearInterval(tick);
    tick = setInterval(step, 100);
    keep(); keepAwake(); draw(true);
  }
  function pause() {
    base = now(); on = false;
    audio?.pause();
    keep(); keepAwake(); draw(true);
  }
  function seek(t) {
    base = Math.max(0, Math.min(t, s.seconds)); since = Date.now();
    if (audio) audio.currentTime = base;
    played = s.cues.filter((c) => c.at < base - 0.3).length - 1;
    keep(); draw(true);
  }
  function skip(by) {
    const t = now(), i = partAt(t);
    if (i < 0) return;
    const p = s.timeline[i];
    if (by > 0) return i === s.timeline.length - 1 ? finish() : seek(p.start + p.seconds);
    seek(t - p.start > 3 || !i ? p.start : s.timeline[i - 1].start);
  }

  // One by one, over music
  function sounds() {
    const t = now();
    while (played + 1 < s.cues.length && s.cues[played + 1].at <= t) {
      const c = s.cues[++played];
      if (t - c.at > 0.8) continue;           // the phone was asleep: too late to be any use
      const from = Math.round(c.at * s.bytes_per_second), to = from + Math.round(c.seconds * s.bytes_per_second);
      const a = new Audio(URL.createObjectURL(new Blob([bytes.slice(from, to)], { type: "audio/mpeg" })));
      a.onended = () => URL.revokeObjectURL(a.src);
      a.play().catch(() => {});
    }
  }

  let last = -1;
  function step() {
    if (!s || !on) return;
    if (s.music) sounds();
    const t = now(), i = partAt(t);
    if (i !== last && last >= 0 && i >= 0) navigator.vibrate?.(s.timeline[i].hard ? [200, 100, 200, 100, 400] : [500]);
    last = i;
    if (t >= s.seconds) keep();
    if (t >= s.seconds + (s.music ? 3 : 0)) return s.music ? finish() : draw();
    draw();
  }
  function finish() {
    if (!s || finished) return;
    finished = true; on = false; base = s.seconds;
    clearInterval(tick);
    audio?.pause();
    localStorage.removeItem(SAVED);
    if ("mediaSession" in navigator) navigator.mediaSession.playbackState = "none";
    keepAwake(); draw(true);
  }
  function close() {
    clearInterval(tick);
    if (audio) { audio.onpause = audio.onplay = audio.onended = null; audio.pause(); audio.removeAttribute("src"); audio.load(); audio = null; }
    urls.forEach((u) => URL.revokeObjectURL(u));
    urls = []; s = null; bytes = null; on = false; last = -1;
    if ("mediaSession" in navigator) { navigator.mediaSession.metadata = null; navigator.mediaSession.playbackState = "none"; }
    keepAwake();
  }

  // Where it had got to, for when the phone closes the app part-way
  let kept = 0;
  function keep() {
    kept = Date.now();
    if (s && now() >= s.seconds) localStorage.removeItem(SAVED);      // only "All done" is left to say
    else if (s && !finished && now() > 0) localStorage.setItem(SAVED, JSON.stringify({ id: s.id, title: s.title, at: now(), when: kept }));
  }
  function left() {
    try {
      const x = JSON.parse(localStorage.getItem(SAVED));
      return x && Date.now() - x.when < 3 * 3600e3 ? x : null;
    } catch { return null; }
  }
  addEventListener("pagehide", () => s && keep());

  async function keepAwake() {
    const want = !!s && on && !document.hidden;
    if (want && !awake) {
      try { awake = await navigator.wakeLock?.request("screen"); awake?.addEventListener("release", () => { awake = null; }); } catch { awake = null; }
      if (awake && !on) keepAwake();
    } else if (!want && awake) { const a = awake; awake = null; a.release().catch(() => {}); }
  }
  document.addEventListener("visibilitychange", () => { keepAwake(); if (s) draw(true); });

  // The controls on the lock screen and headphones
  function buttons() {
    if (!("mediaSession" in navigator) || s.music) return;
    const set = (name, fn) => { try { navigator.mediaSession.setActionHandler(name, fn); } catch { /* not on this phone */ } };
    set("play", play); set("pause", pause); set("nexttrack", () => skip(1)); set("previoustrack", () => skip(-1));
  }
  function lockScreen(p) {
    if (!("mediaSession" in navigator) || s.music) return;
    navigator.mediaSession.metadata = new MediaMetadata({ title: [p.word, p.where].filter(Boolean).join(", "), artist: p.next, album: s.title,
      artwork: [{ src: "/stride/static/icon-512.png?v=1", sizes: "512x512", type: "image/png" }] });
    navigator.mediaSession.playbackState = on ? "playing" : "paused";
  }

  function draw(force) {
    if (!s) return;
    const t = now(), i = finished ? -1 : partAt(t), p = s.timeline[i];
    const count = p ? mmss(p.start + p.seconds - t) : "";
    const key = [i, count, on, finished].join();
    if (key === drawn && !force) return;
    const changed = drawn.split(",")[0] !== String(i) || force;
    drawn = key;
    if (p && changed) lockScreen(p);
    if (on && Date.now() - kept > 5000) keep();
    if (shown() !== "timer") return;
    const page = $("#run");
    if (!page) return;
    page.className = p?.hard ? "run" : "run calm";
    document.querySelector('meta[name="theme-color"]').content = getComputedStyle(page).backgroundColor;
    $("#lap").innerHTML = lap(s.parts, { w: 350, h: 350, thick: 24, at: finished || !p ? s.seconds : t, label: p ? `${p.word} ${p.where}` : "Finished" });
    $("#word").textContent = p ? p.word : "All done";
    $("#count").textContent = p ? count : mmss(s.seconds);
    $("#count").className = (p ? count : mmss(s.seconds)).length > 5 ? "count long" : "count";
    $("#next").textContent = p ? p.next : s.hard;
    $("#where").textContent = p ? p.where : "";
    $("#left").textContent = p ? `${mmss(s.seconds - t)} left` : "";
    $("#keys").innerHTML = finished || !p ? button("Finish", "close", "main") :
      `<button data-act="t-back" aria-label="Start this part again">${icon("prev", 28, 2)}</button>
       <button class="play" data-act="t-play" aria-label="${on ? "Pause" : "Play"}">${icon(on ? "pause" : "play", 42, on ? 3 : 1.8)}</button>
       <button data-act="t-skip" aria-label="Skip to the next part">${icon("skip", 28, 2)}</button>`;
    $("#hint").textContent = !p ? "" : !on ? "Paused" : s.music ? "Keep the screen on. The lock stops stray taps." : "You can turn the screen off";
  }

  SCREENS.timer = {
    draw() {
      setView(`<div class="run" id="run"><header class="top"><h1>${esc(s?.title)}</h1>${iconButton("lock", "Lock the screen against taps", "t-lock")}${iconButton("x", "Stop", "close")}</header>
        <main><div class="mid"><div class="lapbox"><div id="lap" style="position:static"></div><div><span class="word" id="word"></span><span class="count" id="count" role="timer"></span><span class="next" id="next"></span></div></div></div>
        <div class="stat"><span id="where"></span><span id="left"></span></div><div class="keys" id="keys"></div><p class="hint" id="hint"></p></main></div>`);
      draw(true);
    },
    load() {},
  };
  ACT["t-play"] = () => (on ? pause() : play());
  ACT["t-skip"] = () => skip(1);
  ACT["t-back"] = () => skip(-1);
  // In a pocket with the screen on, anything can press the buttons.
  ACT["t-lock"] = () => {
    const cover = document.createElement("div");
    cover.className = "locked";
    cover.innerHTML = `<button type="button">${icon("lock", 26, 2)}Hold to unlock</button>`;
    document.body.append(cover);
    pushLayer(() => cover.remove());
    const b = cover.firstChild;
    let wait = 0;
    const stop = () => { clearTimeout(wait); b.classList.remove("held"); };
    b.onpointerdown = () => { b.classList.add("held"); wait = setTimeout(closeLayer, 700); };
    b.onpointerup = b.onpointercancel = b.onpointerleave = stop;
    b.oncontextmenu = (e) => e.preventDefault();
    b.onkeydown = (e) => { if (e.key === "Enter" || e.key === " ") closeLayer(); };
  };

  return { open, play, left, forget: () => localStorage.removeItem(SAVED), busy: () => !!s && on,
    leave() { if (s && !finished) keep(); close(); } };
})();
