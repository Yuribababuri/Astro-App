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
let toastTimer;
// Any script error is shown and written to the app's log file, so problems
// on someone else's PC can be diagnosed.
function reportError(err) {
  const msg = String((err && (err.stack || err.message)) || err);
  console.error(msg);
  fetch("/api/client-error", jsonOpts("POST", { message: msg.slice(0, 4000) })).catch(() => {});
}
addEventListener("error", e => { reportError(e.error || e.message); toast(`Something went wrong: ${e.message}`); });
addEventListener("unhandledrejection", e => { reportError(e.reason); toast(`Something went wrong: ${(e.reason && e.reason.message) || e.reason}`); });

function toast(text) {
  const t = $("#toast");
  t.textContent = text;
  t.classList.add("show");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => t.classList.remove("show"), 1400);
}

async function copyText(text) {
  try { await navigator.clipboard.writeText(text); }
  catch {
    const ta = el("textarea", { style: "position:fixed;opacity:0" }, text);
    document.body.append(ta); ta.select(); document.execCommand("copy"); ta.remove();
  }
  toast(`Copied ${text.length > 40 ? text.slice(0, 40) + "…" : text}`);
}

// A value with a one-click copy button next to it.
function copyable(text, display) {
  const btn = el("button", { type: "button", class: "copy-btn", title: `Copy ${text}`, "aria-label": `Copy ${text}` });
  btn.innerHTML = '<svg viewBox="0 0 24 24"><rect x="8" y="8" width="12" height="12" rx="2"/><path d="M16 8V5a1 1 0 0 0-1-1H5a1 1 0 0 0-1 1v10a1 1 0 0 0 1 1h3"/></svg>';
  btn.addEventListener("click", e => { e.stopPropagation(); copyText(String(text)); });
  return el("span", { class: "copyable" }, el("span", {}, display ?? text), btn);
}
const COPY_COLUMNS = new Set(["designation", "main_id", "source_id", "target_name", "obs_id", "pl_name", "hostname",
  "catalog", "oid", "element", "parameter"]);

const jsonOpts = (method, body) => ({ method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });

const fmt = (v, d = 4) => typeof v === "number" ? (Math.abs(v) >= 1e5 || (Math.abs(v) < 1e-3 && v !== 0) ? v.toExponential(3) : +v.toFixed(d)) : v;

/* ------------------------------------------------------------------ tabs */
function showTab(name) {
  $$(".sidebar button[data-tab]").forEach(b => b.classList.toggle("active", b.dataset.tab === name));
  $$(".tab").forEach(s => s.classList.toggle("active", s.id === name));
  if (name === "submissions") loadSubmissions();
  if (name === "settings") loadSettings();
  if (name === "needs" && !needsLoaded) loadNeeds();
  if (name === "motion") loadFrameList();
}
$$(".sidebar button[data-tab]").forEach(b => b.addEventListener("click", () => showTab(b.dataset.tab)));

/* ------------------------------------------------------- current target */
// One target (position + context) flows from the viewer or a search into
// archive searches and submission forms.
const state = { file: null, hdu: null, pick: null };

function setTarget(t) {
  state.pick = { ...(state.pick || {}), ...t };
  const chip = $("#target-chip");
  const coords = `${t.ra.toFixed(6)} ${t.dec >= 0 ? "+" : ""}${t.dec.toFixed(6)}`;
  fill(chip, el("span", { class: "label" }, "Target"),
    t.name ? el("strong", {}, copyable(t.name)) : null,
    el("span", { class: t.name ? "muted" : "" }, copyable(coords)));
  const zf = $("#ztf-form");
  if (zf) { zf.ra.value = t.ra.toFixed(6); zf.dec.value = t.dec.toFixed(6); }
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
    t.append(el("tr", {}, el("td", {}, c.key), el("td", {}, c.value === "" || c.value === null ? "" : copyable(String(c.value))), el("td", { class: "muted" }, c.comment)));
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
    parts.push(el("strong", {}, copyable(p.hms)), copyable(`${p.ra.toFixed(6)} ${p.dec.toFixed(6)}`));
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
  alerts_ztf: ["oid", "class", "probability", "detections", "last_mjd", "first_mjd"],
  alerts_lsst: ["oid", "class", "probability", "detections", "last_mjd", "first_mjd"],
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
      if (COPY_COLUMNS.has(c) && v !== null && v !== undefined && v !== "") {
        const cell = el("td", {}, copyable(String(v).replace(/\s+/g, " ").trim()));
        if (c === "oid" && (sourceId === "alerts_ztf" || sourceId === "alerts_lsst")) {
          const view = el("button", { type: "button", class: "mini" }, "View stamps");
          view.addEventListener("click", () => openAlert(sourceId === "alerts_ztf" ? "ztf" : "lsst", String(v)));
          cell.append(view);
        }
        return cell;
      }
      return el("td", {}, v === null || v === undefined ? "" : fmt(v));
    })));
  }
  return el("div", { class: "scroll" }, t);
}

function smallBodyCard(d) {
  const box = el("div", { class: "smallbody" }, el("h3", {}, copyable(d.object.fullname)));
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
  try { applyAppearance(userSettings.appearance || {}); }
  catch (err) { console.error("appearance", err); }  // looks are optional; never block the app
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
  renderAppearanceSettings();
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
    rec.kind === "mpc" ? mpcPanel(rec, status) : null,
    emailPanel(rec, status),
    el("pre", {}, rec.content));
  return box;
}

// ADES reports go to the MPC by HTTPS upload; it doesn't take them by email.
function mpcPanel(rec, statusEl) {
  const panel = el("details", { class: "email-panel", open: true }, el("summary", {}, "Send to the Minor Planet Center"));
  const type = el("select", {});
  api("/api/mpc/object-types").then(types => {
    for (const [v, label] of Object.entries(types)) type.append(el("option", { value: v }, label));
  });
  const ack = el("input", { type: "text", maxlength: 80, value: rec.title.slice(0, 80) });
  const reply = el("pre", { class: "mpc-reply hidden" });
  const out = el("p", { class: "muted" }, `The MPC replies by email to ${rec.form.contact_email}. Try 'Test with MPC' first: it runs the MPC's checks without sending the batch for processing.`);
  const test = el("button", { type: "button" }, "Test with MPC");
  const submit = el("button", { type: "button", class: "primary" }, "Submit to MPC");
  let armed = false;
  const disarm = () => { armed = false; submit.textContent = "Submit to MPC"; };

  async function upload(isTest) {
    test.disabled = submit.disabled = true;
    out.textContent = isTest ? "Testing with the MPC…" : "Submitting to the MPC…";
    try {
      const res = await api(`/api/submissions/${rec.id}/mpc`, jsonOpts("POST", { test: isTest, obj_type: type.value, ack: ack.value, confirm: !isTest }));
      out.textContent = isTest ? "Test finished. The MPC replied:" : "Submitted. Keep the MPC's reply below; it holds your submission ID.";
      fill(reply, res.reply || "(empty reply)");
      reply.classList.remove("hidden");
      if (!isTest) { statusEl.textContent = "submitted"; loadSubmissions(); }
    } catch (err) {
      out.textContent = err.message;
    }
    test.disabled = submit.disabled = false;
    disarm();
  }
  test.addEventListener("click", () => upload(true));
  submit.addEventListener("click", () => {
    if (!armed) {
      armed = true;
      submit.textContent = "Confirm: submit to the MPC";
      out.textContent = "A real submission goes into the MPC's processing and can't be withdrawn from here. Confirm to send it.";
      return;
    }
    upload(false);
  });
  type.addEventListener("change", disarm);
  ack.addEventListener("input", disarm);
  panel.append(
    el("div", { class: "two" }, el("label", {}, "Object type", type), el("label", {}, "Batch label (shown in the MPC's reply)", ack)),
    el("div", { class: "row" }, test, submit), out, reply);
  return panel;
}

function emailPanel(rec, statusEl) {
  const d = rec.destination, isMpc = rec.kind === "mpc";
  const contact = rec.form.contact_email;
  const panel = el("details", { class: "email-panel", open: !isMpc }, el("summary", {}, isMpc ? "Share by email" : "Send by email"));
  const to = el("input", { type: "text", value: d.email || "", placeholder: "agency or colleague addresses, comma separated" });
  const cc = el("input", { type: "checkbox", checked: true });
  const note = el("textarea", { placeholder: "Optional covering note" });
  const fitsBox = el("div", { class: "fits-picks" });
  const out = el("p", { class: "muted" });

  panel.append(
    el("label", {}, "To", to),
    el("label", { class: "inline" }, cc, ` Copy me (${contact}). Replies always go to this address.`));
  if (isMpc) {
    panel.append(el("p", { class: "muted" }, "For sharing with a colleague or your team. The MPC itself doesn't take ADES files by email; use the buttons above."));
  }
  {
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
    const body = `${note.value ? note.value + "\n\n" : ""}Please find attached: ${rec.title}. Download the file from the app and attach it before sending.\n\nContact: ${contact}`;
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
        body: JSON.stringify({ to: r, cc_self: cc.checked, note: note.value || null, confirm: true,
          fits_ids: $$("input:checked", fitsBox).map(i => i.value) }),
      });
      out.textContent = `Sent to ${res.to.join(", ")} with ${res.attachments.join(", ")}.`;
      if (!isMpc) statusEl.textContent = "submitted";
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
    if (feed.id === "scout") {
      const track = el("button", { type: "button" }, "Track");
      track.addEventListener("click", () => trackScout(r.designation));
      actions.push(track);
    }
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
      cols.map(([k]) => el("td", {}, k === "designation" ? copyable(r[k]) : (r[k] === null || r[k] === undefined ? "" : fmt(r[k])))),
      el("td", { class: "actions" }, actions)));
  }
  return el("div", { class: "scroll" }, t);
}

async function loadNeeds() {
  try { await buildNeeds(); }
  catch (err) {
    needsLoaded = false;
    fill($("#needs-list"), el("p", { class: "error-text" }, `Couldn't show this page: ${err.message}`));
    reportError(err);
  }
}

async function buildNeeds() {
  needsLoaded = true;
  const host = $("#needs-list");
  let feeds;
  try {
    await submitReady;  // the agency forms must be loaded before the buttons can name them
    feeds = await api("/api/needs");
  } catch (err) {
    needsLoaded = false;  // try again next time the page is opened
    fill(host, el("p", { class: "error-text" }, `Couldn't load the list: ${err.message}`));
    return;
  }
  host.replaceChildren();
  for (const f of feeds) {
    const body = el("div", { class: "need-body" });
    const dest = destinations[f.submit];
    const submit = el("button", { type: "button", class: "primary" }, f.submit === "general" || !dest ? "Write a report" : `Open ${dest.agency} form`);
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

/* ---------------------------------------------------------------- motion */
const blinkState = { token: null, frames: [], index: 0, timer: null, playing: true, marks: {}, shape: [1, 1] };

async function loadFrameList(checkIds = []) {
  const list = $("#frame-list");
  const files = await api("/api/fits");
  const prior = new Set([...$$("input:checked", list).map(i => i.value), ...checkIds]);
  fill(list, files.length ? files.map(f => el("label", { class: "check" },
    el("input", { type: "checkbox", value: f.id, checked: prior.has(f.id) }),
    el("span", {}, el("strong", {}, f.name), el("small", { class: "muted" }, f.uploaded.slice(0, 16).replace("T", " "))))) :
    [el("p", { class: "muted small" }, "No FITS files yet. Open some in Observe, or fetch ZTF frames above.")]);
}

async function startBlink(ids) {
  const status = $(".blink-status");
  if (ids.length < 2) { status.textContent = "Tick at least two frames."; return; }
  status.textContent = "Aligning frames…";
  try {
    const b = await api("/api/blink", jsonOpts("POST", { ids }));
    Object.assign(blinkState, { token: b.token, frames: b.frames, index: 0, marks: {}, shape: b.shape });
    status.textContent = b.skipped.length ? `Skipped: ${b.skipped.join("; ")}` : `${b.frames.length} frames aligned.`;
    $("#blink-empty").classList.add("hidden");
    $("#alert-panel").classList.add("hidden");
    $("#blink-player").classList.remove("hidden");
    $("#bp-slider").max = b.frames.length - 1;
    // Preload every frame so playback is smooth.
    b.frames.forEach((_, i) => { new Image().src = frameUrl(i, false); new Image().src = frameUrl(i, true); });
    renderMeasurements();
    showFrame(0);
    setPlaying(true);
  } catch (err) { status.textContent = err.message; }
}

const frameUrl = (i, diff) => `/api/blink/${blinkState.token}/${i}.png?diff=${diff}`;

function showFrame(i) {
  const n = blinkState.frames.length;
  blinkState.index = ((i % n) + n) % n;
  const f = blinkState.frames[blinkState.index];
  $("#bp-img").src = frameUrl(blinkState.index, $("#bp-diff").checked);
  $("#bp-slider").value = blinkState.index;
  sizeBlinkImage();
  fill($("#bp-label"), `${blinkState.index + 1}/${n}`, el("span", {}, ` · ${f.time ? f.time.replace("T", " ").slice(0, 19) : "no time"} · `), f.name);
  drawMarks();
}

// Small cutouts are only ~60 pixels across, so scale the frame up to fill
// the player (keeping its shape) instead of showing it at its tiny native size.
function sizeBlinkImage() {
  const img = $("#bp-img"), wrap = $("#bp-wrap");
  if (!blinkState.shape || $("#blink-player").classList.contains("hidden")) return;
  const [ny, nx] = blinkState.shape;
  const availW = wrap.parentElement.clientWidth - 4, availH = Math.max(320, innerHeight * 0.68);
  const scale = Math.min(availW / nx, availH / ny);
  img.style.width = `${Math.floor(nx * scale)}px`;
  img.style.height = `${Math.floor(ny * scale)}px`;
}
addEventListener("resize", sizeBlinkImage);

function setPlaying(on) {
  blinkState.playing = on;
  clearInterval(blinkState.timer);
  $("#bp-play").textContent = on ? "Pause" : "Play";
  if (on) blinkState.timer = setInterval(() => showFrame(blinkState.index + 1), 1100 - 100 * $("#bp-speed").value);
}

function drawMarks() {
  const box = $("#bp-marks");
  const [ny, nx] = blinkState.shape;
  fill(box, Object.entries(blinkState.marks).map(([i, m]) => el("div", {
    class: `mark ${+i === blinkState.index ? "current" : ""}`,
    style: `left:${(m.x + 0.5) / nx * 100}%;top:${(1 - (m.y + 0.5) / ny) * 100}%`,
    title: `Frame ${+i + 1}`,
  })));
}

$("#bp-play").addEventListener("click", () => setPlaying(!blinkState.playing));
$("#bp-prev").addEventListener("click", () => { setPlaying(false); showFrame(blinkState.index - 1); });
$("#bp-next").addEventListener("click", () => { setPlaying(false); showFrame(blinkState.index + 1); });
$("#bp-slider").addEventListener("input", e => { setPlaying(false); showFrame(+e.target.value); });
$("#bp-speed").addEventListener("input", () => { if (blinkState.playing) setPlaying(true); });
$("#bp-diff").addEventListener("change", () => showFrame(blinkState.index));
$("#blink-start").addEventListener("click", () => startBlink($$("#frame-list input:checked").map(i => i.value)));
document.addEventListener("keydown", e => {
  if (!$("#motion").classList.contains("active") || !blinkState.token || e.target.matches("input, textarea, select")) return;
  if (e.key === " ") { e.preventDefault(); setPlaying(!blinkState.playing); }
  if (e.key === "ArrowRight") { setPlaying(false); showFrame(blinkState.index + 1); }
  if (e.key === "ArrowLeft") { setPlaying(false); showFrame(blinkState.index - 1); }
});

$("#bp-img").addEventListener("click", async e => {
  setPlaying(false);
  const r = e.currentTarget.getBoundingClientRect();
  const [ny, nx] = blinkState.shape;
  const x = (e.clientX - r.left) / r.width * nx - 0.5, y = (1 - (e.clientY - r.top) / r.height) * ny - 0.5;
  const i = blinkState.index;
  const p = await api(`/api/blink/${blinkState.token}/${i}/locate?x=${x.toFixed(2)}&y=${y.toFixed(2)}`);
  blinkState.marks[i] = { x, y, ...p };
  drawMarks();
  renderMeasurements();
  if (i < blinkState.frames.length - 1) setTimeout(() => showFrame(i + 1), 250);  // step on to the next frame
});

function renderMeasurements() {
  const marked = Object.entries(blinkState.marks).sort((a, b) => a[0] - b[0]);
  const marks = marked.map(([, m]) => m);
  $("#measure-panel").classList.toggle("hidden", !marks.length);
  // The MPC only takes positions from your own telescope, under your own code.
  const survey = marked.map(([i]) => (blinkState.frames[i] || {}).survey).find(Boolean);
  $("#measure-mpc").disabled = !!survey;
  fill($("#measure-note"), survey
    ? `These frames are ${survey.name} survey images (MPC code ${survey.code}), so the MPC won't accept these positions from you: it only takes measurements from your own telescope, under your own observatory code. Use them to find and plan follow-up, then image the object yourself and report those positions.`
    : "Report at least 3 positions per night from your own images, under the MPC observatory code assigned to your site.");
  const t = $("#measure-table");
  fill(t, el("tr", {}, ["Frame", "Time (UTC)", "RA", "Dec", ""].map(h => el("th", {}, h))),
    marks.map(m => {
      const del = el("button", { type: "button", class: "mini" }, "Remove");
      del.addEventListener("click", () => {
        const k = Object.keys(blinkState.marks).find(k => blinkState.marks[k] === m);
        delete blinkState.marks[k]; drawMarks(); renderMeasurements();
      });
      return el("tr", {}, el("td", {}, m.frame), el("td", {}, m.time || "unknown"),
        el("td", {}, copyable(m.ra.toFixed(6))), el("td", {}, copyable(m.dec.toFixed(6))), el("td", {}, del));
    }));
  // Apparent motion between the first and last mark.
  const rate = $("#measure-rate");
  if (marks.length >= 2 && marks[0].time && marks.at(-1).time) {
    const a = marks[0], b = marks.at(-1);
    const dt = (Date.parse(b.time) - Date.parse(a.time)) / 60000;
    const dra = (b.ra - a.ra) * Math.cos(a.dec * Math.PI / 180) * 3600, ddec = (b.dec - a.dec) * 3600;
    const dist = Math.hypot(dra, ddec);
    const pa = (Math.atan2(dra, ddec) * 180 / Math.PI + 360) % 360;
    rate.textContent = dt > 0 ? `Moved ${dist.toFixed(1)}″ in ${dt.toFixed(1)} min: ${(dist / dt).toFixed(2)}″/min towards position angle ${pa.toFixed(0)}°.${dist / dt > 0.05 ? "" : " That's very slow; it may be a star or noise."}` : "";
  } else rate.textContent = "";
}

$("#measure-clear").addEventListener("click", () => { blinkState.marks = {}; drawMarks(); renderMeasurements(); });
$("#measure-mpc").addEventListener("click", () => {
  const marks = Object.entries(blinkState.marks).sort((a, b) => a[0] - b[0]).map(([, m]) => m);
  const desig = $("#measure-desig").value.trim() || "NEW0001";
  showTab("submit");
  pickKind("mpc");
  const list = $("#form-host .obs-list");
  list.replaceChildren();
  for (const m of marks) {
    const row = addRow(list);
    row.querySelector("[name=designation]").value = desig;
    row.querySelector("[name=obs_time]").value = (m.time || "").replace("Z", "");
    row.querySelector("[name=ra]").value = m.ra.toFixed(6);
    row.querySelector("[name=dec]").value = m.dec.toFixed(6);
  }
  toast(`${marks.length} positions added to the MPC form`);
});

$("#ztf-form").addEventListener("submit", async e => {
  e.preventDefault();
  const f = e.target, status = $(".ztf-status");
  fill(status, el("span", { class: "spinner" }), " Searching the ZTF archive and downloading frames…");
  try {
    const res = await api("/api/ztf/fetch", jsonOpts("POST", { ra: f.ra.value, dec: f.dec.value, count: Number(f.count.value),
      size_arcmin: Number(f.size.value), same_night: f.same_night.checked }));
    status.textContent = `Got ${res.files.length} frames (${res.available_epochs} public exposures cover this spot).`;
    await loadFrameList(res.files.map(x => x.id));
    $$("#frame-list input").forEach(i => { i.checked = res.files.some(x => x.id === i.value); });
    refreshRecent();
    startBlink(res.files.map(x => x.id));
  } catch (err) { status.textContent = err.message; }
});

async function trackScout(tdes) {
  showTab("motion");
  const panel = $("#track-panel");
  panel.classList.remove("hidden");
  fill(panel, el("h3", {}, "Track ", copyable(tdes)), el("p", { class: "loading" }, el("span", { class: "spinner" }), "Asking JPL Scout for the predicted path…"));
  try {
    const d = await api(`/api/needs/scout/${encodeURIComponent(tdes)}/ephemeris?hours=24&step=60`);
    const now = d.rows[0];
    if (now) setTarget({ ra: now.ra, dec: now.dec, name: tdes, time: "", instrument: "", object: tdes, file: "" });
    const t = el("table", { class: "data" }, el("tr", {}, ["Time (UTC)", "RA", "Dec", "Speed ″/min", "V", "± ′"].map(h => el("th", {}, h))),
      d.rows.map(r => el("tr", {}, el("td", {}, (r.time || "").slice(5, 16)), el("td", {}, copyable(r.ra.toFixed(4))),
        el("td", {}, copyable(r.dec.toFixed(4))), el("td", {}, fmt(r.rate_arcsec_min, 2)), el("td", {}, fmt(r.vmag, 1)),
        el("td", {}, fmt(r.sigma_arcmin, 1)))));
    const close = el("button", { type: "button", class: "mini" }, "Close");
    close.addEventListener("click", () => panel.classList.add("hidden"));
    fill(panel, el("h3", {}, "Track ", copyable(tdes), close),
      el("p", { class: "muted small" }, "Predicted from Earth's centre. The target is set to the position now; ± is the 1-sigma uncertainty."),
      el("div", { class: "scroll short" }, t));
  } catch (err) { panel.append(el("p", { class: "error-text" }, err.message)); }
}

async function openAlert(survey, oid) {
  showTab("motion");
  setPlaying(false);
  const panel = $("#alert-panel");
  $("#blink-empty").classList.add("hidden");
  $("#blink-player").classList.add("hidden");
  panel.classList.remove("hidden");
  fill(panel, el("h3", {}, `${survey === "ztf" ? "ZTF" : "Rubin"} alert `, copyable(oid)), el("p", { class: "loading" }, el("span", { class: "spinner" }), "Loading detections…"));
  try {
    const d = await api(`/api/alerts/${survey}/${encodeURIComponent(oid)}/detections`);
    const rows = d.rows.filter(r => r.has_stamp !== false);
    if (!rows.length) { fill(panel, el("h3", {}, oid), el("p", { class: "muted" }, "No detections with images.")); return; }
    let i = rows.length - 1;
    const stamps = el("div", { class: "stamps" });
    const label = el("div", { class: "mono" });
    const slider = el("input", { type: "range", min: 0, max: rows.length - 1, value: i });
    const show = () => {
      const r = rows[i];
      const mjdToIso = m => new Date((m - 40587) * 86400000).toISOString().slice(0, 19).replace("T", " ");
      fill(label, `${i + 1}/${rows.length} · ${r.mjd ? mjdToIso(r.mjd) : ""} UTC · ${r.band || ""} ${r.mag != null ? r.mag.toFixed(2) + " mag" : ""}`,
        r.known_asteroid ? el("span", { class: "warn-text" }, ` · known asteroid ${r.known_asteroid}`) : null);
      fill(stamps, ["science", "template", "difference"].map(k => el("figure", {},
        el("img", { src: `/api/alerts/${survey}/${encodeURIComponent(oid)}/${r.id}/${k}.png`, alt: `${k} stamp` }),
        el("figcaption", {}, { science: "New image", template: "Reference", difference: "Difference" }[k]))));
      slider.value = i;
    };
    slider.addEventListener("input", () => { i = +slider.value; show(); });
    const prev = el("button", { type: "button" }, "◀"), next = el("button", { type: "button" }, "▶");
    prev.addEventListener("click", () => { i = Math.max(0, i - 1); show(); });
    next.addEventListener("click", () => { i = Math.min(rows.length - 1, i + 1); show(); });
    const back = el("button", { type: "button" }, "Back to blink");
    back.addEventListener("click", () => { panel.classList.add("hidden"); $(blinkState.token ? "#blink-player" : "#blink-empty").classList.remove("hidden"); sizeBlinkImage(); });
    fill(panel, el("div", { class: "player-bar" }, el("h3", {}, `${survey === "ztf" ? "ZTF" : "Rubin"} alert `, copyable(oid)), prev, next, label, back),
      stamps, slider,
      el("p", { class: "muted small" }, "Each detection's new image, the reference image of the same spot, and the difference between them. Step through to see it change over time."));
    show();
  } catch (err) { panel.append(el("p", { class: "error-text" }, err.message)); }
}

/* ------------------------------------------------------------ appearance */
const THEMES = {
  nebula:    { name: "Nebula",    accent: [126, 166, 255], accent2: [169, 139, 255], btn: ["#5b7fff", "#8a6bff"], nebA: [126, 90, 255], nebB: [40, 140, 255], space: "#04060c" },
  aurora:    { name: "Aurora",    accent: [94, 234, 190],  accent2: [72, 170, 255],  btn: ["#10b39a", "#3b82f6"], nebA: [40, 200, 150], nebB: [60, 100, 255], space: "#030a0c" },
  supernova: { name: "Supernova", accent: [255, 150, 110], accent2: [255, 95, 150],  btn: ["#f26b1d", "#e11d62"], nebA: [255, 90, 60],  nebB: [160, 40, 140], space: "#0b0507" },
  solar:     { name: "Solar",     accent: [255, 205, 110], accent2: [255, 150, 80],  btn: ["#e8950c", "#e2580c"], nebA: [255, 170, 60], nebB: [140, 70, 20],  space: "#0a0704" },
  ocean:     { name: "Deep ocean", accent: [90, 200, 255], accent2: [80, 120, 255],  btn: ["#0e9fe0", "#4f46e5"], nebA: [30, 120, 220], nebB: [20, 60, 160],  space: "#02060d" },
};

function hexToRgb(h) { const n = parseInt(h.slice(1), 16); return [n >> 16 & 255, n >> 8 & 255, n & 255]; }
function rgbToHex(c) { return "#" + c.map(v => Math.round(Math.max(0, Math.min(255, v))).toString(16).padStart(2, "0")).join(""); }
function shiftHue([r, g, b], deg) {
  // Rotate hue in RGB space (good enough for picking a partner colour).
  const a = deg * Math.PI / 180, c = Math.cos(a), s = Math.sin(a), k = (1 - c) / 3, q = Math.sqrt(1 / 3) * s;
  return [r * (c + k) + g * (k - q) + b * (k + q), r * (k + q) + g * (c + k) + b * (k - q), r * (k - q) + g * (k + q) + b * (c + k)];
}
const scale = (c, f) => c.map(v => v * f);

function themeColours(a) {
  if (a.theme !== "custom") return THEMES[a.theme] || THEMES.nebula;
  const acc = hexToRgb(a.accent || "#7ea6ff"), acc2 = shiftHue(acc, 40);
  return { accent: acc, accent2: acc2, btn: [rgbToHex(scale(acc, 0.78)), rgbToHex(scale(acc2, 0.78))],
    nebA: acc2, nebB: shiftHue(acc, -50), space: rgbToHex(scale(acc, 0.025)) };
}

let appearance = { theme: "nebula", accent: "#7ea6ff", stars: true, twinkle: true, glass: 60 };

function applyAppearance(a) {
  appearance = { ...appearance, ...a };
  const t = themeColours(appearance), root = document.documentElement.style;
  const rgb = c => c.map(Math.round).join(", ");
  root.setProperty("--accent-rgb", rgb(t.accent));
  root.setProperty("--accent2-rgb", rgb(t.accent2));
  root.setProperty("--btn-a", t.btn[0]);
  root.setProperty("--btn-b", t.btn[1]);
  root.setProperty("--nebula-a-rgb", rgb(t.nebA));
  root.setProperty("--nebula-b-rgb", rgb(t.nebB));
  root.setProperty("--space", t.space);
  const g = appearance.glass / 100;
  root.setProperty("--glass-alpha", (0.82 - 0.5 * g).toFixed(2));   // more frosted = more see-through, more blur
  root.setProperty("--glass-blur", `${Math.round(4 + 22 * g)}px`);
  starfield.configure(appearance.stars, appearance.twinkle, t.accent);
}

const starfield = (() => {
  const canvas = $("#starfield"), ctx = canvas.getContext("2d");
  const reduceMotion = matchMedia("(prefers-reduced-motion: reduce)").matches;
  let stars = [], shooting = null, enabled = true, twinkle = true, tint = [180, 200, 255], raf = 0, last = 0, nextShot = 0;

  function resize() {
    const dpr = Math.min(devicePixelRatio || 1, 2);
    canvas.width = innerWidth * dpr; canvas.height = innerHeight * dpr;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    const count = Math.min(420, Math.round(innerWidth * innerHeight / 3800));
    stars = Array.from({ length: count }, () => {
      const kind = Math.random();
      return {
        x: Math.random() * innerWidth, y: Math.random() * innerHeight,
        r: Math.random() < 0.92 ? 0.3 + Math.random() * 0.9 : 1.2 + Math.random() * 0.8,
        a: 0.25 + Math.random() * 0.65,
        speed: 0.4 + Math.random() * 1.8, phase: Math.random() * Math.PI * 2,
        colour: kind < 0.7 ? [255, 255, 255] : kind < 0.85 ? [200, 215, 255] : kind < 0.95 ? [255, 236, 210] : tint,
      };
    });
    draw(performance.now());
  }

  function draw(now) {
    ctx.clearRect(0, 0, innerWidth, innerHeight);
    if (!enabled) return;
    const t = now / 1000;
    for (const s of stars) {
      const tw = twinkle && !reduceMotion ? 0.55 + 0.45 * Math.sin(t * s.speed + s.phase) : 0.8;
      const alpha = s.a * tw;
      ctx.fillStyle = `rgba(${s.colour[0]},${s.colour[1]},${s.colour[2]},${alpha})`;
      ctx.beginPath(); ctx.arc(s.x, s.y, s.r, 0, Math.PI * 2); ctx.fill();
      if (s.r > 1.2 && alpha > 0.45) {           // bright stars get a soft glow and spikes
        const g = ctx.createRadialGradient(s.x, s.y, 0, s.x, s.y, s.r * 5);
        g.addColorStop(0, `rgba(${s.colour.join(",")},${alpha * 0.35})`); g.addColorStop(1, "rgba(0,0,0,0)");
        ctx.fillStyle = g; ctx.beginPath(); ctx.arc(s.x, s.y, s.r * 5, 0, Math.PI * 2); ctx.fill();
        ctx.strokeStyle = `rgba(${s.colour.join(",")},${alpha * 0.25})`; ctx.lineWidth = 0.6;
        ctx.beginPath(); ctx.moveTo(s.x - s.r * 6, s.y); ctx.lineTo(s.x + s.r * 6, s.y);
        ctx.moveTo(s.x, s.y - s.r * 6); ctx.lineTo(s.x, s.y + s.r * 6); ctx.stroke();
      }
    }
    if (shooting) {
      const p = (now - shooting.start) / shooting.dur;
      if (p >= 1) shooting = null;
      else {
        const x = shooting.x + shooting.dx * p, y = shooting.y + shooting.dy * p;
        const g = ctx.createLinearGradient(x, y, x - shooting.dx * 0.18, y - shooting.dy * 0.18);
        const fade = Math.sin(Math.PI * p);
        g.addColorStop(0, `rgba(255,255,255,${0.9 * fade})`); g.addColorStop(1, "rgba(255,255,255,0)");
        ctx.strokeStyle = g; ctx.lineWidth = 1.4;
        ctx.beginPath(); ctx.moveTo(x, y); ctx.lineTo(x - shooting.dx * 0.18, y - shooting.dy * 0.18); ctx.stroke();
      }
    }
  }

  function loop(now) {
    raf = requestAnimationFrame(loop);
    if (now - last < 33) return;   // about 30 frames a second is plenty for twinkling
    last = now;
    if (!shooting && now > nextShot) {
      if (nextShot) shooting = { x: Math.random() * innerWidth * 0.8, y: Math.random() * innerHeight * 0.4,
        dx: 260 + Math.random() * 240, dy: 120 + Math.random() * 140, start: now, dur: 900 };
      nextShot = now + 9000 + Math.random() * 16000;
    }
    draw(now);
  }

  function update() {
    cancelAnimationFrame(raf);
    if (enabled && twinkle && !reduceMotion && !document.hidden) raf = requestAnimationFrame(loop);
    else draw(performance.now());
  }

  addEventListener("resize", resize);
  document.addEventListener("visibilitychange", update);
  return {
    configure(on, tw, accent) { enabled = on; twinkle = tw; tint = accent.map(Math.round); if (!stars.length) resize(); update(); },
  };
})();

function renderAppearanceSettings() {
  const f = $("#settings-appearance");
  fill($("#theme-swatches"), [...Object.entries(THEMES), ["custom", { name: "Custom" }]].map(([id, t]) => {
    const c = id === "custom" ? themeColours({ theme: "custom", accent: appearance.accent }) : t;
    const b = el("button", { type: "button", class: `swatch ${appearance.theme === id ? "active" : ""}` },
      el("span", { class: "chip-preview", style: `background: linear-gradient(135deg, ${c.btn[0]}, ${c.btn[1]})` }), t.name);
    b.addEventListener("click", () => { applyAppearance({ theme: id }); renderAppearanceSettings(); saveAppearance(); });
    return b;
  }));
  f.accent.value = appearance.accent;
  f.glass.value = appearance.glass;
  f.stars.checked = appearance.stars;
  f.twinkle.checked = appearance.twinkle;
  f.twinkle.disabled = !appearance.stars;
}

let saveTimer;
function saveAppearance() {
  clearTimeout(saveTimer);
  saveTimer = setTimeout(async () => {
    userSettings = await api("/api/settings", jsonOpts("PUT", { appearance }));
    flash($("#settings-appearance"), "Saved");
  }, 400);
}

$("#settings-appearance").addEventListener("input", e => {
  const f = e.currentTarget, n = e.target.name;
  if (n === "accent") applyAppearance({ theme: "custom", accent: f.accent.value });
  else if (n === "glass") applyAppearance({ glass: Number(f.glass.value) });
  else if (n === "stars" || n === "twinkle") applyAppearance({ stars: f.stars.checked, twinkle: f.twinkle.checked });
  renderAppearanceSettings();
  saveAppearance();
});
$("#settings-appearance").addEventListener("submit", e => e.preventDefault());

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

const submitReady = initSubmit();
(async function init() {
  await Promise.all([initExplore(), submitReady, refreshRecent()]);
  $("#app-version").textContent = appConfig.version;
  if (userSettings.auto_check_updates && userSettings.update_repo) checkUpdates(true);
})();
