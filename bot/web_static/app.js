"use strict";
// Web de eventos. Sin dependencias. Todo el texto de usuario se pinta con textContent (nunca innerHTML).

const $ = (sel, root = document) => root.querySelector(sel);
const el = (tag, props = {}, ...kids) => {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (k === "class") n.className = v;
    else if (k === "style") n.style.cssText = v;
    else if (k.startsWith("on")) n.addEventListener(k.slice(2), v);
    else if (v !== undefined && v !== null && v !== false) n.setAttribute(k, v === true ? "" : v);
  }
  for (const kid of kids.flat()) if (kid !== null && kid !== undefined && kid !== false)
    n.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
  return n;
};

const S = { me: null, templates: [], contents: [], events: [], tpl: null, editEvent: null, editTpl: null, editContent: null };

async function api(method, path, body) {
  const opts = { method, headers: {}, credentials: "same-origin" };
  if (method !== "GET") { opts.headers["Content-Type"] = "application/json"; opts.body = JSON.stringify(body || {}); }
  const r = await fetch(path, opts);
  let data = null;
  try { data = await r.json(); } catch { /* sin cuerpo */ }
  if (r.status === 401) { showLogin(); throw new Error(data?.error || "Sesión caducada"); }
  if (!r.ok) throw new Error(data?.error || `Error ${r.status}`);
  return data;
}

function toast(msg, bad = false) {
  const t = $("#toast");
  t.textContent = msg; t.className = "toast" + (bad ? " bad" : ""); t.hidden = false;
  clearTimeout(toast.t); toast.t = setTimeout(() => (t.hidden = true), 3500);
}
function showError(id, msg) { const e = $(id); e.textContent = msg || ""; e.hidden = !msg; }

// ---------------------------------------------------------------- emojis

const CUSTOM = /^<(a?):(\w+):(\d+)>$/;
function emojiNode(code) {
  if (!code) return null;
  const m = CUSTOM.exec(code);
  if (m) return el("img", { class: "emo", alt: `:${m[2]}:`, src: `https://cdn.discordapp.com/emojis/${m[3]}.${m[1] ? "gif" : "png"}?size=48` });
  return el("span", {}, code);
}
const COMMON = "🛡️ ⚔️ 🗡️ 🏹 🪄 ✨ 💚 ❤️‍🩹 🔮 🐎 💰 🎒 🔥 ❄️ ⚡ ☠️ 👑 🎯 🧙 🪓 🔨 🧪 ⛏️ 🌲 🐉 🏳️ 📦 💀 🩸 🌀 👁️ 🦇 🐺 🌙 ☀️ 🎵 🍖 🗺️ 🧭 🚩".split(" ");

function openEmojiPicker(anchor, onPick) {
  const pop = $("#emoji-pop");
  pop.replaceChildren();
  const input = el("input", { placeholder: "Busca un emoji del servidor o pega uno…" });
  const grid = el("div", { class: "emoji-grid" });
  const draw = () => {
    const q = input.value.trim().toLowerCase();
    grid.replaceChildren();
    const server = S.me.emojis.filter(e => !q || e.name.toLowerCase().includes(q));
    for (const e of server) grid.append(el("button", { type: "button", title: e.name, onclick: () => pick(e.code) }, el("img", { src: e.url, alt: e.name })));
    if (!q) for (const u of COMMON) grid.append(el("button", { type: "button", onclick: () => pick(u) }, u));
  };
  const pick = (code) => { pop.hidden = true; onPick(code); };
  input.addEventListener("input", draw);
  input.addEventListener("keydown", (ev) => {
    if (ev.key === "Enter") { ev.preventDefault(); const v = input.value.trim(); if (v && !/[a-z0-9]/i.test(v)) pick(v); }
    if (ev.key === "Escape") pop.hidden = true;
  });
  pop.append(input, grid,
    el("p", { class: "hint" }, "Emojis del servidor primero. Para otro emoji normal, pégalo y pulsa Enter."),
    el("div", { class: "actions" }, el("button", { type: "button", class: "ghost", onclick: () => pick("") }, "Sin emoji")));
  draw();
  const r = anchor.getBoundingClientRect();
  pop.hidden = false;
  pop.style.top = `${window.scrollY + r.bottom + 6}px`;
  pop.style.left = `${Math.max(8, Math.min(window.scrollX + r.left, window.scrollX + document.documentElement.clientWidth - pop.offsetWidth - 8))}px`;
  input.focus();
}
document.addEventListener("mousedown", (ev) => {
  const pop = $("#emoji-pop");
  if (!pop.hidden && !pop.contains(ev.target) && !ev.target.closest(".emoji-btn")) pop.hidden = true;
});

// ---------------------------------------------------------------- vista previa (imita el mensaje del bot)

const fmtDate = (d) => d.toLocaleDateString("es-ES", { day: "numeric", month: "long", year: "numeric" });
const fmtTime = (d) => d.toLocaleTimeString("es-ES", { hour: "2-digit", minute: "2-digit" });
function fmtRel(d) {
  const diff = Math.round((d - Date.now()) / 60000);
  const rtf = new Intl.RelativeTimeFormat("es", { numeric: "auto" });
  if (Math.abs(diff) < 60) return rtf.format(diff, "minute");
  if (Math.abs(diff) < 60 * 48) return rtf.format(Math.round(diff / 60), "hour");
  return rtf.format(Math.round(diff / 1440), "day");
}

// Igual que balanced_cols() del bot: filas parejas (4 → 2+2, 5 → 3+2, 6 → 3+3)
function balancedCols(n, max) { if (n <= 0) return max; const rows = Math.ceil(n / max); return Math.ceil(n / rows); }

function renderPreview(box, p) {
  const when = p.start ? new Date(p.start * 1000) : null;
  const mentions = (p.mention || []).map(m => m === "everyone" ? "@everyone" : m === "here" ? "@here"
    : "@" + (S.me.roles.find(r => r.id === m)?.name || "rol"));
  const field = (name, value) => el("div", {}, el("div", { class: "fn" }, name), el("div", { class: "fv" }, value));
  const ts = (txt) => el("span", { class: "ts" }, txt);
  const roles = p.roles || [];
  const cols = balancedCols(roles.length, 3);
  const fields = [
    field(`🏳️ ${S.me.name}`, ["📅 ", when ? ts(fmtDate(when)) : "—"]),
    field("👥 0", ["🕙 ", when ? ts(fmtTime(when)) : "—"]),
    field("⏳", when ? ts(fmtRel(when)) : "—"),
  ];
  roles.forEach((r, i) => {
    if (i && cols < 3 && i % cols === 0) fields.push(el("div"));  // mismo hueco que pone el bot
    fields.push(field([emojiNode(r.emoji), ` ${r.name || "…"} (${r.max ? `0/${r.max}` : "0"})`], "\u200b"));
  });
  const buttons = [];
  const perRow = balancedCols(Math.min(roles.length, 20), 5);
  roles.slice(0, 20).forEach((r, i) => {
    if (i && i % perRow === 0) buttons.push(el("span", { class: "break" }));
    buttons.push(el("span", {}, emojiNode(r.emoji), r.name || "…"));
  });
  buttons.push(el("span", { class: "break" }), el("span", {}, "❓ Tentativo"), el("span", {}, "🚫 Ausente"), el("span", { class: "red" }, "✖️ Desapuntarme"), el("span", { class: "blue" }, "🕒 Cambiar hora"));
  box.replaceChildren(el("div", { class: "dmsg" },
    el("div", { class: "av" }, "🤖"),
    el("div", { class: "body" },
      el("div", { class: "who" }, "Homeless", el("span", { class: "tag" }, "BOT")),
      mentions.length ? el("div", {}, ...mentions.flatMap(m => [el("span", { class: "mention" }, m), " "])) : null,
      el("div", { class: "embed", style: `--c:${p.color || "#5865f2"}` },
        el("div", { class: "et" }, p.title || "Título del evento"),
        p.description ? el("div", { class: "ed" }, p.description) : null,
        el("div", { class: "ef" }, fields),
        p.image_url ? el("img", { class: "big", src: p.image_url, alt: "", onerror: (e) => (e.target.hidden = true) }) : null,
        el("div", { class: "foot" }, "Evento #… · Apúntate con los botones de abajo")),
      el("div", { class: "dbuttons" }, buttons))));
}

// ---------------------------------------------------------------- navegación

function showLogin() {
  for (const id of ["#tabs", "#user", "#view-create", "#view-events", "#view-templates", "#view-builds", "#view-splits", "#view-splitpage", "#view-kills", "#view-money"]) $(id).hidden = true;
  $("#login").hidden = false;
}
function setTab(tab) {
  for (const b of document.querySelectorAll("#tabs button")) b.classList.toggle("active", b.dataset.tab === tab);
  for (const t of ["create", "events", "board", "templates", "builds", "splits", "regear", "money", "splitpage", "kills"]) $(`#view-${t}`).hidden = t !== tab;
  if (tab !== "splitpage" && location.hash) history.replaceState(null, "", location.pathname);
  if (tab !== "splitpage") try { localStorage.setItem("tab", tab); } catch { /* almacenamiento bloqueado */ }
  if (tab === "events") loadEvents();
  if (tab === "create" && !S.editEvent) showPicker();
  if (tab === "templates") showTplList();
  if (tab === "builds") showBuilds();
  if (tab === "splits") loadSplits();
  if (tab === "regear") loadRegear();
  if (tab === "money") loadMoney();
  if (tab === "board") loadBoard();
  if (tab === "kills") loadKills();
}
for (const b of document.querySelectorAll("#tabs button")) b.addEventListener("click", () => { S.editEvent = null; setTab(b.dataset.tab); });

// ---------------------------------------------------------------- crear evento

async function loadTemplates() { S.templates = await api("GET", "/api/templates"); }

function showPicker() {
  $("#tpl-picker").hidden = false; $("#event-form-wrap").hidden = true; $("#event-done").hidden = true;
  const has = S.templates.length > 0;
  $("#tpl-picker-title").hidden = !has; $("#tpl-search").hidden = !has;
  $("#tpl-search").value = "";
  drawTemplateMenu();
}

// Busca en el nombre, el título y los roles de la plantilla (sin distinguir mayúsculas ni tildes)
const norm = (t) => (t || "").normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();
function drawTemplateMenu() {
  const q = norm($("#tpl-search").value.trim());
  const shown = S.templates.filter(t => !q || norm([t.name, t.title, contentOf(t.content_id)?.name || "", ...t.roles.map(r => r.name)].join(" ")).includes(q));
  $("#tpl-cards").replaceChildren(...shown.map(t => el("button", { class: "menu-item", type: "button", style: `--c:${t.color}`, onclick: () => openEventForm(t) },
    el("span", { class: "mi-main" },
      el("strong", {}, t.name),
      el("span", { class: "muted small" }, `${contentOf(t.content_id) ? contentLabel(contentOf(t.content_id)) + " · " : ""}${t.roles.length} roles`)),
    el("span", { class: "mi-emojis" }, ...t.roles.slice(0, 8).map(r => emojiNode(r.emoji))),
    el("span", { class: "mi-arrow" }, "›"))));
  $("#tpl-nomatch").hidden = !(S.templates.length && !shown.length);
}
$("#tpl-search").addEventListener("input", drawTemplateMenu);
$("#tpl-search").addEventListener("keydown", (e) => {
  if (e.key === "Enter") { e.preventDefault(); $("#tpl-cards .menu-item")?.click(); }  // Enter abre la primera
});

function nextHour() { const d = new Date(); d.setMinutes(0, 0, 0); d.setHours(d.getHours() + 1); return d; }
const pad = (n) => String(n).padStart(2, "0");
const dateVal = (d) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
const timeVal = (d) => `${pad(d.getHours())}:${pad(d.getMinutes())}`;

function openEventForm(tpl, ev = null) {
  S.tpl = tpl; S.editEvent = ev;
  const f = $("#event-form");
  const src = ev || tpl;
  const d = ev ? new Date(ev.start_ts * 1000) : nextHour();
  f.date.value = dateVal(d); f.time.value = timeVal(d);
  $("#event-form-title").textContent = ev ? "Editar evento" : tpl.name;
  S.channel = S.me.channels.length === 1 ? S.me.channels[0].id : null;  // un solo canal (#content): ya marcado
  $("#channel-field").hidden = !!ev;
  $("#edit-text").hidden = !ev;
  $("#signups-field").hidden = !ev;
  if (ev) { f.title.value = ev.title; f.description.value = ev.description || ""; drawSlots(null, ev); loadSignups(ev); }
  else { drawChannels(); drawSlots(tpl); }
  $("#event-form-sub").textContent = ev ? `Cambia lo que quieras: se actualizará el mensaje en #${ev.channel_name} y los apuntados siguen en su rol. Un rol con gente no se puede quitar.`
    : "Se publicará avisando a @Ganker y @contenido. El texto y la imagen salen de la plantilla; aquí eliges cuántos de cada rol.";
  $("#event-submit").textContent = ev ? "Guardar cambios" : "Publicar en Discord";
  showError("#event-error");
  $("#tpl-picker").hidden = true; $("#event-done").hidden = true; $("#event-form-wrap").hidden = false;
  updateEventPreview();
  window.scrollTo({ top: 0 });
}

// Al editar: apuntar o quitar a cualquiera (organizador o creador)
async function loadSignups(ev) {
  $("#su-list").replaceChildren(el("p", { class: "muted small" }, "Cargando…"));
  try { S.su = await api("GET", `/api/events/${ev.id}/signups`); }
  catch (err) { $("#su-list").replaceChildren(el("p", { class: "error" }, err.message)); return; }
  const d = S.su;
  $("#su-members").replaceChildren(...d.members.map(m => el("option", { value: m.name }, m.username)));
  $("#su-role").replaceChildren(...d.roles.map((r, i) => el("option", { value: i }, `${r.emoji} ${r.name}`.trim())),
    el("option", { value: -1 }, "❓ Tentativo"), el("option", { value: -2 }, "🚫 Ausente"));
  suBuilds();
  const order = (x) => x.role_idx >= 0 ? x.role_idx : 100 - x.role_idx;
  const rows = [...d.signups].sort((a, b) => order(a) - order(b));
  $("#su-list").replaceChildren(...(rows.length ? rows.map(x => el("div", { class: "su-row" },
    el("span", { class: "su-role" }, x.role_idx >= 0 ? `${d.roles[x.role_idx]?.emoji || ""} ${x.role}`.trim() : x.role),
    el("span", {}, el("strong", {}, x.name), x.build ? el("span", { class: "muted small" }, ` · ${x.build}`) : null),
    el("button", { type: "button", class: "ghost small", title: "Quitarlo de la actividad",
      onclick: (e) => suRemove(ev, x, e.target) }, "✖"))) : [el("p", { class: "muted small" }, "Nadie apuntado todavía.")]));
}
function suBuilds() {
  const r = S.su?.roles[+$("#su-role").value];
  const b = r ? r.builds : [];
  $("#su-build").hidden = !b.length;
  $("#su-build").replaceChildren(el("option", { value: "" }, "Sin build"), ...b.map(n => el("option", { value: n }, n)));
}
$("#su-role").addEventListener("change", suBuilds);
$("#su-add").addEventListener("click", async (e) => {
  const ev = S.editEvent, btn = e.target;
  const name = $("#su-who").value.trim().toLowerCase();
  const m = S.su?.members.find(x => x.name.toLowerCase() === name) || S.su?.members.find(x => x.username.toLowerCase() === name);
  if (!m) return toast("Elige al jugador de la lista", true);
  btn.disabled = true;
  try {
    const r = await api("POST", `/api/events/${ev.id}/signups`, { user_id: m.user_id, role_idx: +$("#su-role").value, build: $("#su-build").value || null });
    toast(`✅ ${m.name} apuntado como ${r.role}${r.build ? " · " + r.build : ""}${r.over ? " (por encima del límite)" : ""}`);
    $("#su-who").value = ""; await loadSignups(ev);
  } catch (err) { toast(err.message, true); }
  finally { btn.disabled = false; }
});
async function suRemove(ev, x, btn) {
  if (!confirm(`¿Quitar a ${x.name} de «${ev.title}»?`)) return;
  btn.disabled = true;
  try { await api("DELETE", `/api/events/${ev.id}/signups/${x.user_id}`); toast(`${x.name} quitado`); await loadSignups(ev); }
  catch (err) { toast(err.message, true); btn.disabled = false; }
}

// Al editar: los roles del evento (marcados, con su gente) y los de la plantilla que no lleva (desmarcados)
function editPool(ev) {
  const tpl = S.templates.find(t => t.id === ev.template_id);
  const have = new Set(ev.roles.map(r => r.name.toLowerCase()));
  return [...ev.roles.map((r, i) => ({ ...r, on: true, people: (ev.role_counts || {})[i] || 0 })),
    ...(tpl ? tpl.roles.filter(r => !have.has(r.name.toLowerCase())).map(r => ({ ...r, on: false, people: 0 })) : [])];
}
function drawSlots(tpl, ev = null) {
  S.slotPool = ev ? editPool(ev) : tpl.roles.map(r => ({ ...r, on: true, people: 0 }));
  $("#slots-box").replaceChildren(...S.slotPool.map(r => {
    const check = el("input", { type: "checkbox", checked: r.on, title: "Incluir este rol" });
    if (r.people) { check.disabled = true; check.title = "Tiene gente apuntada: no se puede quitar"; }
    const qty = qtyInput(r.max, "smax");
    const row = el("div", { class: "slot-row", "data-name": r.name }, check, el("span", { class: "remo" }, emojiNode(r.emoji) || "·"),
      el("span", {}, r.name, r.people ? el("span", { class: "muted small" }, ` · ${r.people} apuntado${r.people > 1 ? "s" : ""}`) : null), qty);
    const sync = () => { row.classList.toggle("off", !check.checked); qty.querySelectorAll("input,button").forEach(x => x.disabled = !check.checked); };
    check.addEventListener("change", () => { sync(); updateEventPreview(); });
    sync();
    return row;
  }));
  $("#slots-box").prepend(el("div", { class: "slot-row slot-head" }, el("span"), el("span"), el("span", {}, "Rol"), el("span", {}, "Cantidad")));
}
function readSlots() {
  return [...document.querySelectorAll("#slots-box .slot-row:not(.slot-head)")].filter(r => r.querySelector("input[type=checkbox]").checked)
    .map(r => ({ name: r.dataset.name, max: Math.max(0, parseInt(r.querySelector(".smax").value || "0", 10) || 0) }));
}
function slotRoles() {
  const by = new Map((S.slotPool || []).map(r => [r.name, r]));
  return readSlots().map(x => ({ ...by.get(x.name), max: x.max }));
}

// Selector de canal con botones (no <select>: en algunos navegadores la lista salía vacía)
function drawChannels() {
  const box = $("#channel-box");
  const groups = new Map();
  for (const c of S.me.channels) {
    if (!groups.has(c.category)) groups.set(c.category, []);
    groups.get(c.category).push(c);
  }
  box.replaceChildren(...[...groups].map(([cat, chans]) => el("div", { class: "ch-group" },
    cat ? el("div", { class: "ch-cat" }, cat) : null,
    el("div", { class: "chips" }, chans.map(c => el("button", {
      type: "button", class: "chip ch" + (S.channel === c.id ? " on" : ""),
      onclick: () => { S.channel = c.id; drawChannels(); showError("#event-error"); },
    }, "# " + c.name))))));
  if (!S.me.channels.length) box.append(el("p", { class: "muted" }, "No puedes escribir en ningún canal."));
}

function eventStart() {
  const f = $("#event-form");
  if (!f.date.value || !f.time.value) return null;
  return Math.floor(new Date(`${f.date.value}T${f.time.value}`).getTime() / 1000);
}
function updateEventPreview() {
  const f = $("#event-form");
  const src = S.editEvent || S.tpl;
  if (!src) return;
  const title = S.editEvent ? f.title.value : src.title, description = S.editEvent ? f.description.value : src.description;
  renderPreview($("#preview"), { title, description, image_url: src.image_url,
    start: eventStart(), roles: slotRoles(), color: src.color, mention: S.editEvent ? [] : S.me.event_mention });
}
$("#event-form").addEventListener("input", updateEventPreview);
$("#event-back").addEventListener("click", () => { if (S.editEvent) { S.editEvent = null; setTab("events"); } else showPicker(); });
$("#event-again").addEventListener("click", showPicker);

$("#event-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const f = e.target, btn = $("#event-submit");
  const body = { start_ts: eventStart() };  // el resto sale de la plantilla
  btn.disabled = true; showError("#event-error");
  try {
    if (S.editEvent) {
      const roles = readSlots();
      if (!roles.length) { showError("#event-error", "Marca al menos un rol."); return; }
      if (!f.title.value.trim()) { showError("#event-error", "Pon un título."); return; }
      await api("PUT", `/api/events/${S.editEvent.id}`, { ...body, roles, title: f.title.value.trim(), description: f.description.value });
      toast("Evento actualizado"); S.editEvent = null; setTab("events");
    } else {
      if (!S.channel) { showError("#event-error", "Elige el canal donde se publica el evento."); return; }
      const roles = readSlots();
      if (!roles.length) { showError("#event-error", "Marca al menos un rol."); return; }
      const r = await api("POST", "/api/events", { ...body, template_id: S.tpl.id, channel_id: S.channel, roles });
      $("#event-link").href = r.url;
      $("#event-form-wrap").hidden = true; $("#event-done").hidden = false;
    }
  } catch (err) { showError("#event-error", err.message); }
  finally { btn.disabled = false; }
});

// ---------------------------------------------------------------- próximos eventos

async function loadEvents() {
  try { S.events = await api("GET", "/api/events"); } catch (err) { return toast(err.message, true); }
  const list = $("#event-list");
  list.replaceChildren(...S.events.map(ev => {
    const d = new Date(ev.start_ts * 1000);
    const badge = ev.status === "closed" ? el("span", { class: "badge closed" }, "CERRADO") : null;
    return el("div", { class: "item", style: `--c:${ev.color}` },
      el("div", { class: "info" },
        el("strong", {}, ev.title, badge),
        el("span", { class: "muted small" }, `${fmtDate(d)} · ${fmtTime(d)} (${fmtRel(d)}) · #${ev.channel_name} · ${ev.signed} apuntados · por ${ev.creator}`)),
      el("div", { class: "btns" },
        el("a", { class: "button ghost", href: ev.url, target: "_blank", rel: "noopener" }, "Ver"),
        ev.can_manage ? el("button", { class: "ghost", onclick: () => { setTab("create"); openEventForm(null, ev); } }, "Editar") : null,
        ev.can_manage ? el("button", { class: "danger", onclick: () => cancelEvent(ev) }, "Cancelar") : null));
  }));
  $("#events-empty").hidden = S.events.length > 0;
}
async function cancelEvent(ev) {
  if (!confirm(`¿Cancelar «${ev.title}»? El mensaje de Discord quedará marcado como cancelado.`)) return;
  try { await api("POST", `/api/events/${ev.id}/cancel`); toast("Evento cancelado"); loadEvents(); }
  catch (err) { toast(err.message, true); }
}

// ---------------------------------------------------------------- contenidos (los crean el dueño y los Organizadores)

async function loadContents() { S.contents = await api("GET", "/api/contents"); }
const contentOf = (id) => S.contents.find(c => c.id === id);
const contentLabel = (c) => c ? `${c.emoji ? c.emoji + " " : ""}${c.name}` : "Sin contenido";

function drawContents() {
  $("#ct-section").hidden = !canBuilds();
  if (!canBuilds()) return;
  $("#ct-list").replaceChildren(...S.contents.map(c => el("div", { class: "item" },
    el("div", { class: "info" }, el("strong", {}, emojiNode(c.emoji), c.emoji ? " " : "", c.name),
      el("div", {}, ...c.roles.map(r => el("span", { class: "rchip" }, emojiNode(r.emoji), ` ${r.name}`,
        r.builds.length ? ` · ${r.builds.length} builds` : "")))),
    el("div", { class: "btns" },
      el("span", { class: "muted small" }, c.used ? `${c.used} plantilla${c.used > 1 ? "s" : ""}` : "sin usar"),
      el("button", { class: "ghost", onclick: () => openContentForm(c) }, "Editar")))));
  if (!S.contents.length) $("#ct-list").append(el("p", { class: "muted" }, "Aún no hay contenidos. Crea el primero (p. ej. Grupales) para poder hacer plantillas."));
}

function setEmojiBtn(btn, code) { btn.dataset.code = code || ""; btn.replaceChildren(emojiNode(code) || "➕"); }

function openContentForm(c = null) {
  S.editContent = c;
  const f = $("#ct-form");
  f.name.value = c?.name || "";
  setEmojiBtn($("#ct-emoji"), c?.emoji || "");
  $("#ct-roles").replaceChildren();
  for (const r of (c ? c.roles : DEFAULT_ROLES.map(r => ({ ...r, builds: [] })))) addContentRole(r);
  $("#ct-form-title").textContent = c ? `Editar: ${c.name}` : "Nuevo contenido";
  $("#ct-delete").hidden = !c || !S.me.is_owner;  // borrar: solo el dueño
  showError("#ct-error");
  $("#tpl-list-wrap").hidden = true; $("#tpl-form-wrap").hidden = true; f.hidden = false;
  window.scrollTo({ top: 0 });
}
$("#ct-emoji").addEventListener("click", () => openEmojiPicker($("#ct-emoji"), (code) => setEmojiBtn($("#ct-emoji"), code)));

function addContentRole(r = { emoji: "", name: "", builds: [] }) {
  const box = $("#ct-roles");
  if (box.children.length >= 20) return toast("Máximo 20 roles", true);
  const emojiBtn = el("button", { type: "button", class: "emoji-btn", title: "Elegir emoji" });
  emojiBtn.addEventListener("click", () => openEmojiPicker(emojiBtn, (code) => setEmojiBtn(emojiBtn, code)));
  const row = el("div", { class: "ct-row" }, emojiBtn,
    el("input", { class: "rname", placeholder: "Rol (Tank, Healer, DPS…)", maxlength: 40, value: r.name }),
    el("div", { class: "tools" },
      el("button", { type: "button", title: "Subir", onclick: () => row.previousElementSibling?.before(row) }, "↑"),
      el("button", { type: "button", title: "Bajar", onclick: () => row.nextElementSibling?.after(row) }, "↓"),
      el("button", { type: "button", title: "Quitar", onclick: () => row.remove() }, "✕")));
  box.append(row);
  setEmojiBtn(emojiBtn, r.emoji || "");
}
$("#ct-role-add").addEventListener("click", () => { addContentRole(); $("#ct-roles").lastElementChild.querySelector(".rname").focus(); });
$("#ct-new").addEventListener("click", () => openContentForm());
$("#ct-back").addEventListener("click", showTplList);

$("#ct-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  showError("#ct-error");
  const body = {
    name: $("#ct-form").name.value.trim(), emoji: $("#ct-emoji").dataset.code || "",
    roles: [...document.querySelectorAll("#ct-roles .ct-row")].map(row => ({
      emoji: row.querySelector(".emoji-btn").dataset.code || "", name: row.querySelector(".rname").value.trim(),
    })),
  };
  try {
    const c = S.editContent;
    await api(c ? "PUT" : "POST", c ? `/api/contents/${c.id}` : "/api/contents", body);
    await loadContents(); toast("Contenido guardado"); showTplList();
  } catch (err) { showError("#ct-error", err.message); }
});
$("#ct-delete").addEventListener("click", async () => {
  const c = S.editContent;
  if (!c || !confirm(`¿Borrar el contenido «${c.name}»?`)) return;
  try { await api("DELETE", `/api/contents/${c.id}`); await loadContents(); toast("Contenido borrado"); showTplList(); }
  catch (err) { showError("#ct-error", err.message); }
});

// Selector de cantidad con − y + (0 = sin límite)
function qtyInput(value, cls = "rmax") {
  const input = el("input", { class: cls, type: "number", min: 0, max: 99, value: value ?? 1, inputmode: "numeric" });
  const step = (d) => { input.value = Math.max(0, Math.min(99, (parseInt(input.value || "0", 10) || 0) + d)); input.dispatchEvent(new Event("input", { bubbles: true })); };
  const hint = el("span", { class: "qty-hint" });
  const sync = () => { hint.textContent = (parseInt(input.value || "0", 10) || 0) === 0 ? "sin límite" : ""; };
  input.addEventListener("input", sync); sync();
  return el("div", { class: "qty" },
    el("button", { type: "button", title: "Menos", onclick: () => step(-1) }, "−"), input,
    el("button", { type: "button", title: "Más", onclick: () => step(1) }, "+"), hint);
}

// ---------------------------------------------------------------- builds (solo el dueño)

// Rejilla como la del juego: bolsa, casco, capa / arma, pecho, secundaria / poción, botas, comida / montura
const GEAR = [["bag", "Bolsa"], ["head", "Casco"], ["cape", "Capa"], ["mainhand", "Arma"], ["armor", "Pecho"],
  ["offhand", "Secund."], ["potion", "Poción"], ["shoes", "Botas"], ["food", "Comida"], ["mount", "Montura"]];
const SLOT_TITLE = { bag: "Bolsa", head: "Casco", cape: "Capa", mainhand: "Arma", armor: "Pecho", offhand: "Mano secundaria", potion: "Poción", shoes: "Botas", food: "Comida", mount: "Montura" };
const SPELL_ORDER = ["q", "w", "e", "a", "p", "p2"];
const SLOT_ORDER = ["mainhand", "offhand", "head", "armor", "shoes", "cape", "bag", "potion", "food", "mount"];  // orden de las habilidades
const spellKey = (slot, k) => ({ q: "Q", w: "W", e: "E", p: "Pasiva", p2: "Pasiva 2", a: { head: "D", armor: "R", shoes: "F" }[slot] || "Activa" })[k];
const itemIcon = (it, size = 64) => `https://render.albiononline.com/v1/item/${it.t ? `T${it.t}_` : ""}${it.id}.png?size=${size}`;
const spellIcon = (sid) => `https://render.albiononline.com/v1/spell/${sid}.png`;
const canBuilds = () => !!(S.me?.is_owner || S.me?.can_templates);  // el resto solo puede verlas
const asBuild = (b) => typeof b === "string" ? { name: b, items: {}, spells: {} } : { items: {}, spells: {}, ...b };

async function loadAlbion() {
  if (S.albion) return S.albion;
  const r = await fetch("/static/albion.json");
  const d = await r.json();
  S.albion = { list: d.items, items: new Map(d.items.map(i => [i.id, i])), spells: d.spells };
  return S.albion;
}

async function showBuilds() {
  $("#b-list-wrap").hidden = false; $("#b-editor").hidden = true;
  try { await Promise.all([loadContents(), loadAlbion()]); } catch (err) { return toast(err.message, true); }
  $("#b-empty").hidden = S.contents.length > 0;
  $("#b-help").textContent = canBuilds()
    ? "Elige un contenido y crea las builds de cada rol: objetos y habilidades. Al apuntarse a un evento de ese contenido, el bot pregunta qué build lleva cada uno y se la enseña. Máx. 25 por rol."
    : "Las builds del gremio para cada contenido y rol. Pulsa «Ver build» para ver el equipo y las habilidades. ¿Tienes una build buena? Pulsa «Proponer build» y un Organizador la revisa.";
  if (!contentOf(S.buildsContent)) S.buildsContent = S.contents[0]?.id || null;
  drawBuildContents();
  drawBuildRoles();
  loadBuildRequests();
}

// ------------------------------------------------ propuestas de builds

const BR_STATUS = { pending: "⏳ Esperando revisión", accepted: "✅ Aceptada", rejected: "❌ Rechazada" };
async function loadBuildRequests() {
  let list;
  try { list = await api("GET", "/api/build-requests"); } catch (err) { return; }
  S.breqs = list;
  const org = canBuilds();
  const pending = list.filter(r => r.status === "pending");
  if (org) { S.me.build_requests = pending.length; drawBuildsTab(); }
  const when = (ts) => { const d = new Date(ts * 1000); return `${fmtDate(d)} ${fmtTime(d)}`; };
  const row = (r) => el("div", { class: "pay br-row" },
    el("span", {}, el("strong", {}, r.build.name),
      el("span", { class: "muted small" }, " · ", emojiNode(r.content_emoji), ` ${r.content} · `, emojiNode(r.role_emoji), ` ${r.role}`,
        org ? ` · de ${r.user}` : "", ` · ${when(r.created_at)}`),
      r.status !== "pending" ? el("span", { class: "muted small" }, ` · ${BR_STATUS[r.status]}${r.decided_by ? ` por ${r.decided_by}` : ""}${r.reason ? ` («${r.reason}»)` : ""}`) : null),
    r.status !== "pending" ? null
      : org ? el("button", { type: "button", class: "primary", onclick: () => openReview(r) }, "Revisar")
      : el("span", { class: "btns" }, el("span", { class: "muted small" }, BR_STATUS.pending),
          el("button", { type: "button", class: "ghost", onclick: () => openReview(r, true) }, "Ver"),
          el("button", { type: "button", class: "ghost", onclick: async (e) => {
            if (!confirm(`¿Retirar tu propuesta «${r.build.name}»?`)) return;
            e.target.disabled = true;
            try { await api("POST", `/api/build-requests/${r.id}/cancel`, {}); toast("Propuesta retirada"); loadBuildRequests(); }
            catch (err) { toast(err.message, true); e.target.disabled = false; } } }, "Retirar")));
  const box = $("#b-requests");
  if (!list.length) { box.hidden = true; return; }
  const done = list.filter(r => r.status !== "pending");
  box.hidden = false;
  box.replaceChildren(...[  // sin los null: replaceChildren los pintaría como texto «null»
    el("h3", {}, org ? `📨 Propuestas de builds${pending.length ? ` (${pending.length} por revisar)` : ""}` : "📨 Tus propuestas"),
    org && !pending.length ? el("p", { class: "muted small" }, "No hay propuestas por revisar.") : null,
    el("div", { class: "list" }, (org ? pending : list).map(row)),
    org && done.length ? el("details", { class: "hist" }, el("summary", { class: "muted small" }, `Decididas hace poco (${done.length})`),
      el("div", { class: "list" }, done.map(row))) : null].filter(Boolean));
}

function drawBuildsTab() {
  const n = canBuilds() ? S.me?.build_requests || 0 : 0;
  $("#tab-builds").textContent = n ? `Builds (${n})` : "Builds";
}

// Un Organizador revisa una propuesta en el editor (puede retocarla); quien la propuso solo la ve
function openReview(r, viewOnly = false) {
  const c = contentOf(r.content_id);
  const ri = c ? c.roles.findIndex(x => x.name.toLowerCase() === r.role.toLowerCase()) : -1;
  if (ri < 0) return toast("Ese contenido o rol ya no existe: recházala.", true);
  S.buildsContent = c.id;
  openBuildEditor(ri, -1, null, viewOnly ? "view" : "review", r);
}
function drawBuildContents() {
  $("#b-contents").replaceChildren(...S.contents.map(c => el("button", {
    type: "button", class: "chip ch" + (S.buildsContent === c.id ? " on" : ""),
    onclick: () => { S.buildsContent = c.id; drawBuildContents(); drawBuildRoles(); },
  }, emojiNode(c.emoji), c.emoji ? " " : "", c.name)));
}

function gearGrid(build, { mini = false, onSlot = null } = {}) {
  const A = S.albion;
  const main = A.items.get(build.items.mainhand);
  return el("div", { class: "gear" + (mini ? " mini" : "") }, GEAR.map(([slot, label]) => {
    let it = A.items.get(build.items[slot]);
    let ghost = false;
    if (slot === "offhand" && !it && main?.["2h"]) { it = main; ghost = true; }  // arma a dos manos: ocupa los dos huecos
    const props = { class: "slot" + (slot === "mount" ? " mount" : "") + (ghost ? " ghost" : ""), title: it ? `${SLOT_TITLE[slot]}: ${it.n}` : SLOT_TITLE[slot] };
    const kids = it ? el("img", { src: itemIcon(it, mini ? 40 : 96), alt: it.n, loading: "lazy" }) : label;
    if (onSlot && !(ghost)) return el("button", { ...props, type: "button", onclick: () => onSlot(slot) }, kids);
    return el("div", props, kids);
  }));
}

function chosenSpells(build) {
  const out = [];
  for (const slot of SLOT_ORDER) {
    const sp = build.spells?.[slot] || {};
    for (const k of SPELL_ORDER) if (sp[k]) out.push({ slot, k, sid: sp[k] });
  }
  return out;
}

function drawBuildRoles() {
  const c = contentOf(S.buildsContent);
  if (!c) return $("#b-roles").replaceChildren();
  const A = S.albion;
  $("#b-roles").replaceChildren(...c.roles.map((r, ri) => {
    const builds = (r.builds || []).map(asBuild);
    return el("div", { class: "b-role" },
      el("h3", {}, emojiNode(r.emoji), r.name, el("span", { class: "muted small" }, ` · ${builds.length} build${builds.length === 1 ? "" : "s"}`)),
      el("div", { class: "b-cards" },
        ...builds.map((b, bi) => el("div", { class: "b-card" },
          gearGrid(b, { mini: true }),
          el("div", { class: "b-info" },
            el("strong", {}, b.name),
            el("span", { class: "muted small" }, A.items.get(b.items.mainhand)?.n || "Sin arma"),
            el("div", { class: "b-sp" }, chosenSpells(b).map(x => el("img", { src: spellIcon(x.sid), alt: "", title: `${spellKey(x.slot, x.k)}: ${A.spells[x.sid] || x.sid}`, loading: "lazy" }))),
            b.notes ? el("div", { class: "b-notes" }, b.notes) : null,
            el("div", { class: "b-btns" }, canBuilds()
              ? [el("button", { type: "button", class: "ghost", onclick: () => openBuildEditor(ri, bi) }, "Editar"),
                 el("button", { type: "button", class: "ghost", onclick: () => openDuplicate(ri, bi) }, "Duplicar")]
              : el("button", { type: "button", class: "b-view", onclick: () => openBuildEditor(ri, bi) }, "👁 Ver build"))))),
        builds.length < 25 ? el("button", { type: "button", class: "b-new", onclick: () => openBuildEditor(ri, -1) },
          canBuilds() ? `+ Nueva build de ${r.name}` : `📨 Proponer build de ${r.name}`) : null));
  }));
}

// ------------------------------------------------ editor de una build

// to = {cid, ri}: duplicar la build en ese contenido y rol (puede ser otro contenido)
// mode: edit (dueño/Organizador) · view (solo ver) · propose (cualquiera: nueva propuesta) · review (Organizador decide)
function openBuildEditor(ri, bi, to = null, mode = null, req = null) {
  const from = contentOf(S.buildsContent);
  const src = req ? asBuild(req.build) : bi >= 0 ? asBuild(from.roles[ri].builds[bi]) : { name: "", items: {}, spells: {} };
  const cid = to ? to.cid : from.id, tri = to ? to.ri : ri;
  const c = contentOf(cid), role = c.roles[tri];
  S.be = { cid, ri: tri, bi: to ? -1 : bi, build: JSON.parse(JSON.stringify(src)) };
  if (to) {
    const taken = new Set((role.builds || []).map(x => asBuild(x).name.toLowerCase()));
    if (taken.has(src.name.toLowerCase())) S.be.build.name = `${src.name} (copia)`;
  }
  S.be.mode = mode || (canBuilds() ? "edit" : bi >= 0 ? "view" : "propose");
  S.be.req = req;
  S.be.ro = S.be.mode === "view";
  $("#be-title").textContent = S.be.mode === "review" ? `Propuesta: ${src.name}` : S.be.mode === "propose" ? "Proponer build"
    : S.be.ro ? src.name : S.be.bi >= 0 ? `Editar: ${src.name}` : to ? `Copia de ${src.name}` : "Nueva build";
  $("#be-save").textContent = { edit: "Guardar build", propose: "📨 Enviar propuesta", review: "✅ Aceptar build" }[S.be.mode] || "";
  $("#be-delete").textContent = S.be.mode === "review" ? "❌ Rechazar" : "Borrar build";
  $("#be-name").closest("label").hidden = S.be.ro;
  $("#be-notes").readOnly = S.be.ro;
  $("#be-notes").closest("label").hidden = S.be.ro && !S.be.build.notes;
  $("#be-save").hidden = S.be.ro;
  $("#b-editor .gear-hint").hidden = S.be.ro;
  $("#be-sub").replaceChildren(`${contentLabel(c)} · `, emojiNode(role.emoji) || "", ` ${role.name}`,
    req ? ` · propuesta de ${req.user}` : "",
    S.be.mode === "propose" ? " · un Organizador la revisará antes de que se pueda elegir" : "",
    S.be.mode === "review" ? " · puedes retocarla antes de aceptarla" : "");
  $("#be-name").value = S.be.build.name;
  $("#be-notes").value = S.be.build.notes || "";
  $("#be-delete").hidden = S.be.mode === "review" ? false : (S.be.bi < 0 || S.be.ro || S.be.mode !== "edit");
  showError("#be-error");
  $("#b-list-wrap").hidden = true; $("#b-editor").hidden = false;
  drawEditor(); window.scrollTo({ top: 0 });
}

// Ventana «Duplicar en…»: elegir contenido y rol de destino
function openDuplicate(ri, bi) {
  const from = contentOf(S.buildsContent);
  const src = asBuild(from.roles[ri].builds[bi]);
  const roleName = from.roles[ri].name.toLowerCase();
  $("#dup-title").textContent = `Duplicar «${src.name}»`;
  const cSel = $("#dup-content"), rSel = $("#dup-role");
  cSel.replaceChildren(...S.contents.map(c => el("option", { value: c.id }, contentLabel(c))));
  cSel.value = String(from.id);
  const drawRoles = () => {
    const c = contentOf(+cSel.value);
    rSel.replaceChildren(...c.roles.map((r, i) => el("option", { value: i }, `${r.emoji} ${r.name}`.trim() + ((r.builds || []).length >= 25 ? " (lleno)" : ""))));
    const same = c.roles.findIndex(r => r.name.toLowerCase() === roleName);
    rSel.value = String(same >= 0 ? same : 0);
    showError("#dup-error");
  };
  cSel.onchange = drawRoles;
  drawRoles();
  $("#dup-ok").onclick = () => {
    const c = contentOf(+cSel.value), tri = +rSel.value;
    if ((c.roles[tri].builds || []).length >= 25) return showError("#dup-error", "Ese rol ya tiene 25 builds.");
    $("#dup-pop").hidden = true;
    openBuildEditor(ri, bi, { cid: c.id, ri: tri });
  };
  $("#dup-pop").hidden = false;
}
$("#dup-close").addEventListener("click", () => ($("#dup-pop").hidden = true));
$("#dup-pop").addEventListener("mousedown", (e) => { if (e.target.id === "dup-pop") $("#dup-pop").hidden = true; });

function drawEditor() {
  const b = S.be.build;
  const ro = S.be.ro;
  $("#be-gear").replaceWith(Object.assign(gearGrid(b, { onSlot: ro ? null : openItemPicker }), { id: "be-gear" }));
  const A = S.albion;
  const blocks = [];
  for (const slot of SLOT_ORDER) {
    const it = A.items.get(b.items[slot]);
    if (!it?.sp) continue;
    b.spells[slot] = b.spells[slot] || {};
    const rows = SPELL_ORDER.filter(k => it.sp[k]?.length && (!ro || b.spells[slot][k])).map(k => {
      const opts = ro ? [b.spells[slot][k]] : it.sp[k];  // solo ver: únicamente la elegida
      if (opts.length === 1 && !b.spells[slot][k]) b.spells[slot][k] = opts[0];  // única opción: ya elegida
      const cur = b.spells[slot][k];
      return el("div", { class: "sp-row" }, el("span", { class: "sp-key" }, spellKey(slot, k)),
        el("div", { class: "sp-opts" },
          ...opts.map(sid => el("button", { type: "button", class: "sp-opt" + (cur === sid ? " on" : ""), title: A.spells[sid] || sid,
            onclick: () => { if (ro) return; b.spells[slot][k] = cur === sid ? undefined : sid; drawEditor(); } },
            el("img", { src: spellIcon(sid), alt: A.spells[sid] || sid, loading: "lazy" }))),
          el("span", { class: "sp-name" }, cur ? A.spells[cur] || cur : el("span", { class: "muted" }, "sin elegir"))));
    });
    if (ro && !rows.length) continue;
    blocks.push(el("div", { class: "sp-item" }, el("h4", {}, el("img", { src: itemIcon(it, 64), alt: "" }), `${SLOT_TITLE[slot]}: ${it.n}`), rows));
  }
  $("#be-spells").replaceChildren(...(blocks.length ? blocks : [el("p", { class: "muted" }, ro ? "Esta build no tiene habilidades elegidas." : "Elige arma, casco, pecho y botas para ver sus habilidades.")]));
}

function openItemPicker(slot) {
  const A = S.albion;
  const pool = A.list.filter(i => i.s === slot);
  $("#ip-title").textContent = `Elegir ${SLOT_TITLE[slot].toLowerCase()}`;
  const input = $("#ip-search");
  input.value = "";
  const draw = () => {
    const q = norm(input.value.trim());
    const shown = pool.filter(i => !q || norm(i.n).includes(q)).slice(0, 150);
    $("#ip-list").replaceChildren(...shown.map(i => el("button", { type: "button", class: "ip-item", onclick: () => pickItem(slot, i.id) },
      el("img", { src: itemIcon(i, 64), alt: "", loading: "lazy" }),
      el("span", {}, i.n, i["2h"] ? el("span", { class: "muted" }, " · dos manos") : null))));
    if (!shown.length) $("#ip-list").append(el("p", { class: "muted" }, "Nada coincide."));
  };
  input.oninput = draw;
  input.onkeydown = (e) => { if (e.key === "Enter") { e.preventDefault(); $("#ip-list .ip-item")?.click(); } if (e.key === "Escape") closeItemPicker(); };
  $("#ip-clear").onclick = () => pickItem(slot, null);
  draw();
  $("#item-pop").hidden = false;
  input.focus();
}
function closeItemPicker() { $("#item-pop").hidden = true; }
$("#ip-close").addEventListener("click", closeItemPicker);
$("#item-pop").addEventListener("mousedown", (e) => { if (e.target.id === "item-pop") closeItemPicker(); });

function pickItem(slot, id) {
  const b = S.be.build;
  if (b.items[slot] !== id) delete b.spells[slot];  // otro objeto: otras habilidades
  if (id) b.items[slot] = id; else delete b.items[slot];
  if (slot === "mainhand" && S.albion.items.get(id)?.["2h"]) { delete b.items.offhand; delete b.spells.offhand; }
  closeItemPicker(); drawEditor();
}

function cleanBuild(b) {
  const spells = {};
  for (const [slot, sp] of Object.entries(b.spells || {})) {
    const picked = Object.fromEntries(Object.entries(sp || {}).filter(([, v]) => v));
    if (b.items[slot] && Object.keys(picked).length) spells[slot] = picked;
  }
  const out = { name: b.name.trim(), items: { ...b.items }, spells };
  if (b.notes?.trim()) out.notes = b.notes.trim();
  return out;
}

async function saveBuilds(role, builds) {
  const c = contentOf(S.be.cid);
  const r = await api("PUT", `/api/contents/${c.id}/builds`, { roles: [{ name: role.name, builds }] });
  await loadContents();
  return r.events_updated || 0;
}

$("#be-save").addEventListener("click", async () => {
  const b = S.be.build;
  b.name = $("#be-name").value; b.notes = $("#be-notes").value;
  if (!b.name.trim()) return showError("#be-error", "Ponle un nombre a la build.");
  const role = contentOf(S.be.cid).roles[S.be.ri];
  if (S.be.mode === "propose") {
    if (!b.items.mainhand) return showError("#be-error", "Elige al menos el arma.");
    try { await api("POST", "/api/build-requests", { content_id: S.be.cid, role: role.name, build: cleanBuild(b) });
          toast("📨 Propuesta enviada: te avisaremos por MD cuando la revisen"); S.buildsContent = S.be.cid; showBuilds(); }
    catch (err) { showError("#be-error", err.message); }
    return;
  }
  if (S.be.mode === "review") {
    try { const r = await api("POST", `/api/build-requests/${S.be.req.id}/accept`, { build: cleanBuild(b) });
          await loadContents(); toast(`✅ Build «${b.name.trim()}» aceptada` + (r.events_updated ? ` · ${r.events_updated} evento(s) abierto(s) actualizado(s)` : "")); showBuilds(); }
    catch (err) { showError("#be-error", err.message); }
    return;
  }
  const builds = (role.builds || []).map(asBuild);
  if (S.be.bi >= 0) builds[S.be.bi] = cleanBuild(b); else builds.push(cleanBuild(b));
  try { const n = await saveBuilds(role, builds); S.buildsContent = S.be.cid; toast(n ? `Build guardada · ${n} evento${n > 1 ? "s" : ""} abierto${n > 1 ? "s" : ""} actualizado${n > 1 ? "s" : ""}` : "Build guardada"); showBuilds(); }
  catch (err) { showError("#be-error", err.message); }
});
$("#be-delete").addEventListener("click", async () => {
  if (S.be.mode === "review") {
    const reason = prompt(`¿Rechazar «${S.be.req.build.name}» de ${S.be.req.user}?\n\nMotivo (opcional, se lo enviamos por MD):`);
    if (reason === null) return;
    try { await api("POST", `/api/build-requests/${S.be.req.id}/reject`, { reason }); toast("Propuesta rechazada"); showBuilds(); }
    catch (err) { showError("#be-error", err.message); }
    return;
  }
  const role = contentOf(S.be.cid).roles[S.be.ri];
  const builds = (role.builds || []).map(asBuild);
  if (!confirm(`¿Borrar la build «${builds[S.be.bi].name}»?`)) return;
  builds.splice(S.be.bi, 1);
  try { const n = await saveBuilds(role, builds); toast(n ? `Build borrada · ${n} evento${n > 1 ? "s" : ""} abierto${n > 1 ? "s" : ""} actualizado${n > 1 ? "s" : ""}` : "Build borrada"); showBuilds(); }
  catch (err) { showError("#be-error", err.message); }
});
$("#be-back").addEventListener("click", showBuilds);

// ---------------------------------------------------------------- imagen de la plantilla (archivo, GIF o enlace)

function setTplImage(url) {
  $("#tpl-form").image_url.value = url || "";
  const img = $("#img-prev");
  img.hidden = !url; $("#img-empty").hidden = !!url; $("#img-clear").hidden = !url;
  if (url) img.src = url; else img.removeAttribute("src");
  if (typeof updateTplPreview === "function" && !$("#tpl-form-wrap").hidden) updateTplPreview();
}
$("#img-prev").addEventListener("error", () => {
  if ($("#tpl-form").image_url.value) showError("#img-error", "No se puede ver esa imagen. Si es un enlace, tiene que llevar directo a la imagen (acabar en .png, .jpg, .gif…), no a una página.");
});
$("#img-prev").addEventListener("load", () => showError("#img-error"));

async function uploadImage(file) {
  showError("#img-error");
  if (!file) return;
  if (!/^image\/(png|jpeg|gif|webp)$/.test(file.type)) return showError("#img-error", "Solo PNG, JPG, WebP o GIF.");
  if (file.size > 8 * 1024 * 1024) return showError("#img-error", "La imagen pesa más de 8 MB. Usa una más pequeña.");
  $("#img-busy").hidden = false;
  try {
    const r = await fetch("/api/images", { method: "POST", body: file, headers: { "Content-Type": file.type }, credentials: "same-origin" });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(d.error || `Error ${r.status}`);
    setTplImage(d.url); toast("Imagen subida");
  } catch (err) { showError("#img-error", err.message); }
  finally { $("#img-busy").hidden = true; }
}
$("#img-pick").addEventListener("click", () => $("#img-file").click());
$("#img-drop").addEventListener("click", () => $("#img-file").click());
$("#img-file").addEventListener("change", (e) => { uploadImage(e.target.files[0]); e.target.value = ""; });
$("#img-clear").addEventListener("click", () => { setTplImage(""); showError("#img-error"); });
$("#img-link").addEventListener("click", () => { $("#img-linkrow").hidden = false; $("#img-url").value = /^https?:/.test($("#tpl-form").image_url.value) ? $("#tpl-form").image_url.value : ""; $("#img-url").focus(); });
const useLink = () => {
  const v = $("#img-url").value.trim();
  if (v && !/^https?:\/\/\S+$/.test(v)) return showError("#img-error", "El enlace tiene que empezar por http:// o https://");
  setTplImage(v); $("#img-linkrow").hidden = true;
};
$("#img-url-ok").addEventListener("click", useLink);
$("#img-url").addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); useLink(); } });
const drop = $("#img-drop");
drop.addEventListener("dragover", (e) => { e.preventDefault(); drop.classList.add("over"); });
drop.addEventListener("dragleave", () => drop.classList.remove("over"));
drop.addEventListener("drop", (e) => {
  e.preventDefault(); drop.classList.remove("over");
  const file = e.dataTransfer.files[0];
  if (file) return uploadImage(file);
  const url = e.dataTransfer.getData("text/uri-list") || e.dataTransfer.getData("text/plain");  // imagen arrastrada desde otra web
  if (/^https?:\/\//.test(url)) setTplImage(url.trim());
});
// Ctrl+V con una imagen copiada, en cualquier parte del formulario de la plantilla
document.addEventListener("paste", (e) => {
  if ($("#tpl-form-wrap").hidden) return;
  const file = [...(e.clipboardData?.files || [])].find(f => f.type.startsWith("image/"));
  if (file) { e.preventDefault(); uploadImage(file); }
});

// ---------------------------------------------------------------- plantillas

function showTplList() {
  $("#tpl-list-wrap").hidden = false; $("#tpl-form-wrap").hidden = true; $("#ct-form").hidden = true;
  drawContents();
  $("#tpl-list").replaceChildren(...S.templates.map(t => el("div", { class: "item", style: `--c:${t.color}` },
    el("div", { class: "info" }, el("strong", {}, t.name),
      el("span", { class: "muted small" }, `${contentLabel(contentOf(t.content_id))} · ${t.roles.length} roles`)),
    el("div", { class: "btns" }, el("button", { class: "ghost", onclick: () => openTplForm(t) }, "Editar")))));
  if (!S.templates.length) $("#tpl-list").append(el("p", { class: "muted" }, "Aún no hay plantillas. Crea la primera."));
}

const DEFAULT_ROLES = [
  { emoji: "🛡️", name: "Tank", max: 1 }, { emoji: "💚", name: "Healer", max: 1 },
  { emoji: "🔮", name: "Support", max: 1 }, { emoji: "⚔️", name: "DPS", max: 0 },
];

function openTplForm(t = null) {
  S.editTpl = t;
  const f = $("#tpl-form");
  f.name.value = t?.name || ""; f.title.value = t?.title || ""; f.description.value = t?.description || "";
  setTplImage(t?.image_url || "");
  $("#img-linkrow").hidden = true; showError("#img-error");
  const sel = $("#tpl-content");
  sel.replaceChildren(el("option", { value: "" }, S.contents.length ? "— Elige el contenido —" : "— No hay contenidos: los crea el dueño —"),
    ...S.contents.map(c => el("option", { value: c.id }, contentLabel(c))));
  const current = t && contentOf(t.content_id);
  sel.value = current ? String(current.id) : "";
  fillRolesFromContent(t ? t.roles : null);
  $("#tpl-form-title").textContent = t ? `Editar: ${t.name}` : "Nueva plantilla";
  $("#tpl-delete").hidden = !t;
  showError("#tpl-error", t && !current ? "Esta plantilla aún no tiene contenido: elígelo para poder guardarla." : "");
  $("#tpl-list-wrap").hidden = true; $("#ct-form").hidden = true; $("#tpl-form-wrap").hidden = false;
  updateTplPreview(); window.scrollTo({ top: 0 });
}

// Pone los roles del contenido elegido. Si se pasan roles (plantilla guardada), conserva sus plazas y su orden.
function fillRolesFromContent(saved) {
  const c = contentOf(+$("#tpl-content").value);
  $("#roles-box").replaceChildren();
  $("#roles-empty").hidden = !!c;
  if (c) {
    const byName = new Map(c.roles.map(r => [r.name.toLowerCase(), r]));
    const keep = (saved || []).filter(r => byName.has(r.name.toLowerCase()));
    const list = keep.length ? keep.map(r => ({ ...byName.get(r.name.toLowerCase()), max: r.max }))
      : c.roles.map(r => ({ ...r, max: 1 }));
    $("#roles-box").append(el("div", { class: "role-head" }, el("span"), el("span", {}, "Rol"), el("span", {}, "Cantidad"), el("span")));
    for (const r of list) addRoleRow(r);
  }
  drawRoleAdd();
}
$("#tpl-content").addEventListener("change", () => {
  let saved = [...document.querySelectorAll("#roles-box .role-row")].map(row => ({ name: row.dataset.name, max: +row.querySelector(".rmax").value }));
  if (!saved.length) saved = S.editTpl?.roles || [];  // plantilla vieja sin contenido: conservar sus cantidades
  fillRolesFromContent(saved); updateTplPreview();
});

function drawRoleAdd() {
  const c = contentOf(+$("#tpl-content").value);
  const used = new Set([...document.querySelectorAll("#roles-box .role-row")].map(r => r.dataset.name.toLowerCase()));
  const missing = c ? c.roles.filter(r => !used.has(r.name.toLowerCase())) : [];
  const sel = $("#role-add");
  sel.hidden = !missing.length;
  sel.replaceChildren(el("option", { value: "" }, "+ Añadir rol…"), ...missing.map(r => el("option", { value: r.name }, `${r.emoji} ${r.name}`.trim())));
}
$("#role-add").addEventListener("change", () => {
  const c = contentOf(+$("#tpl-content").value);
  const r = c?.roles.find(x => x.name === $("#role-add").value);
  if (r) addRoleRow({ ...r, max: 1 });
  drawRoleAdd(); updateTplPreview();
});

function addRoleRow(r) {
  const box = $("#roles-box");
  if (box.querySelectorAll(".role-row").length >= 20) return toast("Máximo 20 roles", true);
  const builds = (r.builds || []).map(b => typeof b === "string" ? b : b.name);
  const row = el("div", { class: "role-row", "data-name": r.name, "data-emoji": r.emoji || "" },
    el("div", { class: "remo" }, emojiNode(r.emoji) || "·"),
    el("div", { class: "rstatic" }, el("strong", {}, r.name),
      el("span", { class: "muted small", title: builds.join(", ") }, builds.length ? builds.join(", ") : "sin builds")),
    qtyInput(r.max ?? 1),
    el("div", { class: "tools" },
      el("button", { type: "button", title: "Subir", onclick: () => { row.previousElementSibling?.before(row); updateTplPreview(); } }, "↑"),
      el("button", { type: "button", title: "Bajar", onclick: () => { row.nextElementSibling?.after(row); updateTplPreview(); } }, "↓"),
      el("button", { type: "button", title: "Quitar", onclick: () => { row.remove(); drawRoleAdd(); updateTplPreview(); } }, "✕")));
  box.append(row);
}

function readTplForm() {
  const f = $("#tpl-form");
  return {
    content_id: +$("#tpl-content").value || null,
    name: f.name.value, title: f.title.value, description: f.description.value,
    color: S.editTpl?.color || "#5865f2", image_url: f.image_url.value.trim(),
    mention: S.me.event_mention,
    roles: [...document.querySelectorAll("#roles-box .role-row")].map(row => ({
      emoji: row.dataset.emoji, name: row.dataset.name,
      max: Math.max(0, parseInt(row.querySelector(".rmax").value || "0", 10) || 0),
    })),
  };
}
function updateTplPreview() {
  const d = readTplForm();
  renderPreview($("#tpl-preview"), { ...d, start: Math.floor(nextHour().getTime() / 1000) });
}
$("#tpl-form").addEventListener("input", updateTplPreview);
$("#tpl-form").addEventListener("change", updateTplPreview);
$("#tpl-new").addEventListener("click", () => openTplForm());
$("#tpl-back").addEventListener("click", showTplList);

$("#tpl-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  showError("#tpl-error");
  try {
    const t = S.editTpl;
    await api(t ? "PUT" : "POST", t ? `/api/templates/${t.id}` : "/api/templates", readTplForm());
    await Promise.all([loadTemplates(), loadContents()]); toast("Plantilla guardada"); showTplList();
  } catch (err) { showError("#tpl-error", err.message); }
});
$("#tpl-delete").addEventListener("click", async () => {
  const t = S.editTpl;
  if (!t || !confirm(`¿Borrar la plantilla «${t.name}»? Los eventos ya publicados no se tocan.`)) return;
  try { await api("DELETE", `/api/templates/${t.id}`); await Promise.all([loadTemplates(), loadContents()]); toast("Plantilla borrada"); showTplList(); }
  catch (err) { showError("#tpl-error", err.message); }
});

// ---------------------------------------------------------------- splits (solo el dueño)

const money = (n) => (n || 0).toLocaleString("es-ES");
const ON = { bags: "bolsas", items: "items", total: "total" };

// «Añadir split»: actividad ya terminada, sin apuntados; se abre su página para elegir jugadores y cantidades
$("#ns-open").addEventListener("click", () => {
  const f = $("#ns-form"), d = new Date();
  f.title.value = "Gankeo"; f.date.value = dateVal(d); f.time.value = timeVal(d);
  $("#ns-error").hidden = true; f.hidden = false; $("#ns-open").hidden = true; f.title.focus(); f.title.select();
});
$("#ns-cancel").addEventListener("click", () => { $("#ns-form").hidden = true; $("#ns-open").hidden = false; });
$("#ns-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const f = e.target, btn = f.querySelector("button[type=submit]");
  const start_ts = Math.floor(new Date(`${f.date.value}T${f.time.value}`).getTime() / 1000);
  btn.disabled = true; $("#ns-error").hidden = true;
  try {
    const r = await api("POST", "/api/split/new", { title: f.title.value.trim(), start_ts });
    f.hidden = true; $("#ns-open").hidden = false;
    openSplitPage(r.id);
  } catch (err) { $("#ns-error").textContent = err.message; $("#ns-error").hidden = false; }
  finally { btn.disabled = false; }
});

async function loadSplits() {
  let d;
  try { d = await api("GET", "/api/split"); } catch (err) { return toast(err.message, true); }
  S.splits = d;
  const evRow = (ev) => el("div", { class: "pay" + (ev.skip ? " skipped" : "") },
    el("span", {}, el("strong", {}, ev.title), el("span", { class: "muted small" },
      ` · ${fmtDate(new Date(ev.start_ts * 1000))} ${fmtTime(new Date(ev.start_ts * 1000))} · ${ev.players} jugadores`)),
    ev.split ? el("span", { class: "muted small" }, "✅ Repartido")
      : ev.skip ? el("button", { type: "button", class: "ghost", onclick: (e) => skipEvent(ev, false, e.target) }, "↩️ Recuperar")
      : ev.no_split ? el("button", { type: "button", class: "ghost", onclick: (e) => noSplitEvent(ev, false, e.target) }, "↩️ Volver a pendientes")
      : el("span", { class: "btns" },
          el("button", { type: "button", class: "ghost", onclick: (e) => skipEvent(ev, true, e.target), title: "No se hizo: quitar de pendientes y de la asistencia" }, "🗑️ No se hizo"),
          el("button", { type: "button", class: "ghost", onclick: (e) => noSplitEvent(ev, true, e.target), title: "Se hizo pero no hay nada que repartir: cuenta la asistencia" }, "🚫 Sin split"),
          el("button", { type: "button", class: "primary", onclick: () => { location.hash = `split-${ev.id}`; openSplitPage(ev.id); } }, "💰 Repartir")));
  const live = d.events.filter(e => !e.skip && !e.no_split), skipped = d.events.filter(e => e.skip),
    nosplit = d.events.filter(e => e.no_split && !e.skip);
  $("#pend-list").replaceChildren(...live.map(evRow));
  if (!live.length) $("#pend-list").append(el("p", { class: "muted" }, "No hay eventos pendientes en los últimos 30 días."));
  if (nosplit.length) $("#pend-list").append(el("details", { class: "hist" },
    el("summary", { class: "muted small" }, `Sin split (${nosplit.length})`),
    el("div", { class: "list" }, nosplit.map(evRow))));
  if (skipped.length) $("#pend-list").append(el("details", { class: "hist" },
    el("summary", { class: "muted small" }, `Marcados como «no se hizo» (${skipped.length})`),
    el("div", { class: "list" }, skipped.map(evRow))));
  const canc = d.cancelled || [];
  if (canc.length) $("#pend-list").append(el("details", { class: "hist" },
    el("summary", { class: "muted small" }, `Cancelados (${canc.length}) · si alguno sí se hizo, recupéralo aquí`),
    el("div", { class: "list" }, canc.map(ev => {
      const past = ev.start_ts * 1000 <= Date.now();
      return el("div", { class: "pay skipped" },
        el("span", {}, el("strong", {}, ev.title), el("span", { class: "muted small" },
          ` · ${fmtDate(new Date(ev.start_ts * 1000))} ${fmtTime(new Date(ev.start_ts * 1000))} · ${ev.players} apuntados · ❌ cancelado`)),
        el("span", { class: "btns" },
          el("button", { type: "button", class: "ghost", onclick: (e) => retimeEvent(ev, e.target),
            title: "Ponle otra hora: si es futura vuelve a estar abierto en #content" }, "🕒 Cambiar hora"),
          past ? null : el("button", { type: "button", class: "ghost", onclick: (e) => restoreEvent(ev, false, e.target),
            title: "Aún no ha empezado: vuelve a estar abierto en #content" }, "↩️ Reactivar"),
          el("button", { type: "button", class: "primary", onclick: (e) => restoreEvent(ev, true, e.target),
            title: "Se hizo: vuelve a pendientes con sus apuntados para repartir" }, "✅ Sí se hizo")));
    }))));
  $("#disc-box").replaceChildren(); for (const x of d.discounts) addDiscRow(x);
  drawHistory(d.history);
}

function addDiscRow(x = { name: "", percent: "", on: "items" }) {
  if ($("#disc-box").children.length >= 10) return toast("Como mucho 10 descuentos", true);
  const on = el("select", { class: "don" }, el("option", { value: "items" }, "a items"), el("option", { value: "bags" }, "a bolsas"), el("option", { value: "total" }, "al total"));
  on.value = x.on;
  const row = el("div", { class: "disc-row" },
    el("input", { class: "dname", placeholder: "Impuesto mercado, reparaciones…", maxlength: 40, value: x.name }),
    el("input", { class: "dpct", type: "number", min: 0, max: 100, step: "any", placeholder: "%", value: x.percent }),
    on, el("button", { type: "button", class: "xdel", title: "Quitar", onclick: () => row.remove() }, "✕"));
  $("#disc-box").append(row);
}
$("#disc-add").addEventListener("click", () => { addDiscRow(); $("#disc-box").lastElementChild.querySelector(".dname").focus(); });
$("#disc-save").addEventListener("click", async () => {
  const discounts = [...document.querySelectorAll("#disc-box .disc-row")].map(r => ({
    name: r.querySelector(".dname").value.trim(), percent: parseFloat(r.querySelector(".dpct").value), on: r.querySelector(".don").value }));
  showError("#disc-error");
  try { await api("PUT", "/api/split/discounts", { discounts }); toast("Descuentos guardados"); }
  catch (err) { showError("#disc-error", err.message); }
});

// ---------------------------------------------------------------- página de un reparto

const breakdown = (r, nPlayers) => {
  const line = (label, value, cls = "") => el("div", { class: "sl " + cls }, el("span", {}, label), el("span", {}, value));
  const g = r.gross;
  const per = new Map();  // lo que cobra cada persona: su parte + sus costes extra
  for (const p of r.payouts) {
    const cur = per.get(p.user_id) || { name: p.name, total: 0, parts: [] };
    cur.total += p.amount; cur.parts.push(`${p.concept === "Parte" ? "parte" : p.concept.toLowerCase()} ${money(p.amount)}`);
    per.set(p.user_id, cur);
  }
  return [el("div", { class: "sim" },
    r.buyer ? line("🛒 Compra el loot", r.buyer) : null,
    line("👜 Bolsas", money(g.bags)), line("🎒 Items", money(g.items)), line("🧮 Bruto", money(g.gross), "strong"),
    ...g.discounts.map(d => line(`🏷️ ${d.name} (${d.percent} % de ${ON[d.on]})`, "−" + money(d.amount), "neg")),
    g.discounts.length && r.buyer ? line(r.to_guild ? "↳ va al bote del gremio" : "↳ rebaja del loot, no va a nadie",
      r.to_guild ? money(r.to_guild) : "", "muted") : null,
    line("💰 Neto", money(r.net), "strong"),
    ...r.extras.map(x => line(`🧾 ${x.label} → ${x.who}`, "−" + money(x.amount), "neg")),
    line(`📋 Se reparte entre ${nPlayers}`, money(r.pot), "strong"),
    ...r.bonus.map(b => line(`➕ ${b.name} +${b.percent} %`, "+" + money(b.amount))),
    line(r.bonus.length ? "🪙 Parte normal" : "🪙 Cada jugador", money(r.per), "big"),
    r.leftover ? line("Sobra por redondeo (no se paga)", money(r.leftover), "muted") : null),
    el("h3", { class: "muted", style: "margin-top:16px" }, "Quién cobra qué"),
    el("div", { class: "list" }, [...per.values()].sort((a, b) => b.total - a.total).map(p =>
      el("div", { class: "pay" }, el("span", {}, el("strong", {}, p.name), el("span", { class: "muted small" }, " · " + p.parts.join(" + "))), el("strong", {}, money(p.total)))))];
};

async function openSplitPage(id) {
  setTab("splitpage");
  for (const b of document.querySelectorAll("#tabs button")) b.classList.remove("active");
  $("#sp-body").hidden = true; $("#sp-closed").hidden = true;
  let d;
  try { d = await api("GET", `/api/split/event/${id}`); }
  catch (err) { $("#sp-title").textContent = "Reparto"; $("#sp-sub").textContent = ""; $("#sp-closed").replaceChildren(el("p", {}, err.message)); $("#sp-closed").hidden = false; return; }
  S.sp = d;
  const when = new Date(d.start_ts * 1000);
  $("#sp-title").textContent = `💰 Reparto · ${d.title}`;
  $("#sp-sub").textContent = `${fmtDate(when)} ${fmtTime(when)} · creado por ${d.creator}`;
  if (d.split || d.skip || d.no_split || d.status !== "closed") {
    $("#sp-closed").replaceChildren(el("p", {}, d.split ? "✅ Este evento ya se repartió."
      : d.skip ? "Este evento está marcado como «no se hizo». Recupéralo en la pestaña Splits si quieres repartirlo."
      : d.no_split ? "Este evento está marcado como «sin split». Vuélvelo a pendientes en la pestaña Splits si quieres repartirlo."
      : "Este evento todavía no ha terminado (o está cancelado). Se reparte cuando termina."));
    $("#sp-closed").hidden = false; return;
  }
  $("#sp-bags").value = ""; $("#sp-items").value = "";
  $("#sp-disc").replaceChildren(...d.discounts.map(x => el("label", { class: "check" },
    el("input", { type: "checkbox", checked: true, "data-name": x.name }), ` ${x.name} · ${x.percent} % ${x.on === "total" ? "al total" : "a " + ON[x.on]}`)));
  if (!d.discounts.length) $("#sp-disc").append(el("p", { class: "muted small" }, "No hay descuentos definidos."));
  $("#sp-extras").replaceChildren(); $("#sp-bonus").replaceChildren();
  S.sp.added = [];
  $("#sp-buyer").replaceChildren(el("option", { value: "guild" }, "🏛️ El gremio"),
    ...d.members.map(m => el("option", { value: m.user_id }, m.name)));
  $("#sp-buyer").value = "guild";
  $("#sp-players").replaceChildren(...d.players.map(p => el("label", { class: "check" },
    el("input", { type: "checkbox", checked: true, "data-uid": p.user_id }), " ", el("strong", {}, p.name), el("span", { class: "muted small" }, ` · ${p.role}`))));
  if (!d.players.length) $("#sp-players").append(el("p", { class: "muted small", id: "sp-none" }, "Nadie se apuntó a este evento."));
  refreshAddWho();
  $("#sp-result").replaceChildren(el("p", { class: "muted" }, "Pon la plata de las bolsas y/o los items."));
  $("#sp-where").textContent = d.announce_in;
  $("#sp-pay").disabled = true; showError("#sp-error");
  $("#sp-prefill").hidden = true;
  if (d.prefill) applyPrefill(d.prefill);
  $("#sp-body").hidden = false;
}

// Reparto cancelado/deshecho: se carga lo que se rellenó para modificarlo en vez de empezar de cero
function applyPrefill(p) {
  $("#sp-bags").value = p.bags || ""; $("#sp-items").value = p.items || "";
  if (Array.isArray(p.discounts)) for (const i of document.querySelectorAll("#sp-disc input")) i.checked = p.discounts.includes(i.dataset.name);
  for (const uid of p.add || []) {
    if (!S.sp.members.some(m => m.user_id === uid)) continue;
    $("#sp-add-who").value = uid; $("#sp-add").click();
  }
  const ex = new Set(p.exclude || []);
  for (const i of document.querySelectorAll("#sp-players input:not([data-added])")) i.checked = !ex.has(i.dataset.uid);
  if (p.buyer && [...$("#sp-buyer").options].some(o => o.value === p.buyer)) $("#sp-buyer").value = p.buyer;
  for (const x of p.extras || []) addSpExtra({ name: x.name || "", value: x.value || "0", qty: x.qty || 1, to: x.to || "creator" });
  for (const b of p.bonus || []) addSpBonus(b);
  $("#sp-prefill").textContent = `✏️ Cargado lo que pusiste en el reparto #${p.split_id} (cancelado). Cambia lo que haga falta y vuelve a pagar.`;
  $("#sp-prefill").hidden = false;
  spRecalc();
}

const whoOptions = (withCreator) => [
  ...(withCreator ? [el("option", { value: "creator" }, `${S.sp.creator} (creador)`)] : [el("option", { value: "" }, "Elige jugador…")]),
  ...[...S.sp.players, ...S.sp.added].map(p => el("option", { value: p.user_id }, p.name))];

// jugadores añadidos a mano (fueron sin apuntarse)
function refreshAddWho() {
  const taken = new Set([...S.sp.players, ...S.sp.added].map(p => p.user_id));
  $("#sp-add-who").replaceChildren(el("option", { value: "" }, "Elige a alguien del servidor…"),
    ...S.sp.members.filter(m => !taken.has(m.user_id)).map(m => el("option", { value: m.user_id }, m.name)));
  for (const s of document.querySelectorAll("#sp-extras .xto, #sp-bonus .bto")) {  // que también se puedan elegir ahí
    const v = s.value; s.replaceChildren(...whoOptions(s.classList.contains("xto")));
    s.value = [...s.options].some(o => o.value === v) ? v : s.options[0].value;
  }
}
$("#sp-add").addEventListener("click", () => {
  const m = S.sp.members.find(x => x.user_id === $("#sp-add-who").value);
  if (!m) return toast("Elige a quién añadir", true);
  S.sp.added.push(m);
  $("#sp-none")?.remove();
  const row = el("label", { class: "check added" },
    el("input", { type: "checkbox", checked: true, "data-uid": m.user_id, "data-added": "1" }), " ", el("strong", {}, m.name),
    el("span", { class: "muted small" }, " · añadido"),
    el("button", { type: "button", class: "xdel", title: "Quitar", onclick: (e) => {
      e.preventDefault(); row.remove(); S.sp.added = S.sp.added.filter(x => x.user_id !== m.user_id); refreshAddWho(); spRecalc(); } }, "✕"));
  $("#sp-players").append(row);
  refreshAddWho(); spRecalc();
});

function addSpExtra(x = { name: "", value: "0", qty: 1, to: "creator" }) {
  if ($("#sp-extras").children.length >= 10) return toast("Como mucho 10 costes adicionales", true);
  const to = el("select", { class: "xto", title: "Quién lo cobra" }, ...whoOptions(true));
  to.value = x.to;
  const row = el("div", { class: "extra-row fixed" },
    el("input", { class: "xname", placeholder: "Nombre: coste mapa…", maxlength: 40, value: x.name, title: "Nombre del coste" }),
    el("input", { class: "xval", placeholder: "0", autocomplete: "off", value: x.value, title: "Cantidad: 300k, 1.5m…",
                  onfocus: (e) => { if (e.target.value === "0") e.target.select(); } }),
    el("input", { class: "xqty", type: "number", min: 1, max: 1000, step: 1, value: x.qty || 1, title: "Cuántas veces (n)",
                  onfocus: (e) => e.target.select() }), to,
    el("button", { type: "button", class: "xdel", title: "Quitar", onclick: () => { row.remove(); spRecalc(); } }, "✕"));
  $("#sp-extras").append(row);
}
$("#sp-extra-add").addEventListener("click", () => { addSpExtra(); $("#sp-extras").lastElementChild.querySelector(".xname").focus(); });

function addSpBonus(x = null) {
  if ($("#sp-bonus").children.length >= 10) return toast("Como mucho 10", true);
  const row = el("div", { class: "extra-row bonus" },
    el("select", { class: "bto" }, ...whoOptions(false)),
    el("input", { class: "bpct", type: "number", min: 0, max: 200, step: "any", value: "0", title: "% extra sobre su parte",
                  onfocus: (e) => { if (e.target.value === "0") e.target.select(); } }),
    el("span", { class: "muted" }, "%"),
    el("button", { type: "button", class: "xdel", title: "Quitar", onclick: () => { row.remove(); spRecalc(); } }, "✕"));
  $("#sp-bonus").append(row);
  if (x) { const sel = row.querySelector(".bto"); if ([...sel.options].some(o => o.value === x.to)) sel.value = x.to; row.querySelector(".bpct").value = x.percent ?? "0"; }
}
$("#sp-bonus-add").addEventListener("click", () => { addSpBonus(); $("#sp-bonus").lastElementChild.querySelector(".bto").focus(); });

function spRequest() {
  return {
    bags: $("#sp-bags").value.trim(), items: $("#sp-items").value.trim(),
    discounts: [...document.querySelectorAll("#sp-disc input:checked")].map(i => i.dataset.name),
    exclude: [...document.querySelectorAll("#sp-players input:not(:checked):not([data-added])")].map(i => i.dataset.uid),
    add: [...document.querySelectorAll("#sp-players input[data-added]:checked")].map(i => i.dataset.uid),
    buyer: $("#sp-buyer").value,
    extras: [...document.querySelectorAll("#sp-extras .extra-row")]
      .map(r => ({ name: r.querySelector(".xname").value.trim(), value: r.querySelector(".xval").value.trim(),
                    qty: r.querySelector(".xqty").value.trim() || "1", to: r.querySelector(".xto").value })),
    bonus: [...document.querySelectorAll("#sp-bonus .extra-row")]
      .map(r => ({ to: r.querySelector(".bto").value, percent: r.querySelector(".bpct").value })),
  };
}
let spTimer, spSeq = 0;
function spRecalc() { clearTimeout(spTimer); spTimer = setTimeout(spPreview, 300); }
$("#sp-body").addEventListener("input", spRecalc);
$("#sp-body").addEventListener("change", spRecalc);
async function spPreview() {
  const req = spRequest(), seq = ++spSeq;
  const n = document.querySelectorAll("#sp-players input:checked").length;
  $("#sp-count").textContent = `(${n} de ${S.sp.players.length + S.sp.added.length})`;
  $("#sp-pay").disabled = true; showError("#sp-error");
  if (!req.bags && !req.items) return $("#sp-result").replaceChildren(el("p", { class: "muted" }, "Pon la plata de las bolsas y/o los items."));
  let r;
  try { r = await api("POST", `/api/split/event/${S.sp.id}/preview`, req); }
  catch (err) { if (seq === spSeq) { $("#sp-result").replaceChildren(); showError("#sp-error", err.message); } return; }
  if (seq !== spSeq) return;  // llegó tarde: ya hay otra petición más nueva
  $("#sp-result").replaceChildren(...breakdown(r, n));
  $("#sp-pay").disabled = false;
}
$("#sp-pay").addEventListener("click", async () => {
  const per = $("#sp-result .sl.big span:last-child")?.textContent || "";
  if (!confirm(`¿Pagar el reparto de «${S.sp.title}»? Cada jugador recibe ${per}. Se anunciará en ${S.sp.announce_in}.\n\nSe sumará a los saldos dentro de 3 h: hasta entonces puedes revisarlo, cancelarlo o abonarlo ya desde el registro.`)) return;
  $("#sp-pay").disabled = true;
  try {
    await api("POST", `/api/split/event/${S.sp.id}/pay`, spRequest());
    toast(`✅ Reparto anunciado en ${S.sp.announce_in}: se abona en 3 h`);
    $("#sp-body").hidden = true;
    $("#sp-closed").replaceChildren(el("p", {}, `✅ Reparto hecho: cada jugador recibirá ${per} en su saldo dentro de 3 h. Puedes revisarlo, cancelarlo o abonarlo ya en Splits → Registro de repartos.`));
    $("#sp-closed").hidden = false;
  } catch (err) { showError("#sp-error", err.message); $("#sp-pay").disabled = false; }
});

function drawHistory(list) {
  const when = (ts) => { const d = new Date(ts * 1000); return `${fmtDate(d)} ${fmtTime(d)}`; };
  $("#hist-list").replaceChildren(...list.map(h => {
    const undone = h.status === "undone", pending = h.status === "pending";
    const per = new Map();
    for (const p of h.payouts) { const c = per.get(p.user_id) || { name: p.name, total: 0, parts: [] }; c.total += p.amount; c.parts.push(p.concept === "Parte" ? "parte" : p.concept.toLowerCase()); per.set(p.user_id, c); }
    return el("details", { class: "hist" + (undone ? " undone" : "") },
      el("summary", {}, el("strong", {}, `#${h.id} · ${h.title}`), el("span", { class: "muted small" },
        ` · ${when(h.created_at)} · ${pending ? "a abonar" : "pagado"} ${money(h.paid)}`),
        undone ? el("span", { class: "badge" }, "↩️ Deshecho") : pending ? el("span", { class: "badge pending" }, `⏳ Se abona ${when(h.credit_at)}`) : null),
      el("div", { class: "small hist-detail" },
        el("p", { class: "muted" }, `Evento del ${when(h.start_ts)} · repartido por ${h.by} el ${when(h.created_at)}`,
          h.message_url ? [" · ", el("a", { href: h.message_url, target: "_blank", rel: "noopener" }, "ver el anuncio")] : null),
        h.detail ? breakdown(h.detail, h.players)
          : el("div", { class: "list" }, [...per.values()].sort((a, b) => b.total - a.total).map(p =>
              el("div", { class: "pay" }, el("span", {}, `${p.name} · ${p.parts.join(" + ")}`), el("span", {}, money(p.total))))),
        !undone && !pending && h.donors?.length ? el("div", { class: "donors" },
          el("h4", {}, "🎁 Donar al gremio"),
          el("p", { class: "muted" }, "Si alguien dona lo que cobró en este reparto, márcalo: pasa de su saldo al bote del gremio."),
          el("div", { class: "list" }, h.donors.map(p => el("div", { class: "pay" },
            el("span", {}, p.name, el("span", { class: "muted" }, ` · ${money(p.amount)}`)),
            p.donated ? el("span", {}, el("span", { class: "rg-status" }, `🎁 Donado ${money(p.donated)} `),
                el("button", { type: "button", class: "ghost", onclick: (e) => donateSplit(h, p, true, e.target) }, "Quitar"))
              : el("button", { type: "button", class: "ghost", onclick: (e) => donateSplit(h, p, false, e.target) }, "Donar"))))) : null,
        undone ? [el("p", { class: "muted" }, h.credited_at ? `Deshecho el ${when(h.undone_at)}: se restó a cada uno lo que cobró.`
            : `Cancelado el ${when(h.undone_at)}, antes de abonarse: no se tocó ningún saldo.`),
            S.splits?.events?.some(e => e.id === h.event_id && !e.split) || !S.splits?.events?.some(e => e.id === h.event_id)
              ? el("div", { class: "actions" }, el("button", { type: "button", class: "primary", onclick: () => openSplitEdit(h.event_id) }, "✏️ Modificar y volver a repartir")) : null]
          : pending ? [el("p", { class: "muted" }, `⏳ Todavía no está en los saldos: se abona solo el ${when(h.credit_at)}. Revísalo; si algo está mal, cancélalo (no se toca ningún saldo) y vuelve a repartir.`),
              el("div", { class: "actions" },
                el("button", { type: "button", class: "danger", onclick: (e) => undoSplit(h, e.target) }, "✖️ Cancelar reparto"),
                el("button", { type: "button", class: "primary", onclick: (e) => creditSplit(h, e.target) }, "✅ Abonar ya"))]
          : el("div", { class: "actions" }, el("button", { type: "button", class: "danger", onclick: (e) => undoSplit(h, e.target) }, "↩️ Deshacer reparto"))));
  }));
  if (!list.length) $("#hist-list").append(el("p", { class: "muted" }, "Todavía no se ha hecho ningún reparto."));
}

function openSplitEdit(eventId) { location.hash = `split-${eventId}`; openSplitPage(eventId); window.scrollTo({ top: 0 }); }

async function creditSplit(h, btn) {
  if (!confirm(`¿Abonar ya el reparto #${h.id} de «${h.title}»?\n\nSe suma ahora a los saldos (${money(h.paid)} en total) sin esperar las 3 h.`)) return;
  btn.disabled = true;
  try { await api("POST", `/api/split/${h.id}/credit`, {}); toast("✅ Reparto abonado"); loadSplits(); }
  catch (err) { toast(err.message, true); btn.disabled = false; }
}

async function skipEvent(ev, skip, btn) {
  if (skip && !confirm(`¿Marcar «${ev.title}» como que no se hizo?\n\nDesaparece de pendientes y de /split, y no cuenta como asistencia. Se puede recuperar.`)) return;
  btn.disabled = true;
  try { await api("POST", `/api/split/event/${ev.id}/skip`, { skip }); toast(skip ? "🗑️ Quitado de pendientes" : "↩️ Evento recuperado"); loadSplits(); }
  catch (err) { toast(err.message, true); btn.disabled = false; }
}

async function retimeEvent(ev, btn) {
  const d = new Date(Math.max(ev.start_ts * 1000, Date.now() + 30 * 60000));
  const p = (n) => String(n).padStart(2, "0");
  const txt = prompt(`Nueva hora para «${ev.title}» (DD/MM/AAAA HH:MM, hora de España):`,
    `${p(d.getDate())}/${p(d.getMonth() + 1)}/${d.getFullYear()} ${p(d.getHours())}:${p(d.getMinutes())}`);
  if (!txt) return;
  const m = txt.trim().match(/^(\d{1,2})\/(\d{1,2})\/(\d{4})\s+(\d{1,2})[:.](\d{2})$/);
  if (!m) return toast("Formato: DD/MM/AAAA HH:MM", true);
  const ts = Math.floor(new Date(+m[3], +m[2] - 1, +m[1], +m[4], +m[5]).getTime() / 1000);
  btn.disabled = true;
  try {
    await api("PUT", `/api/events/${ev.id}`, { start_ts: ts });
    toast(ts * 1000 > Date.now() ? "🕒 Hora cambiada: vuelve a estar abierto" : "🕒 Hora cambiada"); loadSplits();
  } catch (err) { toast(err.message, true); btn.disabled = false; }
}

async function restoreEvent(ev, done, btn) {
  if (!confirm(done ? `¿«${ev.title}» sí se hizo? Vuelve a pendientes con sus ${ev.players} apuntados para poder repartir.`
    : `¿Reactivar «${ev.title}»? Vuelve a salir abierto en #content (sin volver a avisar a todos).`)) return;
  btn.disabled = true;
  try { await api("POST", `/api/split/event/${ev.id}/restore`, { done }); toast(done ? "✅ Recuperado: ya sale en pendientes" : "↩️ Reactivado"); loadSplits(); }
  catch (err) { toast(err.message, true); btn.disabled = false; }
}

async function noSplitEvent(ev, on, btn) {
  btn.disabled = true;
  try { await api("POST", `/api/split/event/${ev.id}/nosplit`, { on }); toast(on ? "🚫 Marcado sin split" : "↩️ Vuelve a pendientes"); loadSplits(); }
  catch (err) { toast(err.message, true); btn.disabled = false; }
}

async function donateSplit(h, p, undo, btn) {
  if (!confirm(undo ? `¿Quitar la donación de ${p.name}? Se le devuelven ${money(p.donated)} del bote.`
    : `¿${p.name} dona al gremio los ${money(p.amount)} que cobró en «${h.title}»? Se quitan de su saldo y van al bote.`)) return;
  btn.disabled = true;
  try {
    await api("POST", `/api/split/${h.id}/donate`, { user_id: p.user_id, undo });
    toast(undo ? "Donación quitada" : `🎁 ${p.name} dona ${money(p.amount)} al gremio`);
    const open = h.id; await loadSplits();
    for (const d of document.querySelectorAll("#hist-list details")) if (d.querySelector("summary strong")?.textContent.startsWith(`#${open} `)) d.open = true;
  } catch (err) { toast(err.message, true); btn.disabled = false; }
}

async function undoSplit(h, btn) {
  const pending = h.status === "pending";
  if (!confirm(pending ? `¿Cancelar el reparto #${h.id} de «${h.title}»?\n\nTodavía no se ha abonado: no se toca ningún saldo. Se avisará en su hilo y el evento se podrá volver a repartir.`
    : `¿Deshacer el reparto #${h.id} de «${h.title}»?\n\nSe restará a cada persona lo que cobró (${money(h.paid)} en total) y se avisará en su hilo. El evento se podrá volver a repartir.`)) return;
  btn.disabled = true;
  try { await api("POST", `/api/split/${h.id}/undo`, {}); toast(pending ? "✖️ Reparto cancelado: ya puedes modificarlo" : "↩️ Reparto deshecho: ya puedes modificarlo"); openSplitEdit(h.event_id); }
  catch (err) { toast(err.message, true); btn.disabled = false; }
}

// ---------------------------------------------------------------- kills (lo que guarda el kill feed)

// ---------------------------------------------------------------- reequips (solo el dueño)
const dt = (ts) => new Date(ts * 1000).toLocaleString("es-ES", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });

async function loadRegear() {
  let d;
  try { d = await api("GET", "/api/regear"); } catch (e) { return toast(e.message, true); }
  $("#rg-bank").textContent = money(d.bank);
  $("#rg-help").textContent = `Muertes del kill feed de gente apuntada a una actividad (desde 10 min antes de empezar hasta ${d.window_hours} h después), de los últimos 30 días. También salen, marcadas «⚔️ misma pelea», las de gente del gremio vinculada que no se apuntó pero murió en la misma pelea que alguien apuntado. Abre una para ver el equipo que perdió valorado con precios del mercado. Al pagar se resta del bote del gremio y se suma al saldo de la persona. Pagado en total: ${money(d.paid_total)}.`;
  $("#rg-pending").replaceChildren(...d.pending.map(rgPendingRow));
  if (!d.pending.length) $("#rg-pending").append(el("p", { class: "muted" }, "No hay muertes pendientes."));
  $("#rg-history").replaceChildren(...d.history.map(rgHistRow));
  if (!d.history.length) $("#rg-history").append(el("p", { class: "muted" }, "Todavía no hay reequips."));
}

function rgHead(r) {
  return el("div", { class: "rg-head" },
    el("div", {},
      el("b", {}, r.user), r.victim.toLowerCase() !== r.user.toLowerCase() ? el("span", { class: "muted" }, ` (${r.victim})`) : "",
      el("span", { class: "muted" }, ` · ${r.role}${r.build ? " · " + r.build : ""}`),
      r.same_battle ? el("span", { class: "badge pending", title: "No estaba apuntado, pero murió en la misma pelea que alguien apuntado" }, "⚔️ misma pelea") : ""),
    el("div", { class: "muted small" },
      `${r.event} · murió ${dt(r.ts)} · ${r.ip} IP · lo mató ${r.killer}${r.killer_guild ? " [" + r.killer_guild + "]" : ""} · `,
      el("a", { href: r.killboard, target: "_blank", rel: "noopener" }, "killboard")));
}

function rgPendingRow(r) {
  const body = el("div", { class: "rg-body", hidden: true });
  const open = el("button", { type: "button", class: "ghost", onclick: async () => {
    if (!body.hidden) { body.hidden = true; open.textContent = "Valorar"; return; }
    open.disabled = true; open.textContent = "Calculando…";
    try { drawValuation(body, r, (await api("GET", `/api/regear/${r.kill_id}`)).items); body.hidden = false; open.textContent = "Cerrar"; }
    catch (e) { toast(e.message, true); open.textContent = "Valorar"; }
    open.disabled = false;
  } }, "Valorar");
  const reject = el("button", { type: "button", class: "ghost", onclick: async () => {
    if (!confirm(`¿Descartar el reequip de ${r.user}? (se puede deshacer en el historial)`)) return;
    try { await api("POST", `/api/regear/${r.kill_id}/reject`); toast("Descartado"); loadRegear(); } catch (e) { toast(e.message, true); }
  } }, "Descartar");
  return el("div", { class: "rg-row" }, el("div", { class: "rg-top" }, rgHead(r), el("div", { class: "b-btns" }, open, reject)), body);
}

function drawValuation(box, r, items) {
  const total = el("input", { type: "text", inputmode: "numeric", class: "rg-total" });
  const recalc = () => { total.value = money(items.filter(x => x.on).reduce((a, x) => a + x.price, 0)); };
  const rows = items.map(x => {
    const cb = el("input", { type: "checkbox", checked: x.on, onchange: () => { x.on = cb.checked; recalc(); } });
    return el("label", { class: "rg-item" + (x.price ? "" : " noprice") }, cb,
      el("img", { src: `https://render.albiononline.com/v1/item/${encodeURIComponent(x.item)}.png?size=64`, alt: "", loading: "lazy" }),
      el("span", { class: "rg-name" }, el("b", {}, `${x.label}: `), `${x.name} ${x.tier}`, x.count > 1 ? ` ×${x.count}` : "",
        el("span", { class: "muted small" }, ` · ${x.quality}`)),
      el("span", { class: "rg-price" }, x.price ? money(x.price) : "sin precio",
        x.city ? el("span", { class: "muted small" }, ` ${x.city}`) : ""));
  });
  recalc();
  const pay = el("button", { type: "button", onclick: async () => {
    const amount = parseInt(total.value.replace(/\D/g, ""), 10) || 0;
    if (amount <= 0) return toast("Pon una cantidad", true);
    if (!confirm(`¿Pagar ${money(amount)} de reequip a ${r.user}? Se resta del bote del gremio.`)) return;
    pay.disabled = true;
    try {
      const res = await api("POST", `/api/regear/${r.kill_id}/pay`, { amount, items: items.filter(x => x.on).map(x => x.item) });
      toast(res.dm ? `Reequip de ${money(amount)} pagado a ${r.user} · avisado por MD`
        : `Reequip de ${money(amount)} pagado a ${r.user}, pero no le llegó el MD (los tiene cerrados)`, !res.dm); loadRegear();
    } catch (e) { toast(e.message, true); pay.disabled = false; }
  } }, "Pagar reequip");
  box.replaceChildren(
    el("p", { class: "muted small" }, "Precio de venta más barato en las ciudades (últimos 7 días, sin Mercado negro). Marca lo que quieres reponer; puedes cambiar el total a mano."),
    el("div", { class: "rg-items" }, rows),
    el("div", { class: "rg-pay" }, el("span", {}, "Total"), total, pay));
}

function rgHistRow(r) {
  const paid = r.status === "paid";
  const undo = el("button", { type: "button", class: "ghost", onclick: async () => {
    if (!confirm(paid ? `¿Deshacer? Se le quitan ${money(r.amount)} a ${r.user} y vuelven al bote.` : "¿Volver a ponerlo en pendientes?")) return;
    try { await api("POST", `/api/regear/${r.kill_id}/undo`); toast("Deshecho"); loadRegear(); } catch (e) { toast(e.message, true); }
  } }, "Deshacer");
  return el("div", { class: "rg-row" + (paid ? "" : " rg-rejected") }, el("div", { class: "rg-top" }, rgHead(r),
    el("div", { class: "b-btns" }, el("span", { class: "rg-status" }, paid ? `✅ ${money(r.amount)}` : "Descartado"),
      el("span", { class: "muted small" }, dt(r.at)), undo)));
}

const kfmt = (n) => n >= 1e6 ? (n / 1e6).toLocaleString("es-ES", { maximumFractionDigits: 1 }) + "M"
  : n >= 1e4 ? Math.round(n / 1e3).toLocaleString("es-ES") + "k" : n.toLocaleString("es-ES");
let kDays = "7";
try { kDays = localStorage.getItem("kdays") || "7"; } catch { /* nada */ }
for (const b of document.querySelectorAll("#k-period button")) b.addEventListener("click", () => {
  kDays = b.dataset.days; try { localStorage.setItem("kdays", kDays); } catch { /* nada */ }
  loadKills();
});

function kTip(evt, lines) {
  const t = $("#ktip") || document.body.appendChild(el("div", { id: "ktip", class: "ktip" }));
  t.replaceChildren(...lines.map((l, i) => el("div", { class: i ? "" : "tt" }, l)));
  t.hidden = false;
  const r = evt.currentTarget.getBoundingClientRect();
  t.style.left = Math.min(window.innerWidth - t.offsetWidth - 8, Math.max(8, r.left + r.width / 2 - t.offsetWidth / 2)) + "px";
  t.style.top = Math.max(8, r.top - t.offsetHeight - 6) + "px";
}
const kTipHide = () => { if ($("#ktip")) $("#ktip").hidden = true; };

// barras agrupadas kills/muertes; una columna = zona de hover entera
function kBars(box, data, label, short) {
  const max = Math.max(1, ...data.map(d => Math.max(d.kills, d.deaths)));
  const every = Math.ceil(data.length / 16);
  box.replaceChildren(...data.map((d, i) => el("div", {
    class: "col", tabindex: "0", "aria-label": `${label(d, i)}: ${d.kills} kills, ${d.deaths} muertes`,
    onmouseenter: (e) => kTip(e, [label(d, i), `Kills: ${d.kills}`, `Muertes: ${d.deaths}`]), onmouseleave: kTipHide,
    onfocus: (e) => kTip(e, [label(d, i), `Kills: ${d.kills}`, `Muertes: ${d.deaths}`]), onblur: kTipHide },
    el("div", { class: "pair" },
      el("i", { class: "b kill", style: `height:${d.kills / max * 100}%` }),
      el("i", { class: "b death", style: `height:${d.deaths / max * 100}%` })),
    el("span", { class: "x" }, i % every ? "" : short(d, i)))));
}

function kList(box, rows, empty = "Nada todavía.") {
  box.replaceChildren(...(rows.length ? rows : [el("p", { class: "muted small" }, empty)]));
}
const kRow = (left, right) => el("div", { class: "pay" }, el("span", {}, left), el("strong", {}, right));

function kFight(f, ours) {
  const when = new Date(f.ts * 1000);
  return el("a", { class: "fight", href: f.url, target: "_blank", rel: "noopener" },
    f.icon ? el("img", { src: f.icon, alt: "", loading: "lazy" }) : null,
    el("span", {}, el("strong", {}, ours ? `${f.killer} → ${f.victim}` : `${f.victim} ← ${f.killer}`),
      el("span", { class: "muted small" }, ` · ${(ours ? f.victim_guild : f.killer_guild) || "sin gremio"} · ${when.toLocaleDateString("es-ES", { day: "numeric", month: "short" })}`)),
    el("strong", {}, kfmt(f.fame)));
}

// ---------------------------------------------------------------- tablón (todo el mundo)
let bdDays = "30";
for (const b of document.querySelectorAll("#bd-period button")) b.addEventListener("click", () => { bdDays = b.dataset.days; loadBoard(); });

async function loadBoard() {
  for (const b of document.querySelectorAll("#bd-period button")) b.classList.toggle("active", b.dataset.days === bdDays);
  let d;
  try { d = await api("GET", `/api/board?days=${bdDays}`); } catch (err) { return toast(err.message, true); }
  const tile = (label, value, sub) => el("div", { class: "tile" }, el("div", { class: "tl" }, label),
    el("div", { class: "tv" }, value), sub ? el("div", { class: "muted small" }, sub) : null);
  $("#bd-tiles").replaceChildren(
    tile("Dinero conseguido", kfmt(d.gross), `${d.splits} repartos · bolsas + items`),
    tile("Repartido a miembros", kfmt(d.paid), d.splits ? `${kfmt(Math.round(d.paid / d.splits))} por reparto` : null),
    tile("Bote del gremio", kfmt(d.bank), `ahora mismo · +${kfmt(d.to_bank)} de descuentos en el periodo`),
    tile("Actividades", d.activities, `${d.attendance} asistencias`),
    tile("Reequips", kfmt(d.regears.amount), `${d.regears.count} ${d.regears.count === 1 ? "pagado" : "pagados"}`));

  const months = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"];
  const lab = (x) => { const [y, m, dd] = x.key.split("-"); return dd ? `${+dd} ${months[m - 1]}` : `${months[m - 1]} ${y}`; };
  $("#bd-series-title").textContent = d.by_month ? "Dinero conseguido por mes" : "Dinero conseguido por día";
  const max = Math.max(1, ...d.series.map(x => x.value));
  const every = Math.ceil(d.series.length / 16);
  $("#bd-series").replaceChildren(...(d.series.length ? d.series.map((x, i) => el("div", {
    class: "col", tabindex: "0", "aria-label": `${lab(x)}: ${money(x.value)}`,
    onmouseenter: (e) => kTip(e, [lab(x), money(x.value)]), onmouseleave: kTipHide,
    onfocus: (e) => kTip(e, [lab(x), money(x.value)]), onblur: kTipHide },
    el("div", { class: "pair" }, el("i", { class: "b money", style: `height:${x.value / max * 100}%` })),
    el("span", { class: "x" }, i % every ? "" : (x.key.split("-")[2] ? +x.key.split("-")[2] : months[x.key.split("-")[1] - 1]))))
    : [el("p", { class: "muted small" }, "Todavía no hay repartos.")]));

  const head = el("tr", {}, ...["#", "Jugador", "Actividades", "Cobrado"].map((h, i) => el("th", { class: i > 1 ? "num" : "" }, h)));
  $("#bd-players").replaceChildren(el("thead", {}, head), el("tbody", {}, ...d.players.map((p, i) => el("tr", {},
    el("td", { class: "muted" }, i + 1), el("td", {}, p.name), el("td", { class: "num" }, p.activities),
    el("td", { class: "num" }, kfmt(p.earned))))));
  if (!d.players.length) $("#bd-players").replaceChildren(el("tr", {}, el("td", { class: "muted" }, "Nadie ha ido a actividades en este periodo.")));

  kList($("#bd-recent"), d.recent.map(r => el("div", { class: "pay" },
    el("span", {}, el("strong", {}, r.title), el("span", { class: "muted small" }, ` · ${new Date(r.start_ts * 1000).toLocaleDateString("es-ES", { day: "numeric", month: "short" })} · ${r.players} jugadores`)),
    el("span", { class: "small" }, el("strong", {}, kfmt(r.gross)), r.players ? ` · ${kfmt(Math.round(r.net / r.players))} c/u` : ""))),
    "Sin repartos en este periodo.");
  kList($("#bd-contents"), d.contents.map(c => kRow(`${c.emoji ? c.emoji + " " : ""}${c.name}`, `${c.count} · ${c.people} asist.`)),
    "Sin actividades en este periodo.");
  kList($("#bd-donors"), d.donations.map(x => kRow(x.name, `${kfmt(x.amount)}${x.count > 1 ? ` (${x.count})` : ""}`)),
    "Nadie ha donado todavía. Se dona desde el botón 🎁 del anuncio de cada reparto.");
}

async function loadKills() {
  for (const b of document.querySelectorAll("#k-period button")) b.classList.toggle("active", b.dataset.days === kDays);
  let d;
  try { d = await api("GET", `/api/kills?days=${kDays}`); } catch (err) { return toast(err.message, true); }
  const t = d.totals;
  const tile = (label, value, sub) => el("div", { class: "tile" }, el("div", { class: "tl" }, label),
    el("div", { class: "tv" }, value), sub ? el("div", { class: "muted small" }, sub) : null);
  $("#k-tiles").replaceChildren(
    tile("Kills", t.kills, t.kills ? `${t.solo} sin ayuda del gremio` : null),
    tile("Muertes", t.deaths),
    tile("K/D", t.kd ?? (t.kills ? "∞" : "—")),
    tile("Fama ganada", kfmt(t.fame_won), t.ip_kill ? `IP medio al matar: ${t.ip_kill}` : null),
    tile("Fama perdida", kfmt(t.fame_lost), t.ip_death ? `IP medio al morir: ${t.ip_death}` : null));
  $("#k-sub").textContent = `${fmtDate(new Date(d.since * 1000))} – ${fmtDate(new Date(d.until * 1000))} · datos del bot de kills`;

  const months = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"];
  const dayLabel = (s) => { const [y, m, dd] = s.key.split("-"); return dd ? `${+dd} ${months[m - 1]}` : `${months[m - 1]} ${y}`; };
  $("#k-series-title").textContent = d.by_month ? "Por mes" : "Por día";
  kBars($("#k-series"), d.series, dayLabel, (s) => s.key.split("-")[2] ? +s.key.split("-")[2] : months[s.key.split("-")[1] - 1]);
  kBars($("#k-hours"), d.hours, (_, h) => `${h}:00 – ${h}:59`, (_, h) => h);

  const head = el("tr", {}, ...["Jugador", "Kills", "Muertes", "Asist.", "K/D", "Fama +", "Fama −"].map((h, i) => el("th", { class: i ? "num" : "" }, h)));
  $("#k-players").replaceChildren(el("thead", {}, head), el("tbody", {}, ...d.players.map(p => el("tr", {},
    el("td", {}, p.name), el("td", { class: "num" }, p.kills), el("td", { class: "num" }, p.deaths), el("td", { class: "num" }, p.assists),
    el("td", { class: "num" }, p.deaths ? (p.kills / p.deaths).toFixed(2) : p.kills ? "∞" : "—"),
    el("td", { class: "num" }, kfmt(p.fame_won)), el("td", { class: "num" }, kfmt(p.fame_lost))))));
  if (!d.players.length) $("#k-players").replaceChildren(el("tr", {}, el("td", { class: "muted" }, "Sin kills ni muertes en este periodo.")));

  kList($("#k-weapons"), d.weapons.map(w => el("div", { class: "pay weapon" },
    el("span", {}, el("img", { src: w.icon, alt: "", loading: "lazy" }), w.name),
    el("span", { class: "small" }, el("strong", {}, w.kills), " kills · ", el("strong", {}, w.deaths), " muertes"))));
  kList($("#k-gk"), d.guilds_killed.map(g => kRow(g.name, g.count)));
  kList($("#k-gd"), d.guilds_killers.map(g => kRow(g.name, g.count)));
  kList($("#k-killers"), d.killers.map(g => kRow(g.name, g.count)));
  kList($("#k-topk"), d.top_kills.map(f => kFight(f, true)));
  kList($("#k-topd"), d.top_deaths.map(f => kFight(f, false)));
  const att = d.attackers.map(([n, c]) => `${c} con ${n === 5 ? "5 o más" : n}`).join(" · ");
  $("#k-note").textContent = (att ? `Kills según cuántos atacaron: ${att}. ` : "")
    + (d.first_kill ? `Las kills se registran desde el ${fmtDate(new Date(d.first_kill * 1000))}; antes de esa fecha solo hay muertes (las 10 últimas de cada miembro), así que «Todo» no sirve para comparar. ` : "")
    + "Solo cuentan los miembros que están ahora en el gremio.";
}

// ---------------------------------------------------------------- movimientos de dinero (todos)

const MV = { offset: 0, kind: "", q: "" };
const MV_DETAIL = { claim: "Saldo pagado y puesto a 0", add: "Añadido a mano", remove: "Quitado a mano" };

function mvWho(p) {
  if (!p) return el("span", { class: "muted" }, "—");
  const pic = p.bank ? el("span", { class: "mv-av mv-bank" }, "🏦")
    : p.avatar ? el("img", { class: "mv-av", src: p.avatar, alt: "", loading: "lazy" })
    : el("span", { class: "mv-av" }, (p.name || "?").slice(0, 1).toUpperCase());
  return el("span", { class: "mv-who" + (p.gone ? " muted" : ""), title: p.id ? `ID ${p.id}` : "" }, pic, el("span", {}, p.name));
}

function mvRow(r) {
  const d = new Date(r.at * 1000);
  return el("tr", {},
    el("td", { class: "mv-date" }, d.toLocaleDateString("es-ES"), el("br"), fmtTime(d)),
    el("td", {}, el("div", {}, r.label), el("div", { class: "muted small" }, r.detail || MV_DETAIL[r.kind] || "")),
    el("td", {}, mvWho(r.user)),
    el("td", { class: "num" }, el("div", { class: r.delta >= 0 ? "mv-pos" : "mv-neg" }, (r.delta >= 0 ? "+" : "−") + money(Math.abs(r.delta))),
      el("div", { class: "muted small", title: "Saldo después del movimiento" }, `saldo ${money(r.balance)}`)),
    el("td", {}, mvWho(r.by)));
}

async function loadMoney(more = false) {
  if (!more) MV.offset = 0;
  const qs = new URLSearchParams({ kind: MV.kind, q: MV.q, offset: MV.offset, limit: 50 });
  let d;
  try { d = await api("GET", `/api/money?${qs}`); } catch (e) { return toast(e.message, true); }
  const sel = $("#mv-kind");
  if (sel.options.length === 1) for (const k of d.kinds) sel.append(el("option", { value: k.id }, k.label));
  const rows = d.rows.map(mvRow);
  if (more) $("#mv-rows").append(...rows); else $("#mv-rows").replaceChildren(...rows);
  if (!d.total) $("#mv-rows").replaceChildren(el("tr", {}, el("td", { colspan: 5, class: "muted" }, "No hay movimientos con ese filtro.")));
  MV.offset += d.rows.length;
  $("#mv-count").textContent = d.total ? `${MV.offset} de ${d.total} movimientos` : "";
  $("#mv-more").hidden = MV.offset >= d.total;
}
$("#mv-filter").addEventListener("submit", (e) => { e.preventDefault(); MV.kind = $("#mv-kind").value; MV.q = $("#mv-q").value.trim(); loadMoney(); });
$("#mv-kind").addEventListener("change", () => { MV.kind = $("#mv-kind").value; loadMoney(); });
$("#mv-more").addEventListener("click", () => loadMoney(true));

// ---------------------------------------------------------------- arranque

(async function init() {
  try { S.me = await api("GET", "/api/me"); } catch { return showLogin(); }
  $("#guild-name").textContent = `${S.me.guild} · Splits`;
  if (S.me.guild_icon) { $("#guild-icon").src = S.me.guild_icon; $("#guild-icon").hidden = false; }
  $("#avatar").src = S.me.avatar; $("#username").textContent = S.me.name;
  $("#user").hidden = false; $("#tabs").hidden = false;
  // desde v1.8.1 la web es solo del dueño y solo tiene Splits
  $("#tz-note").textContent = `Hora de tu dispositivo (${Intl.DateTimeFormat().resolvedOptions().timeZone}). En Discord cada uno la ve en su hora.`;
  await Promise.all([loadTemplates(), loadContents()]);
  const m = /^#split-(\d+)$/.exec(location.hash);
  if (m) return openSplitPage(+m[1]);
  setTab("splits");
})();
