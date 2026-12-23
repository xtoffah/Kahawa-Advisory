/* Kahawa Advisory pilot — page logic. Reads data/ files written by pipeline/build.py. */
(() => {
  "use strict";
  const $ = (s) => document.querySelector(s);
  const STAGES = [
    ["flowering", "Flowering"], ["berries", "Berries growing"], ["harvest", "Harvesting"],
    ["post", "After harvest"], ["all", "Show all"],
  ];
  const REGION = {
    highlands_east: "Highlands East of the Rift Valley",
    highlands_west: "Highlands West of the Rift Valley",
    southeast: "South-eastern lowlands",
  };
  const WARN_H = 12, HIDE_H = 48;
  const store = {
    get(k) { try { return localStorage.getItem(k); } catch { return null; } },
    set(k, v) { try { localStorage.setItem(k, v); } catch { /* private mode */ } },
  };
  const state = { index: null, loc: null, rules: {}, stage: store.get("stage") || "all", ageH: 0 };

  /* ---------- formatting ---------- */
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const hr = (h) => (h === 0 || h === 24 ? "12am" : h === 12 ? "12pm" : h < 12 ? `${h}am` : `${h - 12}pm`);
  const parseDay = (s) => new Date(s + "T12:00:00+03:00");
  const dateShort = (s) => parseDay(s).toLocaleDateString("en-GB", { day: "numeric", month: "short", timeZone: "Africa/Nairobi" });
  const dateLong = (s) => parseDay(s).toLocaleDateString("en-GB", { weekday: "long", day: "numeric", month: "long", timeZone: "Africa/Nairobi" });
  const when = (iso) => new Date(iso).toLocaleString("en-GB", { weekday: "short", day: "numeric", month: "short", hour: "numeric", minute: "2-digit", timeZone: "Africa/Nairobi" });
  const num = (x, d = 0) => (x == null ? "–" : Number(x).toFixed(d));
  const mm = (x) => (x == null ? "–" : x < 0.5 ? "0" : x < 10 ? Number(x).toFixed(1) : Math.round(x));
  const todayEAT = () => new Date().toLocaleDateString("en-CA", { timeZone: "Africa/Nairobi" });
  // Chance of rain in plain words (Open-Meteo daily maximum hourly probability).
  const likely = (p) => (p == null ? "chance unknown" : p >= 80 ? "very likely" : p >= 60 ? "likely" : p >= 30 ? "may rain" : p >= 10 ? "unlikely" : "very unlikely");
  const nowEATHour = () => Number(new Date().toLocaleString("en-GB", { hour: "numeric", hour12: false, timeZone: "Africa/Nairobi" }));

  function flagText(f) {
    const r = state.rules[f.id];
    if (!r) return f.id;
    return r.text
      .replace("{mm}", mm(f.mm)).replace("{tmin}", num(f.tmin))
      .replace("{from}", hr(f.from_h)).replace("{to}", hr(f.to_h));
  }
  const showFlag = (f) => { const r = state.rules[f.id]; return r && (state.stage === "all" || r.stages.includes(state.stage)); };

  /* ---------- weather icons (WMO codes) ---------- */
  function icon(code, cls = "wx") {
    const sun = '<circle cx="16" cy="16" r="6" fill="var(--amber)"/><g stroke="var(--amber)" stroke-width="2" stroke-linecap="round"><path d="M16 3v3M16 26v3M3 16h3M26 16h3M6.8 6.8l2.1 2.1M23.1 23.1l2.1 2.1M6.8 25.2l2.1-2.1M23.1 8.9l2.1-2.1"/></g>';
    const cloud = (x = 0, y = 0, c = "var(--muted)") => `<path transform="translate(${x} ${y})" d="M10 24h13a5 5 0 0 0 .6-10 7 7 0 0 0-13.3 2A4 4 0 0 0 10 24Z" fill="${c}" opacity=".85"/>`;
    const drops = '<g stroke="var(--rain)" stroke-width="2.2" stroke-linecap="round"><path d="M12 27l-1.5 3M17 27l-1.5 3M22 27l-1.5 3"/></g>';
    const bolt = '<path d="M17 24l-3 5h3l-2 4 5-6h-3l2-3z" fill="var(--amber)"/>';
    let body, label;
    if (code == null) { body = cloud(); label = "No data"; }
    else if (code <= 1) { body = sun; label = "Clear"; }
    else if (code === 2) { body = `<g transform="translate(-4 -4) scale(.8)">${sun}</g>${cloud(2, 2)}`; label = "Partly cloudy"; }
    else if (code === 3 || code === 45 || code === 48) { body = cloud(0, 1); label = "Cloudy"; }
    else if (code >= 95) { body = cloud(0, -3, "var(--ink)") + bolt; label = "Thunderstorms"; }
    else { body = cloud(0, -3) + drops; label = code >= 80 ? "Showers" : code >= 61 ? "Rain" : "Drizzle"; }
    return `<svg class="${cls}" viewBox="0 0 32 32" role="img" aria-label="${label}">${body}</svg>`;
  }

  /* ---------- data ---------- */
  async function getJSON(url) {
    const r = await fetch(url, { cache: "no-cache" });
    if (!r.ok) throw new Error(`${url}: ${r.status}`);
    // Save a copy for offline use. The service worker does this too, but not for requests made before it takes control (first visit).
    if ("caches" in window) {
      const copy = r.clone();
      caches.open("kahawa-data-v1").then((c) => c.put(new URL(url, location.href).href, copy)).catch(() => {});
    }
    return r.json();
  }

  function initHowto() {
    const root = document.documentElement;
    const close = $("#howto-close"), show = $("#howto-show");
    const sync = () => show.setAttribute("aria-expanded", String(!root.classList.contains("howto-closed")));
    close.addEventListener("click", () => {
      root.classList.add("howto-closed"); store.set("kahawa.howto", "closed"); sync(); show.focus();
    });
    show.addEventListener("click", () => {
      root.classList.remove("howto-closed"); store.set("kahawa.howto", "open"); sync(); $("#howto-h").focus();
    });
    sync();
  }

  async function init() {
    initHowto();
    if ("serviceWorker" in navigator) navigator.serviceWorker.register("sw.js").catch(() => {});
    try {
      state.index = await getJSON("data/index.json");
    } catch (e) {
      setFresh("bad", "No data");
      document.body.dataset.state = "nodata";
      banner("bad", `<strong>No forecast to show.</strong> ${navigator.onLine === false
        ? "You are offline and this phone has no saved forecast yet. Connect once and the latest forecast will be saved for offline use."
        : "The forecast could not be downloaded. The connection may be weak."}
        <button type="button" class="btn retry" onclick="location.reload()">Try again</button>`);
      return;
    }
    document.body.dataset.state = "ready";
    state.rules = Object.fromEntries((state.index.rules?.rules || []).map((r) => [r.id, r]));
    const ageMs = Date.now() - new Date(state.index.generated_at).getTime();
    state.ageH = ageMs / 36e5;
    state.generatedAt = state.index.generated_at;
    renderFreshness();
    buildPickers();
    renderStages();
    renderNotices();
    const start = initialPlace();
    await selectPlace(start.id, { save: start.save });
    initGeo(start.firstVisit);
    $("#share").addEventListener("click", share);
    $("#print").addEventListener("click", () => window.print());
  }

  // Order: a link to a place (?loc=) > the place this phone chose before > a default while we look for the nearest place.
  // Only a place the person chose (picker, "Use my location", or a link opened before any choice) is saved.
  function initialPlace() {
    const q = new URLSearchParams(location.search).get("loc");
    const ids = new Set(state.index.locations.map((l) => l.id));
    const saved = store.get("loc");
    const hasSaved = saved && ids.has(saved);
    if (q && ids.has(q)) return { id: q, save: !hasSaved, firstVisit: false };
    if (hasSaved) return { id: saved, save: true, firstVisit: false };
    return { id: ids.has("othaya") ? "othaya" : state.index.locations[0]?.id, save: false, firstVisit: true };
  }

  /* ---------- nearest place (location is used on this phone only, never sent anywhere) ---------- */
  const NEAR_KM = 80;
  function km(a, b) {
    const r = Math.PI / 180, dLat = (b.lat - a.lat) * r, dLon = (b.lon - a.lon) * r;
    const h = Math.sin(dLat / 2) ** 2 + Math.cos(a.lat * r) * Math.cos(b.lat * r) * Math.sin(dLon / 2) ** 2;
    return 12742 * Math.asin(Math.sqrt(h));
  }
  function nearestPlace(pos) {
    let best = null;
    for (const l of state.index.locations) {
      const d = km(pos, l);
      if (!best || d < best.d) best = { l, d };
    }
    return best;
  }
  function geoStatus(html) { const el = $("#geo-status"); el.innerHTML = html; el.hidden = !html; }
  function findNearest(auto) {
    if (!("geolocation" in navigator) || !window.isSecureContext) {
      if (!auto) geoStatus("This phone cannot share its location with the page. Choose your county and place above.");
      return;
    }
    store.set("geo.asked", "1");
    geoStatus("Finding the coffee area nearest to you…");
    const btn = $("#geo-btn"); btn.disabled = true;
    navigator.geolocation.getCurrentPosition(async (p) => {
      btn.disabled = false;
      const near = nearestPlace({ lat: p.coords.latitude, lon: p.coords.longitude });
      if (!near) return geoStatus("");
      const dist = Math.max(1, Math.round(near.d));
      if (near.d > NEAR_KM) {
        geoStatus(`You seem to be far from the coffee areas covered here. The nearest is ${esc(near.l.name)}, ${esc(near.l.county)} County, about ${dist} km away. Choose your area above.`);
        return;
      }
      if (near.l.id !== state.meta?.id) await selectPlace(near.l.id, { save: true });
      else store.set("loc", near.l.id);
      geoStatus(`Showing ${esc(near.l.name)}, the coffee area nearest to you (about ${dist} km). You can change it above. Your location stays on this phone.`);
    }, (err) => {
      btn.disabled = false;
      if (auto) { geoStatus(""); return; }
      geoStatus(err.code === 1
        ? "Location is turned off for this page. Choose your county and place above, or allow location in your browser settings."
        : "Your location could not be found just now. Choose your county and place above, or try again outdoors.");
    }, { enableHighAccuracy: false, timeout: 15000, maximumAge: 864e5 });
  }
  function initGeo(firstVisit) {
    const btn = $("#geo-btn");
    if (!("geolocation" in navigator) || !window.isSecureContext) { btn.hidden = true; return; }
    btn.hidden = false;
    btn.addEventListener("click", () => findNearest(false));
    // Ask once, on the very first visit, so a new visitor opens on their own area.
    if (firstVisit && !store.get("geo.asked")) findNearest(true);
  }

  /* ---------- freshness ---------- */
  function setFresh(cls, text) { const el = $("#fresh"); el.className = "fresh " + cls; $("#fresh-text").textContent = text; }
  function ago(h) { return h < 1 ? "just now" : h < 48 ? `${Math.round(h)} h ago` : `${Math.round(h / 24)} days ago`; }
  // Age is taken from the older of the summary file and the place file, so a saved (offline) copy is never shown as newer than it is.
  function updateAge() {
    const times = [state.index.generated_at, state.loc?.generated_at].filter(Boolean).map((t) => new Date(t).getTime());
    const oldest = Math.min(...times);
    state.generatedAt = new Date(oldest).toISOString();
    state.ageH = (Date.now() - oldest) / 36e5;
  }
  function renderFreshness() {
    const h = state.ageH, at = when(state.generatedAt);
    const offline = navigator.onLine === false;
    const lead = offline ? "Offline · " : "Updated ";
    hideBanner();
    if (h <= WARN_H) {
      setFresh("ok", `${lead}${ago(h)}`);
      if (offline) banner("info", `You are offline. Showing the forecast saved on this phone, updated ${at}.`);
    } else if (h <= HIDE_H) {
      setFresh("warn", `${lead}${ago(h)}`);
      banner("warn", `${offline ? "You are offline. " : ""}This forecast was last updated ${ago(h)} (${at}). It normally updates every six hours. Treat it with care.`);
    } else {
      setFresh("bad", offline ? "Offline · out of date" : "Out of date");
      banner("bad", `This forecast is out of date: last updated ${at}. Work windows are hidden until fresh data arrives. Check <a href="https://meteo.go.ke/">meteo.go.ke</a> for the official forecast.`);
    }
  }
  function hideBanner() { const b = $("#banner"); b.hidden = true; b.innerHTML = ""; }
  function banner(cls, html) { const b = $("#banner"); b.className = "banner " + cls; b.innerHTML = html; b.hidden = false; }

  /* ---------- pickers ---------- */
  function buildPickers() {
    const counties = [...new Set(state.index.locations.map((l) => l.county))].sort();
    $("#county").innerHTML = counties.map((c) => `<option>${esc(c)}</option>`).join("");
    $("#county").addEventListener("change", () => {
      const first = state.index.locations.filter((l) => l.county === $("#county").value).sort((a, b) => a.name.localeCompare(b.name))[0];
      if (first) { geoStatus(""); selectPlace(first.id, { save: true }); }
    });
    $("#place").addEventListener("change", () => { geoStatus(""); selectPlace($("#place").value, { save: true }); });
  }
  function fillPlaces(county, id) {
    const ls = state.index.locations.filter((l) => l.county === county).sort((a, b) => a.name.localeCompare(b.name));
    $("#place").innerHTML = ls.map((l) => `<option value="${esc(l.id)}"${l.id === id ? " selected" : ""}>${esc(l.name)}</option>`).join("");
  }

  async function selectPlace(id, { save = true } = {}) {
    const meta = state.index.locations.find((l) => l.id === id);
    if (!meta) return;
    $("#county").value = meta.county;
    fillPlaces(meta.county, id);
    let loc;
    try {
      loc = await getJSON(`data/loc/${id}.json`);
    } catch {
      // Never leave another place's forecast on screen under this place's name.
      state.loc = null; state.meta = meta;
      document.body.dataset.state = "noplace";
      $("#place-meta").textContent = `${meta.county} County`;
      $("#today").innerHTML = `<h2 class="fail-h">No forecast for ${esc(meta.name)} on this phone</h2>
        <p class="none">${navigator.onLine === false ? "You are offline, and this place has not been opened here before." : "The forecast could not be downloaded. The connection may be weak."}
        Places opened before still work offline.</p>
        <button type="button" class="btn retry" id="retry-place">Try again</button>`;
      $("#retry-place").addEventListener("click", () => selectPlace(id, { save }));
      return;
    }
    if (!loc.days?.length) return;
    state.loc = loc; state.meta = meta;
    if (save) store.set("loc", id);
    // The address shows ?loc= only for a place other than this phone's saved one, so bookmarks and refreshes open the right place.
    const url = new URL(location.href);
    if (id === store.get("loc")) url.searchParams.delete("loc"); else url.searchParams.set("loc", id);
    history.replaceState(null, "", url);
    document.body.dataset.state = "ready";
    updateAge();
    renderFreshness();
    renderAll();
  }

  /* ---------- stages ---------- */
  function renderStages() {
    const box = $("#stages");
    box.innerHTML = STAGES.map(([k, l]) => `<button type="button" class="chip" aria-pressed="${k === state.stage}" data-k="${k}">${l}</button>`).join("");
    box.querySelectorAll(".chip").forEach((b) => b.addEventListener("click", () => {
      state.stage = b.dataset.k; store.set("stage", state.stage);
      box.querySelectorAll(".chip").forEach((c) => c.setAttribute("aria-pressed", c === b));
      if (state.loc) renderAll();
    }));
  }

  /* ---------- official notices ---------- */
  function renderNotices() {
    const a = state.index.alerts || {}, b = state.index.bulletin;
    const county = (state.meta?.county || "").toLowerCase();
    const out = [];
    (a.active || []).forEach((x) => {
      const text = (x.areas.join(" ") + " " + x.description).toLowerCase();
      const near = county && text.includes(county.toLowerCase());
      out.push(`<article class="notice alert${near ? " near" : ""}">
        <h3><span class="tag red">KMD alert</span>${esc(x.headline || x.event)}</h3>
        ${near ? `<p><strong>Mentions ${esc(state.meta.county)}.</strong></p>` : ""}
        <p>${esc(x.description)}</p>
        <p class="src">${esc(x.areas.join("; "))}${x.expires ? ` · Valid until ${esc(when(x.expires))}` : ""} · <a href="${esc(a.page)}">Kenya Meteorological Department</a></p>
      </article>`);
    });
    if (!(a.active || []).length) {
      out.push(`<div class="notice quiet"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M20 6 9 17l-5-5"/></svg><div>${a.unavailable
        ? `KMD alerts could not be checked at the last update. See <a href="${esc(a.page)}">official warnings</a>.`
        : `No active weather alerts from the Kenya Meteorological Department. <span class="src">Checked ${esc(when(state.index.run_at))} · <a href="${esc(a.page)}">official warnings</a></span>`}</div></div>`);
    }
    if (b) {
      out.push(`<div class="notice"><span class="tag quiet">KMD bulletin</span><a href="${esc(b.url)}">${esc(b.title)}</a>${b.pdf ? ` · <a href="${esc(b.pdf)}">PDF</a>` : ""}<p class="src">The official seven-day outlook by region, as issued.</p></div>`);
    }
    $("#notices").innerHTML = out.join("");
  }

  /* ---------- render ---------- */
  function currentDays() {
    const t = todayEAT();
    return state.loc.days.filter((d) => d.date >= t);
  }
  const isTodayDate = (d) => d.date === todayEAT();
  function dayLabel(d) {
    const diff = Math.round((parseDay(d.date) - parseDay(todayEAT())) / 864e5);
    return diff === 0 ? "Today" : diff === 1 ? "Tomorrow" : parseDay(d.date).toLocaleDateString("en-GB", { weekday: "short", timeZone: "Africa/Nairobi" });
  }
  function sourceLine(days) {
    const l = state.loc;
    const span = !days.length ? "" : days.length === 1 ? dateShort(days[0].date) : `${dateShort(days[0].date)} to ${dateShort(days[days.length - 1].date)}`;
    return `<p class="source">${esc(l.name)}, ${esc(l.county)} County · ${esc(REGION[l.region] || "")}${span ? ` · ${esc(span)}` : ""}<br>
      Model forecast from Open-Meteo, updated ${esc(when(state.generatedAt))}. Alerts and bulletin from KMD.</p>`;
  }

  function renderAll() {
    renderNotices();
    renderPlaceMeta();
    renderToday();
    render48();
    renderWeek();
    renderAccuracy();
    renderPrint();
    updateShareLinks();
  }

  function renderPlaceMeta() {
    const l = state.loc;
    $("#place-meta").innerHTML = `${esc(l.county)} County · ${Number(l.elev).toLocaleString()} m · ${num(l.lat, 2)}, ${num(l.lon, 2)} · ${esc(REGION[l.region] || "")}<br>Rain in the past 7 days: about ${mm(l.past7_mm)} mm (model estimate)`;
  }

  function daySummary(d) {
    if (d.mm >= 21) return `Heavy rain likely, about ${mm(d.mm)} mm`;
    if (d.rain_from != null && d.mm >= 1) {
      const isToday = isTodayDate(d);
      return isToday && d.rain_from <= nowEATHour()
        ? `Rain likely today, about ${mm(d.mm)} mm in all`
        : `Rain likely from ${hr(d.rain_from)}, about ${mm(d.mm)} mm`;
    }
    if ((d.prob ?? 0) >= 40 && d.mm >= 0.5) return `Some showers possible, about ${mm(d.mm)} mm`;
    return (d.prob ?? 0) < 20 ? "Dry" : "Mostly dry";
  }

  function flagItems(d, isToday) {
    if (state.ageH > HIDE_H) return `<p class="none">Work windows hidden: data out of date.</p>`;
    // For today, a spray window counts only from the next full hour, and is dropped if under 2 hours remain.
    const hNow = nowEATHour();
    const fs = d.flags.filter(showFlag).map((f) => (isToday && f.from_h != null && f.from_h <= hNow
      ? { ...f, from_h: hNow + 1 } : f)).filter((f) => !(f.to_h != null && f.to_h - f.from_h < 2));
    if (!fs.length) return `<p class="none">No work windows flagged for ${state.stage === "all" ? "this day" : "this stage"}.</p>`;
    return `<ul class="flags">${fs.map((f) => {
      const r = state.rules[f.id];
      return `<li class="flag ${r.kind}"><span class="lbl">${esc(r.label)}.</span>${esc(flagText(f))}
        <details><summary>Why?</summary><p>Rule: ${esc(r.rule)}</p><p>Basis: ${esc(r.basis)}</p></details></li>`;
    }).join("")}</ul>`;
  }

  function renderToday() {
    const days = currentDays(), d = days[0];
    if (!d) {
      $("#today").innerHTML = `<h2 class="fail-h">This saved forecast has run out</h2><p class="none">It ended on ${esc(dateLong(state.loc.days[state.loc.days.length - 1].date))}. Connect to the internet to get the latest forecast.</p>${sourceLine([])}`;
      return;
    }
    const label = isTodayDate(d) ? "Today" : dayLabel(d);
    $("#today").innerHTML = `
      <p class="day-label">${esc(label)} · ${esc(dateLong(d.date))} · ${esc(state.loc.name)}</p>
      <div class="today-main">${icon(d.code)}<div><h2>${esc(daySummary(d))}</h2><p class="sub">High ${num(d.tmax)}°C, low ${num(d.tmin)}°C</p></div></div>
      <div class="facts">
        <div class="fact"><b>${mm(d.mm)} mm</b><span>rain</span></div>
        <div class="fact"><b>${num(d.prob)}%</b><span>rain ${esc(likely(d.prob))}</span></div>
        <div class="fact"><b>${num(d.rh)}%</b><span>humidity</span></div>
        <div class="fact"><b>${num(d.wind)}</b><span>wind km/h</span></div>
      </div>
      <h3 class="eyebrow">Work windows ${isTodayDate(d) ? "today" : esc(dateShort(d.date))}</h3>
      ${flagItems(d, isTodayDate(d))}
      ${sourceLine([d])}`;
  }

  function render48() {
    // Only hours from now on (a saved copy may be opened hours or days later).
    const nowKey = new Date().toLocaleString("sv-SE", { timeZone: "Africa/Nairobi" }).slice(0, 13).replace(" ", "T");
    const hs = (state.loc.hourly || []).filter((x) => x.t.slice(0, 13) >= nowKey);
    if (hs.length < 6) { $("#chart48").innerHTML = '<p class="none">No hourly forecast left in this saved copy. Connect to get the latest.</p>'; return; }
    const W = 480, H = 130, L = 26, R = 6, T = 8, B = 22, cw = (W - L - R) / hs.length;
    const max = Math.max(2, ...hs.map((x) => x.mm || 0));
    const top = Math.ceil(max);
    const y = (v) => T + (H - T - B) * (1 - v / top);
    let night = "", bars = "", ticks = "";
    hs.forEach((x, i) => {
      const h = Number(x.t.slice(11, 13)), xx = L + i * cw;
      if (h >= 19 || h < 6) night += `<rect class="night" x="${xx}" y="${T}" width="${cw + 0.5}" height="${H - T - B}"/>`;
      if (x.mm > 0) bars += `<rect class="bar" x="${xx + 1}" y="${y(x.mm)}" width="${Math.max(1, cw - 2)}" height="${y(0) - y(x.mm)}" opacity="${0.45 + 0.55 * Math.min(1, (x.p ?? 50) / 100)}"><title>${hr(h)}: ${x.mm} mm, ${x.p ?? "–"}% chance</title></rect>`;
      if (h % 6 === 0) {
        const lab = h === 0 ? dateShort(x.t.slice(0, 10)) : hr(h);
        ticks += `<text class="axis" x="${xx}" y="${H - 6}" text-anchor="middle">${esc(lab)}</text>`;
      }
    });
    const total = hs.reduce((s, x) => s + (x.mm || 0), 0);
    $("#chart48").innerHTML = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="Hourly rain for the next 48 hours, about ${mm(total)} mm in total">
      ${night}<line class="base" x1="${L}" x2="${W - R}" y1="${y(0)}" y2="${y(0)}"/>
      <text class="axis" x="${L - 4}" y="${y(top) + 8}" text-anchor="end">${top}</text><text class="axis" x="${L - 4}" y="${y(0)}" text-anchor="end">0</text>
      ${bars}${ticks}</svg>
      <p class="hint">About ${mm(total)} mm expected over the next ${hs.length} hours. Shaded bands are night; darker bars mean a higher chance.</p>`;
  }

  function renderWeek() {
    const ds = currentDays();
    if (!ds.length) { $("#week").innerHTML = '<li class="none">No days left in this saved forecast.</li>'; $("#week-src").innerHTML = ""; return; }
    const lo = Math.min(...ds.map((d) => d.tmin)), hi = Math.max(...ds.map((d) => d.tmax)), span = Math.max(1, hi - lo);
    $("#week").innerHTML = ds.map((d, i) => {
      const hNow = nowEATHour();
      const fs = state.ageH > HIDE_H ? [] : d.flags.filter(showFlag)
        .map((f) => (isTodayDate(d) && f.from_h != null && f.from_h <= hNow ? { ...f, from_h: hNow + 1 } : f))
        .filter((f) => !(f.to_h != null && f.to_h - f.from_h < 2));
      const left = ((d.tmin - lo) / span) * 100, width = ((d.tmax - d.tmin) / span) * 100;
      return `<li><div class="row">
        <div class="d"><b>${esc(dayLabel(d))}</b><span>${esc(dateShort(d.date))}</span></div>
        ${icon(d.code)}
        <div class="rain"><b>${mm(d.mm)} mm</b><span>${esc(likely(d.prob))} (${num(d.prob)}%)</span></div>
        <div class="temps"><span>${num(d.tmin)}°</span><span class="tbar"><i style="left:${left}%;width:${Math.max(4, width)}%"></i></span><span>${num(d.tmax)}°</span></div>
      </div>${fs.length ? `<div class="pills">${fs.map((f) => `<span class="pill ${state.rules[f.id].kind}" title="${esc(flagText(f))}">${esc(state.rules[f.id].label)}${f.from_h != null ? ` ${hr(f.from_h)}–${hr(f.to_h)}` : ""}</span>`).join("")}</div>` : ""}</li>`;
    }).join("");
    $("#week-src").innerHTML = sourceLine(ds);
  }

  function renderAccuracy() {
    const a = state.meta.accuracy || { n: 0 }, all = state.index.accuracy_all || { n: 0 };
    let body;
    if (a.n >= 5) {
      body = `<div class="stats">
        <div class="stat"><b>${a.rain_call_pct}%</b><span>rain / no-rain calls right</span></div>
        <div class="stat"><b>${num(a.mae_mm, 1)} mm</b><span>average rain error</span></div>
        <div class="stat"><b>${num(a.mae_tmax, 1)}°C</b><span>average high-temperature error</span></div></div>
        <p>${a.n} days scored for ${esc(state.loc.name)}, ${esc(dateShort(a.first))} to ${esc(dateShort(a.last))}: each day's forecast made the day before, compared with weather records (ERA5 reanalysis).${all.n ? ` Across all ${state.index.locations.length} places: ${all.rain_call_pct}% of rain calls right over ${all.n} place-days.` : ""}</p>`;
    } else {
      body = `<p>Building a track record. Every day the forecast for tomorrow is saved, then checked against weather records (ERA5 reanalysis) about six days later, once that data is published. Scores appear here after five days have been scored for this place${a.n ? ` (${a.n} so far)` : ""}.</p>`;
    }
    $("#accuracy").innerHTML = `<div class="card-head"><h2 id="acc-h">How good are these forecasts?</h2><span class="hint">last 30 days</span></div>${body}
      <p><a href="data/scores.json">All scores</a> · <a href="methods.html#accuracy">How scoring works</a></p>`;
  }

  /* ---------- share & print ---------- */
  function shareUrl() { const u = new URL(location.href); u.search = `?loc=${state.loc.id}`; u.hash = ""; return u.toString(); }
  function shareText() {
    const d = currentDays()[0];
    if (!d) return `Coffee weather for ${state.loc.name}:`;
    const fs = state.ageH > HIDE_H ? "" : d.flags.filter(showFlag).map((f) => state.rules[f.id].label).join(", ");
    return `Coffee weather for ${state.loc.name}, ${dateLong(d.date)}: ${daySummary(d).toLowerCase()}, ${num(d.tmin)}–${num(d.tmax)}°C.${fs ? ` Work windows: ${fs}.` : ""} (Forecast updated ${when(state.generatedAt)}.) 7-day forecast:`;
  }
  function updateShareLinks() { $("#wa").href = `https://wa.me/?text=${encodeURIComponent(shareText() + " " + shareUrl())}`; }
  async function share() {
    const data = { title: `Kahawa Advisory · ${state.loc.name}`, text: shareText(), url: shareUrl() };
    if (navigator.share) { try { await navigator.share(data); return; } catch { /* cancelled */ } }
    try { await navigator.clipboard.writeText(`${data.text} ${data.url}`); toast("Link copied"); }
    catch { toast("Copy this link: " + data.url); }
  }
  function toast(msg) { const t = $("#toast"); t.textContent = msg; t.hidden = false; clearTimeout(toast.t); toast.t = setTimeout(() => (t.hidden = true), 2600); }

  function renderPrint() {
    const l = state.loc, a = state.index.alerts || {};
    const alerts = (a.active || []).map((x) => `<div class="alertbox"><strong>KMD alert: ${esc(x.headline)}</strong><br>${esc(x.description)}<br>Areas: ${esc(x.areas.join("; "))}${x.expires ? `. Valid until ${esc(when(x.expires))}` : ""}</div>`).join("");
    const pdays = currentDays();
    const rows = pdays.map((d) => `<tr><td><strong>${esc(dayLabel(d))}</strong> ${esc(dateShort(d.date))}</td><td>${mm(d.mm)} mm (${esc(likely(d.prob))}, ${num(d.prob)}%)</td><td>${num(d.tmin)}–${num(d.tmax)}°C</td>
      <td>${state.ageH > HIDE_H ? "—" : esc(d.flags.filter(showFlag).map(flagText).join(" ")) || "—"}</td></tr>`).join("");
    $("#print-sheet").innerHTML = `<div class="sheet"><h1>Coffee weather: ${esc(l.name)}, ${esc(l.county)}</h1>
      <p class="lede">${pdays.length ? `Week from ${esc(dateLong(pdays[0].date))}. ` : ""}Updated ${esc(when(state.generatedAt))}. ${esc(REGION[l.region] || "")}. ${Number(l.elev).toLocaleString()} m.</p>
      ${alerts}<table><thead><tr><th>Day</th><th>Rain (chance)</th><th>Low–high</th><th>Work windows</th></tr></thead><tbody>${rows}</tbody></table>
      <p class="fine">Kahawa Advisory pilot. Model forecasts from Open-Meteo.com (CC BY 4.0); official alerts from the Kenya Meteorological Department. Work windows are provisional and describe the weather only. Follow official KMD alerts and the official spray programme. Online: ${esc(shareUrl())}</p></div>`;
  }

  window.addEventListener("online", () => state.loc && renderFreshness());
  window.addEventListener("offline", () => state.loc && renderFreshness());
  document.addEventListener("DOMContentLoaded", init);
})();
