"use strict";

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v === undefined || v === null || v === false) continue;
    if (k === "class") node.className = v;
    else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else node.setAttribute(k, v === true ? "" : v);
  }
  for (const c of children.flat()) {
    if (c === null || c === undefined) continue;
    node.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return node;
}

async function api(path, opts = {}) {
  const res = await fetch(path, opts);
  const isJson = (res.headers.get("content-type") || "").includes("json");
  const body = isJson ? await res.json() : await res.text();
  if (!res.ok) {
    let msg = body && body.detail ? body.detail : body;
    if (Array.isArray(msg)) msg = msg.map(d => `${(d.loc || []).slice(1).join(" › ")}: ${d.msg}`).join("; ");
    throw new Error(typeof msg === "string" ? msg : JSON.stringify(msg));
  }
  return body;
}
// replaceChildren() would print "null" for skipped optional parts, so drop them first.
const fill = (node, ...kids) => node.replaceChildren(...kids.flat().filter(k => k !== null && k !== undefined && k !== false));
const jsonOpts = (method, body) => ({ method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });

const fmt = (v, d = 4) => typeof v === "number" ? (Math.abs(v) >= 1e5 || (Math.abs(v) < 1e-3 && v !== 0) ? v.toExponential(3) : +v.toFixed(d)) : v;

/* ------------------------------------------------------------------ tabs */
function showTab(name) {
  $$(".sidebar button[data-tab]").forEach(b => b.classList.toggle("active", b.dataset.tab === name));
  $$(".tab").forEach(s => s.classList.toggle("active", s.id === name));
  if (name === "submissions") loadSubmissions();
  if (name === "settings") loadSettings();
  if (name === "needs" && !needsLoaded) loadNeeds();
}
$$(".sidebar button[data-tab]").forEach(b => b.addEventListener("click", () => showTab(b.dataset.tab)));

/* ------------------------------------------------------- current target */
// One target (position + context) flows from the viewer or a search into
// archive searches and submission forms.
const state = { file: null, hdu: null, pick: null };

function setTarget(t) {
  state.pick = { ...(state.pick || {}), ...t };
  const chip = $("#target-chip");
  fill(chip, el("span", { class: "label" }, "Target"),
    el("strong", {}, t.name || `${t.ra.toFixed(4)}, ${t.dec >= 0 ? "+" : ""}${t.dec.toFixed(4)}`),
    t.name ? el("span", { class: "muted" }, `${t.ra.toFixed(4)}, ${t.dec.toFixed(4)}`) : null);
  chip.classList.remove("hidden");
}

/* --------------------------------------------------------------- observe */
function dl(target, obj) {
  target.replaceChildren();
  for (const [k, v] of Object.entries(obj)) {
    if (v === undefined || v === null || v === "") continue;
    target.append(el("dt", {}, k), el("dd", {}, fmt(v)));
  }
  if (!target.children.length) target.append(el("dd", { class: "muted" }, "Nothing recorded"));
}

async function openFile(info) {
  state.file = info;
  $("#empty-observe").classList.add("hidden");
  $("#observe-body").classList.remove("hidden");
  $("#file-status").textContent = info.name;
  const sel = $("#hdu-select");
  sel.replaceChildren();
  let first = null;
  info.hdus.forEach(h => {
    sel.append(el("option", { value: h.index }, `${h.index} · ${h.name} · ${h.is_image ? h.shape.join(" × ") : h.type.replace("HDU", "")}`));
    if (first === null && h.is_image) first = h.index;
  });
  sel.value = first ?? 0;
  showHdu();
  refreshRecent();
}

const KEY_LABELS = { OBJECT: "Object", TELESCOP: "Telescope", INSTRUME: "Instrument", OBSERVER: "Observer", "DATE-OBS": "Date (UTC)",
  "MJD-OBS": "MJD", EXPTIME: "Exposure (s)", FILTER: "Filter", AIRMASS: "Airmass", BUNIT: "Units", GAIN: "Gain", "CCD-TEMP": "Sensor temp" };

function showHdu() {
  const h = state.file.hdus[+$("#hdu-select").value];
  state.hdu = h;
  const kf = {};
  for (const [k, v] of Object.entries(h.key_fields)) kf[KEY_LABELS[k] || k] = v;
  dl($("#key-fields"), kf);
  const stats = h.stats ? { Size: h.shape.join(" × ") + " px", Min: h.stats.min, Max: h.stats.max, Median: h.stats.median,
    Mean: h.stats.mean, "Std dev": h.stats.std, "Blank pixels": h.stats.nan_pixels }
    : (h.table ? { Rows: h.table.rows, Columns: h.table.columns.map(c => c.name).join(", ") } : {});
  dl($("#image-stats"), stats);
  if (h.wcs) {
    dl($("#wcs-info"), {
      Centre: h.wcs.center.hms,
      "Centre (deg)": `${h.wcs.center.ra.toFixed(5)}, ${h.wcs.center.dec.toFixed(5)}`,
      "Pixel scale": h.wcs.pixel_scale_arcsec && h.wcs.pixel_scale_arcsec.map(s => s.toFixed(3)).join(" × ") + " ″",
      "Field of view": h.wcs.fov_arcmin && h.wcs.fov_arcmin.map(s => s.toFixed(2)).join(" × ") + " ′",
    });
  } else dl($("#wcs-info"), { Status: "No sky calibration (WCS) in this header" });
  renderHeader();
  const img = $("#fits-image");
  $("#marker").style.display = "none";
  $("#pick-actions").classList.add("hidden");
  $("#cursor-readout").textContent = h.wcs ? "Click the image to read a pixel and its sky position." : "Click the image to read pixel values.";
  $("#image-wrap").classList.toggle("hidden", !h.is_image);
  $("#no-image").classList.toggle("hidden", h.is_image);
  if (h.is_image) img.src = `/api/fits/${state.file.id}/preview/${h.index}?stretch=${$("#stretch").value}`;
}

function renderHeader() {
  const q = $("#header-filter").value.trim().toUpperCase();
  const t = $("#header-table");
  t.replaceChildren(el("tr", {}, el("th", {}, "Keyword"), el("th", {}, "Value"), el("th", {}, "Comment")));
  for (const c of state.hdu.header) {
    if (q && !c.key.includes(q) && !String(c.value).toUpperCase().includes(q)) continue;
    t.append(el("tr", {}, el("td", {}, c.key), el("td", {}, c.value), el("td", { class: "muted" }, c.comment)));
  }
  for (const line of state.hdu.history) {
    if (!q || "HISTORY".includes(q)) t.append(el("tr", {}, el("td", {}, "HISTORY"), el("td", { colspan: 2 }, line)));
  }
}

async function uploadFile(f) {
  $("#empty-observe").classList.add("hidden");
  $("#observe-body").classList.remove("hidden");
  $("#file-status").textContent = `Reading ${f.name}…`;
  const fd = new FormData();
  fd.append("file", f);
  try { await openFile(await api("/api/fits", { method: "POST", body: fd })); }
  catch (err) { $("#file-status").textContent = `Couldn't open ${f.name}: ${err.message}`; }
}

$("#fits-input").addEventListener("change", e => { if (e.target.files[0]) uploadFile(e.target.files[0]); e.target.value = ""; });
$("#hdu-select").addEventListener("change", showHdu);
$("#stretch").addEventListener("change", showHdu);
$("#header-filter").addEventListener("input", renderHeader);

// Drag and drop anywhere in the window.
let dragDepth = 0;
window.addEventListener("dragenter", e => { e.preventDefault(); dragDepth++; $("#drop-overlay").classList.remove("hidden"); });
window.addEventListener("dragleave", () => { if (--dragDepth <= 0) { dragDepth = 0; $("#drop-overlay").classList.add("hidden"); } });
window.addEventListener("dragover", e => e.preventDefault());
window.addEventListener("drop", e => {
  e.preventDefault(); dragDepth = 0; $("#drop-overlay").classList.add("hidden");
  const f = e.dataTransfer.files[0];
  if (f) { showTab("observe"); uploadFile(f); }
});

async function refreshRecent() {
  const sel = $("#recent-files");
  const files = await api("/api/fits");
  sel.replaceChildren(el("option", { value: "" }, files.length ? "Recent files" : "No recent files"),
    ...files.map(f => el("option", { value: f.id }, `${f.name} · ${f.uploaded.slice(0, 16).replace("T", " ")}`)));
}
$("#recent-files").addEventListener("change", async e => {
  if (!e.target.value) return;
  await openFile(await api(`/api/fits/${e.target.value}`));
  e.target.value = "";
});

$("#fits-image").addEventListener("click", async e => {
  const h = state.hdu;
  if (!h || !h.is_image) return;
  const img = e.currentTarget, r = img.getBoundingClientRect();
  const [ny, nx] = h.shape.slice(-2);
  const fx = (e.clientX - r.left) / r.width, fy = (e.clientY - r.top) / r.height;
  const x = fx * nx - 0.5, y = (1 - fy) * ny - 0.5;      // FITS y runs bottom-up
  const m = $("#marker");
  m.style.left = `${fx * 100}%`; m.style.top = `${fy * 100}%`; m.style.display = "block";
  const p = await api(`/api/fits/${state.file.id}/pixel/${h.index}?x=${x.toFixed(2)}&y=${y.toFixed(2)}`);
  const kf = h.key_fields;
  const parts = [el("span", {}, `Pixel ${(x + 1).toFixed(1)}, ${(y + 1).toFixed(1)}`)];
  if (p.value !== undefined) parts.push(el("span", {}, `Value ${fmt(p.value)}`));
  if (p.ra !== undefined) {
    parts.push(el("strong", {}, p.hms));
    setTarget({
      ra: p.ra, dec: p.dec, name: null,
      time: kf["DATE-OBS"] || (kf["MJD-OBS"] ? String(kf["MJD-OBS"]) : ""),
      instrument: [kf.TELESCOP, kf.INSTRUME].filter(Boolean).join(" / "),
      filter: kf.FILTER, exptime: kf.EXPTIME, object: kf.OBJECT, file: state.file.name,
    });
  }
  $("#cursor-readout").replaceChildren(...parts);
  $("#pick-actions").classList.toggle("hidden", p.ra === undefined);
});

$("#pick-lookup").addEventListener("click", () => {
  const f = $("#explore-form");
  f.q.value = `${state.pick.ra.toFixed(6)} ${state.pick.dec.toFixed(6)}`;
  showTab("explore");
  f.requestSubmit();
});
$("#pick-report").addEventListener("click", () => { showTab("submit"); pickKind("general"); });

/* --------------------------------------------------------------- explore */
let agencies = [];
let userSettings = null;

function enabled(id) { return userSettings.enabled_sources.includes(id); }

async function toggleSource(id, on) {
  const set = new Set(userSettings.enabled_sources);
  on ? set.add(id) : set.delete(id);
  userSettings = await api("/api/settings", jsonOpts("PUT", { enabled_sources: [...set] }));
  renderAgencies();
}

function renderAgencies() {
  const host = $("#agencies");
  const prior = new Map($$(".source-results", host).map(n => [n.dataset.source, n]));
  host.replaceChildren();
  for (const a of agencies) {
    const allOn = a.sources.every(s => enabled(s.id)), anyOn = a.sources.some(s => enabled(s.id));
    const sw = el("input", { type: "checkbox", class: "switch", checked: anyOn, title: `Use ${a.name} data` });
    sw.addEventListener("change", async () => {
      const set = new Set(userSettings.enabled_sources);
      a.sources.forEach(s => sw.checked ? set.add(s.id) : set.delete(s.id));
      userSettings = await api("/api/settings", jsonOpts("PUT", { enabled_sources: [...set] }));
      renderAgencies();
    });
    const section = el("section", { class: `agency panel ${anyOn ? "" : "off"}`, "data-agency": a.id },
      el("header", {},
        el("div", { class: "agency-title" }, el("span", { class: `badge ${a.id}` }, a.name), el("p", { class: "muted" }, a.blurb)),
        el("label", { class: "switch-label" }, sw, el("span", {}, anyOn ? (allOn ? "On" : "Partly on") : "Off"))),
      el("div", { class: "chips" }, a.sources.map(s => {
        const c = el("button", { type: "button", class: `chip ${enabled(s.id) ? "on" : ""}`, title: s.what, "aria-pressed": enabled(s.id) ? "true" : "false" },
          el("span", { class: "dot" }), s.name);
        c.addEventListener("click", () => toggleSource(s.id, !enabled(s.id)));
        return c;
      })));
    if (a.id === "nasa" && enabled("smallbody")) {
      const f = el("form", { class: "inline-search" },
        el("input", { name: "designation", placeholder: "Asteroid or comet, e.g. Ceres, 2024 YR4, 1P", required: true }),
        el("button", {}, "Look up orbit"));
      f.addEventListener("submit", e => {
        e.preventDefault();
        runSource(section, { id: "smallbody", name: "JPL Small-Body Database" }, `/api/lookup/smallbody?designation=${encodeURIComponent(f.designation.value)}`);
      });
      section.append(f);
    }
    const results = el("div", { class: "agency-results" });
    for (const s of a.sources) if (prior.has(s.id) && enabled(s.id)) results.append(prior.get(s.id));
    section.append(results);
    host.append(section);
  }
}

function runSource(section, s, url) {
  const results = $(".agency-results", section);
  let slot = $(`.source-results[data-source="${s.id}"]`, results);
  const fresh = el("div", { class: "source-results", "data-source": s.id },
    el("h4", {}, s.name), el("div", { class: "loading" }, el("span", { class: "spinner" }), "Searching…"));
  slot ? slot.replaceWith(fresh) : results.append(fresh);
  api(url).then(d => {
    fresh.replaceChildren(el("h4", {}, s.name, " ", el("small", {}, countLabel(d))),
      d.object ? smallBodyCard(d) : resultTable(d, s.id));
  }).catch(err => fresh.replaceChildren(el("h4", {}, s.name), el("p", { class: "error-text" }, err.message)));
}

const countLabel = d => d.object ? "" : `${(d.rows || []).length} result${(d.rows || []).length === 1 ? "" : "s"}`;

const PREFERRED = {
  simbad: ["main_id", "otype", "V", "sep_arcsec", "ra", "dec"],
  gaia: ["source_id", "sep_arcsec", "phot_g_mean_mag", "bp_rp", "parallax", "pmra", "pmdec", "phot_variable_flag"],
  mast: ["obs_collection", "instrument_name", "filters", "target_name", "t_exptime", "dataproduct_type", "dataURL"],
};

function resultTable(data, sourceId) {
  const rows = data.rows || [];
  if (!rows.length) return el("p", { class: "muted" }, "Nothing found in this area.");
  const keys = Object.keys(rows[0]);
  const cols = (PREFERRED[sourceId] || []).filter(c => keys.includes(c));
  const finalCols = cols.length ? cols : keys;
  const t = el("table", { class: "data" }, el("tr", {}, finalCols.map(c => el("th", {}, c.replace(/_/g, " ")))));
  for (const r of rows) {
    t.append(el("tr", {}, finalCols.map(c => {
      const v = r[c];
      if (typeof v === "string" && /^https:\/\//.test(v)) return el("td", {}, el("a", { href: v, target: "_blank", rel: "noopener" }, "open"));
      if (typeof v === "string" && v.startsWith("mast:")) return el("td", {}, el("a", { href: `https://mast.stsci.edu/api/v0.1/Download/file?uri=${encodeURIComponent(v)}`, target: "_blank", rel: "noopener" }, "download"));
      return el("td", {}, v === null || v === undefined ? "" : fmt(v));
    })));
  }
  return el("div", { class: "scroll" }, t);
}

function smallBodyCard(d) {
  const box = el("div", { class: "smallbody" }, el("h3", {}, d.object.fullname));
  dl(box.appendChild(el("dl", { class: "facts" })), {
    Kind: d.object.kind, "Orbit class": d.object.orbit_class && d.object.orbit_class.name,
    "Near-Earth object": d.object.neo ? "Yes" : "No", "Potentially hazardous": d.object.pha ? "Yes" : "No",
    "Orbit epoch (JD)": d.orbit.epoch, "Orbit quality (0 best, 9 worst)": d.orbit.condition_code, "Observations used": d.orbit.n_obs_used,
  });
  const rows = Object.entries(d.orbit.elements).map(([k, v]) => ({ element: k, description: v.title, value: v.value, units: v.units }));
  box.append(resultTable({ rows }));
  const ph = Object.entries(d.physical).map(([k, v]) => ({ parameter: k, description: v.title, value: v.value, units: v.units }));
  if (ph.length) box.append(resultTable({ rows: ph }));
  return box;
}

$("#explore-form").addEventListener("submit", async e => {
  e.preventDefault();
  const f = e.target, banner = $("#resolved");
  banner.classList.remove("hidden");
  banner.replaceChildren(el("span", { class: "spinner" }), "Finding position…");
  let pos;
  try { pos = await api(`/api/resolve?q=${encodeURIComponent(f.q.value)}`); }
  catch (err) { banner.replaceChildren(el("span", { class: "error-text" }, err.message)); return; }
  setTarget({ ra: pos.ra, dec: pos.dec, name: pos.name, time: "", instrument: "", exptime: null, object: "", file: "" });
  fill(banner, el("span", { class: "label" }, "Searching around"),
    el("strong", {}, pos.name || "Position"), el("span", { class: "mono" }, `RA ${pos.ra.toFixed(5)}°  Dec ${pos.dec >= 0 ? "+" : ""}${pos.dec.toFixed(5)}°`),
    pos.simbad && pos.simbad.otype ? el("span", { class: "muted" }, `SIMBAD type ${pos.simbad.otype}`) : null,
    el("span", { class: "muted" }, `within ${f.radius.value}″`));
  const q = `ra=${pos.ra}&dec=${pos.dec}&radius=${f.radius.value}`;
  $$(".agency-results").forEach(r => r.replaceChildren());
  for (const a of agencies) {
    const section = $(`.agency[data-agency="${a.id}"]`);
    for (const s of a.sources) {
      if (!enabled(s.id) || !s.kind.includes("cone")) continue;
      runSource(section, s, `/api/lookup/${s.id}?${q}`);
    }
  }
  if (!userSettings.enabled_sources.length) banner.append(el("span", { class: "error-text" }, "All sources are switched off."));
});

async function initExplore() {
  [agencies, userSettings] = await Promise.all([api("/api/sources"), api("/api/settings")]);
  $("#explore-form").radius.value = userSettings.default_radius_arcsec;
  renderAgencies();
}

/* -------------------------------------------------------------- settings */
async function loadSettings() {
  userSettings = await api("/api/settings");
  const list = $("#settings-source-list");
  list.replaceChildren(...agencies.map(a => el("fieldset", { class: "source-group" }, el("legend", {}, a.name),
    a.sources.map(s => el("label", { class: "check" },
      el("input", { type: "checkbox", name: "src", value: s.id, checked: enabled(s.id) }),
      el("span", {}, el("strong", {}, s.name), el("small", { class: "muted" }, s.what)))))));
  $("#settings-sources").default_radius_arcsec.value = userSettings.default_radius_arcsec;
  const m = $("#settings-email"), smtp = userSettings.smtp;
  for (const k of ["host", "port", "tls", "user", "from"]) m.elements[k].value = smtp[k] ?? "";
  m.password.value = "";
  const u = $("#settings-updates");
  u.update_repo.value = userSettings.update_repo || "";
  u.auto_check_updates.checked = !!userSettings.auto_check_updates;
  $(".pw-state", m).textContent = smtp.password_saved ? "(saved in your system keychain)" : "";
}

function flash(form, text) {
  const s = $(".saved", form);
  s.textContent = text;
  setTimeout(() => { s.textContent = ""; }, 2500);
}

$("#settings-sources").addEventListener("submit", async e => {
  e.preventDefault();
  const f = e.target;
  userSettings = await api("/api/settings", jsonOpts("PUT", {
    enabled_sources: $$("input[name=src]:checked", f).map(i => i.value),
    default_radius_arcsec: Number(f.default_radius_arcsec.value),
  }));
  $("#explore-form").radius.value = userSettings.default_radius_arcsec;
  renderAgencies();
  flash(f, "Saved");
});

$("#settings-email").addEventListener("submit", async e => {
  e.preventDefault();
  const f = e.target;
  const body = { smtp: { host: f.host.value.trim(), port: Number(f.port.value) || 587, tls: f.tls.value, user: f.user.value.trim(), from: f.from.value.trim() } };
  if (f.password.value) body.smtp_password = f.password.value;
  try {
    userSettings = await api("/api/settings", jsonOpts("PUT", body));
    appConfig = await api("/api/config");
    f.password.value = "";
    $(".pw-state", f).textContent = userSettings.smtp.password_saved ? "(saved in your system keychain)" : "";
    flash(f, "Saved");
  } catch (err) { flash(f, err.message); }
});

/* ---------------------------------------------------------------- submit */
let destinations = {};
let appConfig = { email_enabled: false };
const REMEMBER = ["contact_email", "submitter_name", "submitter_institution", "observers", "measurers", "observatory_code",
  "reporter", "reporting_group", "discovery_data_source", "observer_name", "observer_code", "reporter_name", "reporter_affiliation"];

async function initSubmit() {
  [destinations, appConfig] = await Promise.all([api("/api/submissions/destinations"), api("/api/config")]);
  const picker = $("#kind-picker");
  for (const [kind, d] of Object.entries(destinations)) {
    picker.append(el("button", { type: "button", class: "panel", "data-kind": kind, onclick: () => pickKind(kind) },
      el("span", { class: `kind-icon ${kind}` }, { mpc: "☄", tns: "✶", aavso: "◐", general: "✉" }[kind]),
      el("strong", {}, d.agency), el("span", { class: "muted" }, d.for), el("small", {}, d.file)));
  }
  pickKind("general");
}

function addRow(list) {
  const row = $(`#${list.dataset.row}`).content.firstElementChild.cloneNode(true);
  $(".del-row", row).addEventListener("click", () => { if (list.children.length > 1) row.remove(); });
  list.append(row);
  return row;
}

function pickKind(kind) {
  $$("#kind-picker button").forEach(b => b.classList.toggle("active", b.dataset.kind === kind));
  const form = $(`#tpl-${kind}`).content.firstElementChild.cloneNode(true);
  form.classList.add("panel");
  $$(".obs-list", form).forEach(list => {
    addRow(list);
    $(".add-row", list.parentElement).addEventListener("click", () => addRow(list));
  });
  form.addEventListener("submit", onSubmit);
  $("#form-host").replaceChildren(form);
  $("#submit-result").replaceChildren();
  const saved = JSON.parse(localStorage.getItem("astro-contact") || "{}");
  for (const [k, v] of Object.entries(saved)) $$(`[name="${k}"]`, form).forEach(i => { if (i.closest(".obs-list") === null) i.value = v; });
  if (state.pick) prefillFrom(form, state.pick);
}

function rememberContact(form) {
  // Kept only in this browser, so each person sharing the app keeps their own details.
  const saved = JSON.parse(localStorage.getItem("astro-contact") || "{}");
  for (const n of REMEMBER) { const i = form.elements[n]; if (i && i.value) saved[n] = i.value; }
  localStorage.setItem("astro-contact", JSON.stringify(saved));
}

function prefillFrom(form, p) {
  const set = (name, v) => { $$(`[name="${name}"]`, form).forEach(i => { if (!i.value && v !== undefined && v !== null && v !== "") i.value = v; }); };
  if (p.ra !== undefined) { set("ra", p.ra.toFixed(6)); set("dec", p.dec.toFixed(6)); }
  set("obs_time", p.time); set("discovery_time", p.time);
  set("instrument", p.instrument); set("exptime_s", p.exptime);
  set("data_files", p.file);
  const label = p.name || p.object;
  if (label) { set("star_id", label); set("internal_name", label); set("title", `Finding near ${label}`); }
}

function readInputs(container, skip) {
  const obj = {};
  for (const i of $$("input, select, textarea", container)) {
    if (skip && skip.some(s => s.contains(i))) continue;
    let v;
    if (i.type === "checkbox") v = i.checked;
    else if (i.value.trim() === "") continue;
    else if (i.type === "number") v = Number(i.value);
    else if (i.hasAttribute("data-list")) v = i.value.split(",").map(s => s.trim()).filter(Boolean);
    else v = i.value.trim();
    obj[i.name] = v;
  }
  return obj;
}

function serialize(form) {
  const nested = [...$$(".obs-list", form), ...$$("fieldset[data-group]", form)];
  const data = readInputs(form, nested);
  for (const list of $$(".obs-list", form)) data[list.dataset.name] = [...list.children].map(r => readInputs(r));
  for (const fs of $$("fieldset[data-group]", form)) {
    const g = readInputs(fs);
    const filled = Object.keys(g).filter(k => !["filter_name"].includes(k));
    if (fs.hasAttribute("data-optional") && !filled.length) continue;
    data[fs.dataset.group] = g;
  }
  return data;
}

async function onSubmit(e) {
  e.preventDefault();
  const form = e.target, kind = form.dataset.kind, out = $("#submit-result");
  out.replaceChildren(el("p", { class: "muted" }, "Building…"));
  rememberContact(form);
  try {
    const rec = await api(`/api/submissions/${kind}`, {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(serialize(form)),
    });
    out.replaceChildren(submissionView(rec));
    out.scrollIntoView({ behavior: "smooth" });
  } catch (err) {
    out.replaceChildren(el("div", { class: "result panel error" }, el("h3", {}, "Please check the form"), el("p", {}, err.message)));
  }
}

function submissionView(rec) {
  const d = rec.destination;
  const status = el("small", { class: "status" }, rec.status);
  const box = el("div", { class: "result panel" },
    el("h3", {}, rec.title, " ", status),
    el("p", {}, el("strong", {}, `Send to ${d.agency}: `), d.how),
    el("div", { class: "row" },
      el("a", { class: "button", href: `/api/submissions/${rec.id}/download` }, `Download ${rec.filename}`),
      d.url ? el("a", { class: "button", href: d.url, target: "_blank", rel: "noopener" }, "Open submission page") : null,
      d.docs ? el("a", { href: d.docs, target: "_blank", rel: "noopener" }, "Format documentation") : null,
      el("button", { type: "button", onclick: async () => { await api(`/api/submissions/${rec.id}/status`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ status: "submitted" }) }); status.textContent = "submitted"; loadSubmissions(); } }, "Mark as submitted")),
    emailPanel(rec, status),
    el("pre", {}, rec.content));
  return box;
}

function emailPanel(rec, statusEl) {
  const d = rec.destination, isMpc = rec.kind === "mpc";
  const contact = rec.form.contact_email;
  const panel = el("details", { class: "email-panel", open: true }, el("summary", {}, "Send by email"));
  const to = el("input", { type: "text", value: d.email || "", placeholder: "agency or colleague addresses, comma separated" });
  const cc = el("input", { type: "checkbox", checked: true });
  const note = el("textarea", { placeholder: "Optional covering note" });
  const fitsBox = el("div", { class: "fits-picks" });
  const out = el("p", { class: "muted" });

  panel.append(
    el("label", {}, "To", to),
    el("label", { class: "inline" }, cc, ` Copy me (${contact}). Replies always go to this address.`));
  if (isMpc) {
    panel.append(el("p", { class: "muted" }, "The MPC reads the email body as the observation file, so this sends the file alone with no note or attachments."));
  } else {
    panel.append(el("label", {}, "Note", note), el("div", {}, el("span", { class: "muted" }, "Attach FITS files:"), fitsBox));
    api("/api/fits").then(files => {
      if (!files.length) fitsBox.append(el("span", { class: "muted" }, " none uploaded"));
      for (const f of files) {
        fitsBox.append(el("label", { class: "inline" }, el("input", { type: "checkbox", value: f.id }), ` ${f.name} (${(f.size / 1048576).toFixed(1)} MB)`));
      }
    });
  }
  if (rec.kind === "tns" || rec.kind === "aavso") {
    panel.append(el("p", { class: "muted" }, `${d.agency} takes reports through its website, not by email. Email is useful for sharing the file with a colleague or your team first.`));
  }

  const recipients = () => to.value.split(/[,;\s]+/).map(s => s.trim()).filter(Boolean);
  const mailto = () => {
    const body = isMpc ? rec.content : `${note.value ? note.value + "\n\n" : ""}Please find attached: ${rec.title}. Download the file from the app and attach it before sending.\n\nContact: ${contact}`;
    const q = new URLSearchParams({ subject: `${rec.kind.toUpperCase()} submission: ${rec.title}`, body, ...(cc.checked ? { cc: contact } : {}) });
    return `mailto:${recipients().join(",")}?${q.toString().replace(/\+/g, "%20")}`;
  };

  const send = el("button", { type: "button", class: "primary" }, "Send email");
  const mailApp = el("a", { class: "button", href: "#" }, "Open in my mail app");
  mailApp.addEventListener("click", e => { mailApp.href = mailto(); });
  let armed = false;
  send.addEventListener("click", async () => {
    const r = recipients();
    if (!r.length) { out.textContent = "Add at least one recipient."; return; }
    if (!armed) {
      armed = true;
      send.textContent = `Confirm: send to ${r.join(", ")}`;
      out.textContent = "Emails can't be recalled once sent. Check the recipients, then confirm.";
      return;
    }
    send.disabled = true; out.textContent = "Sending…";
    try {
      const res = await api(`/api/submissions/${rec.id}/email`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ to: r, cc_self: cc.checked, note: isMpc ? null : (note.value || null), confirm: true,
          fits_ids: $$("input:checked", fitsBox).map(i => i.value) }),
      });
      out.textContent = `Sent to ${res.to.join(", ")} with ${res.attachments.join(", ")}.`;
      statusEl.textContent = "submitted";
      loadSubmissions();
    } catch (err) {
      out.textContent = err.message;
      send.disabled = false;
    }
    armed = false; send.textContent = "Send email";
  });
  to.addEventListener("input", () => { armed = false; send.textContent = "Send email"; });

  const actions = el("div", { class: "row" }, mailApp);
  if (appConfig.email_enabled) actions.prepend(send);
  else actions.append(el("span", { class: "muted" }, "To send directly from the app, add your mail account in Settings. Until then, your mail app opens with the message filled in; attach the downloaded file there."));
  panel.append(actions, out);
  if (rec.emails && rec.emails.length) {
    panel.append(el("p", { class: "muted" }, "Already emailed: ", rec.emails.map(m => `${m.sent.slice(0, 16).replace("T", " ")} to ${m.recipients}`).join("; ")));
  }
  return panel;
}

/* ------------------------------------------------------------ submissions */
async function loadSubmissions() {
  const rows = await api("/api/submissions");
  const t = $("#sub-table");
  t.replaceChildren(el("tr", {}, ["Created", "Agency", "Title", "Status", ""].map(h => el("th", {}, h))));
  if (!rows.length) t.append(el("tr", {}, el("td", { colspan: 5, class: "muted" }, "No submissions yet.")));
  for (const r of rows) {
    t.append(el("tr", {},
      el("td", {}, r.created.slice(0, 16).replace("T", " ")),
      el("td", {}, (destinations[r.kind] || {}).agency || r.kind),
      el("td", {}, r.title), el("td", {}, el("span", { class: `status ${r.status.replace(/\s+/g, "-")}` }, r.status)),
      el("td", {}, el("button", { type: "button", onclick: async () => $("#sub-detail").replaceChildren(submissionView(await api(`/api/submissions/${r.id}`))) }, "Open"))));
  }
}


/* ----------------------------------------------------------- help wanted */
let needsLoaded = false;

const NEED_COLUMNS = {
  scout: [["designation", "Temp. designation"], ["neo_score", "NEO %"], ["pha_score", "Hazardous %"], ["impact_rating", "Impact rating"],
    ["ra", "RA (h:m)"], ["dec", "Dec (°)"], ["vmag", "V mag"], ["uncertainty_arcmin", "Uncertainty (′)"], ["arc_days", "Arc (d)"], ["updated", "Updated"]],
  esa_risk: [["designation", "Asteroid"], ["diameter_m", "Diameter (m)"], ["max_risk_date", "Possible impact"], ["impact_prob_max", "Impact prob."],
    ["palermo_max", "Palermo"], ["torino", "Torino"], ["years", "Years"]],
};

function openMpcFor(designation, type) {
  showTab("submit");
  pickKind("mpc");
  const row = $("#form-host .obs-row");
  row.querySelector("[name=designation]").value = designation;
  row.querySelector("[name=designation_type]").value = type;
}

function needTable(feed, data) {
  const cols = NEED_COLUMNS[feed.id];
  const rows = data.rows || [];
  if (!rows.length) return el("p", { class: "muted" }, "The list is empty right now.");
  const t = el("table", { class: "data" }, el("tr", {}, cols.map(([, label]) => el("th", {}, label)), el("th", {}, "")));
  for (const r of rows) {
    const report = el("button", { type: "button" }, "Report observations");
    report.addEventListener("click", () => openMpcFor(r.designation, feed.id === "scout" ? "trkSub" : "provID"));
    const actions = [report];
    if (feed.id === "esa_risk") {
      const orbit = el("button", { type: "button" }, "Orbit");
      orbit.addEventListener("click", () => {
        showTab("explore");
        const nasa = $('.agency[data-agency="nasa"]');
        const f = nasa && $(".inline-search", nasa);
        if (f) { f.designation.value = r.designation.split(" ")[0]; f.requestSubmit(); }
      });
      actions.push(orbit);
    }
    t.append(el("tr", { class: r.impact_rating > 0 || r.torino > 0 ? "flag" : "" },
      cols.map(([k]) => el("td", {}, r[k] === null || r[k] === undefined ? "" : fmt(r[k]))),
      el("td", { class: "actions" }, actions)));
  }
  return el("div", { class: "scroll" }, t);
}

async function loadNeeds() {
  needsLoaded = true;
  const host = $("#needs-list");
  const feeds = await api("/api/needs");
  host.replaceChildren();
  for (const f of feeds) {
    const body = el("div", { class: "need-body" });
    const submit = el("button", { type: "button", class: "primary" }, f.submit === "general" ? "Write a report" : `Open ${destinations[f.submit].agency} form`);
    submit.addEventListener("click", () => { showTab("submit"); pickKind(f.submit); });
    host.append(el("section", { class: "panel need" },
      el("header", {},
        el("div", {}, el("span", { class: "need-agency" }, f.agency), el("h2", {}, f.title),
          f.live ? el("span", { class: "live" }, el("span", { class: "dot" }), "Live list") : null),
        submit),
      el("div", { class: "need-text" },
        el("p", {}, el("strong", {}, "Why it matters. "), f.why),
        el("p", {}, el("strong", {}, "How to help. "), f.how),
        el("p", { class: "links" }, f.links.map(l => el("a", { href: l.url, target: "_blank", rel: "noopener" }, `${l.label} ↗`)))),
      body));
    if (f.live) {
      body.append(el("div", { class: "loading" }, el("span", { class: "spinner" }), "Fetching the current list…"));
      api(`/api/needs/${f.id}`)
        .then(d => fill(body, el("p", { class: "muted small" }, `${d.rows.length} objects${d.updated ? ` · ${d.updated}` : ""}`), needTable(f, d)))
        .catch(err => fill(body, el("p", { class: "error-text" }, err.message)));
    }
  }
}
$("#needs-refresh").addEventListener("click", loadNeeds);

/* --------------------------------------------------------------- updates */
function showUpdate(info, target) {
  const banner = $("#update-banner");
  const notes = info.notes ? el("details", {}, el("summary", {}, "What's new"), el("pre", { class: "notes" }, info.notes)) : null;
  const status = el("span", { class: "muted" });
  const action = el("button", { type: "button", class: "primary" }, "Download and install");
  action.addEventListener("click", () => runUpdate(action, status));
  const parts = [el("span", { class: "label" }, "Update"), el("strong", {}, `Version ${info.latest} is available`),
    el("span", { class: "muted" }, `You have ${info.current}`)];
  let actions;
  if (info.can_install) actions = action;
  else if (!info.packaged) actions = el("span", { class: "muted" }, "Running from source: run git pull, then restart.");
  else actions = el("a", { href: info.url, target: "_blank", rel: "noopener" }, "Open the release page");
  const body = el("div", { class: "update-body" }, el("div", { class: "update-line" }, parts, actions, status), notes);
  fill(target, body);
  if (target === banner) {
    const close = el("button", { type: "button", class: "close", title: "Hide" }, "✕");
    close.addEventListener("click", () => banner.classList.add("hidden"));
    $(".update-line", body).append(close);
    banner.classList.remove("hidden");
  }
}

async function runUpdate(btn, status) {
  btn.disabled = true;
  try {
    await api("/api/update/download", { method: "POST" });
    for (;;) {
      const st = await api("/api/update/status");
      if (st.state === "downloading") {
        status.textContent = st.total ? `Downloading ${Math.round(100 * st.done / st.total)}%` : "Downloading…";
        await new Promise(r => setTimeout(r, 500));
        continue;
      }
      if (st.state === "error") throw new Error(st.error);
      break;
    }
    status.textContent = "Installing. The app will close and reopen in a few seconds.";
    await api("/api/update/install", { method: "POST" });
  } catch (err) {
    status.textContent = err.message;
    btn.disabled = false;
  }
}

async function checkUpdates(quiet) {
  const detail = $("#update-detail");
  if (!quiet) fill(detail, el("p", { class: "loading" }, el("span", { class: "spinner" }), "Checking GitHub…"));
  try {
    const info = await api("/api/update/check");
    if (info.available) { showUpdate(info, quiet ? $("#update-banner") : detail); return; }
    if (!quiet) fill(detail, el("p", { class: "muted" }, `You're up to date (latest release is ${info.latest}).`));
  } catch (err) {
    if (!quiet) fill(detail, el("p", { class: "error-text" }, err.message));
  }
}

$("#settings-updates").addEventListener("submit", async e => {
  e.preventDefault();
  const f = e.target;
  userSettings = await api("/api/settings", jsonOpts("PUT", { update_repo: f.update_repo.value.trim(), auto_check_updates: f.auto_check_updates.checked }));
  flash(f, "Saved");
});
$("#check-updates").addEventListener("click", () => checkUpdates(false));

(async function init() {
  await Promise.all([initExplore(), initSubmit(), refreshRecent()]);
  $("#app-version").textContent = appConfig.version;
  if (userSettings.auto_check_updates && userSettings.update_repo) checkUpdates(true);
})();
