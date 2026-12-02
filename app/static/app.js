// ---------------------------------------------------------------- utilitaires
const $ = (s, el = document) => el.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const fmtDate = (iso) => iso ? new Date(iso).toLocaleString("fr-FR", { dateStyle: "medium", timeStyle: "short" }) : "";
const PRIO = { 1: "Haute", 2: "Normale", 3: "Basse" };
const REC = { none: "", daily: "↻ quotidien", weekly: "↻ hebdo", monthly: "↻ mensuel" };

async function api(path, { method = "GET", body, form } = {}) {
  const opts = { method, headers: {} };
  if (form) opts.body = form;
  else if (body !== undefined) { opts.body = JSON.stringify(body); opts.headers["Content-Type"] = "application/json"; }
  const res = await fetch(`/api${path}`, opts);
  if (!res.ok) {
    let msg = res.statusText;
    try { const j = await res.json(); msg = typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail); } catch {}
    throw new Error(msg);
  }
  if (res.status === 204) return null;
  return (res.headers.get("content-type") || "").includes("json") ? res.json() : res.blob();
}

function toast(text, kind = "") {
  const el = document.createElement("div");
  el.className = `toast ${kind}`; el.textContent = text;
  $("#toasts").append(el);
  setTimeout(() => el.remove(), kind === "reminder" ? 15000 : 5000);
}

async function busy(btn, fn) {
  const label = btn.textContent; btn.disabled = true; btn.textContent = "…";
  try { return await fn(); } catch (e) { toast(e.message, "error"); } finally { btn.disabled = false; btn.textContent = label; }
}

// ---------------------------------------------------------------- voix
let currentAudio = null;
async function speak(text) {
  if (currentAudio) { currentAudio.pause(); currentAudio = null; }
  speechSynthesis.cancel();
  if ($("#voice-engine").value === "groq") {
    try {
      const blob = await api("/voice/tts", { method: "POST", body: { text } });
      currentAudio = new Audio(URL.createObjectURL(blob)); await currentAudio.play(); return;
    } catch (e) { toast(`TTS Groq : ${e.message} — voix du navigateur utilisée`, "error"); }
  }
  const u = new SpeechSynthesisUtterance(text); u.lang = "fr-FR"; speechSynthesis.speak(u);
}

let recorder = null;
async function toggleRecording(btn, onText) {
  if (recorder) { recorder.stop(); return; }
  let stream;
  try { stream = await navigator.mediaDevices.getUserMedia({ audio: true }); }
  catch { toast("Micro non autorisé", "error"); return; }
  const chunks = [];
  recorder = new MediaRecorder(stream);
  recorder.ondataavailable = (e) => chunks.push(e.data);
  recorder.onstop = async () => {
    stream.getTracks().forEach((t) => t.stop()); recorder = null; btn.classList.remove("rec");
    const form = new FormData();
    form.append("file", new Blob(chunks, { type: "audio/webm" }), "dictee.webm");
    form.append("language", "fr");
    try { onText((await api("/voice/transcribe", { method: "POST", form })).text); } catch (e) { toast(e.message, "error"); }
  };
  recorder.start(); btn.classList.add("rec");
}

// ---------------------------------------------------------------- onglets
document.querySelectorAll(".tab").forEach((b) => b.addEventListener("click", () => {
  document.querySelectorAll(".tab, .panel").forEach((el) => el.classList.remove("active"));
  b.classList.add("active"); $(`#tab-${b.dataset.tab}`).classList.add("active");
  ({ reminders: loadReminders, emails: loadEmails, organize: loadTasks })[b.dataset.tab]?.();
}));
$("#voice-engine").value = localStorage.getItem("voice") || "browser";
$("#voice-engine").onchange = (e) => localStorage.setItem("voice", e.target.value);

// ---------------------------------------------------------------- assistant
const history = [];
function addMsg(role, content) {
  const el = document.createElement("div");
  el.className = `msg ${role}`; el.textContent = content;
  if (role === "assistant") {
    const b = document.createElement("button"); b.className = "speak"; b.textContent = "🔊"; b.title = "Écouter";
    b.onclick = () => speak(content); el.append(b);
  }
  $("#chat-log").append(el); $("#chat-log").scrollTop = 1e9;
}

function renderDraft(d) {
  const card = document.createElement("div");
  card.className = "card draft";
  card.innerHTML = `<strong>Brouillon d'email</strong>
    <input class="d-to" value="${esc(d.to)}"><input class="d-subject" value="${esc(d.subject)}">
    <textarea class="d-body" rows="8">${esc(d.body)}</textarea>
    <div class="row"><button class="primary d-send">Envoyer</button><button class="d-discard">Ignorer</button></div>`;
  $(".d-discard", card).onclick = () => card.remove();
  $(".d-send", card).onclick = (e) => busy(e.target, async () => {
    await api("/emails/send", { method: "POST", body: { to: $(".d-to", card).value, subject: $(".d-subject", card).value, body: $(".d-body", card).value } });
    toast("Email envoyé ✅", "ok"); card.remove();
  });
  return card;
}

async function sendChat(text) {
  if (!text.trim()) return;
  addMsg("user", text); history.push({ role: "user", content: text });
  $("#chat-input").value = "";
  const btn = $("#chat-form button.primary");
  await busy(btn, async () => {
    const r = await api("/assistant/chat", { method: "POST", body: { messages: history } });
    history.push({ role: "assistant", content: r.reply }); addMsg("assistant", r.reply);
    r.drafts.forEach((d) => $("#drafts").append(renderDraft(d)));
  });
}
$("#chat-form").onsubmit = (e) => { e.preventDefault(); sendChat($("#chat-input").value); };
$("#mic").onclick = (e) => toggleRecording(e.currentTarget, sendChat);

// ---------------------------------------------------------------- rappels
async function loadReminders() {
  const items = await api("/reminders");
  const order = { fired: 0, pending: 1, done: 2, cancelled: 3 };
  items.sort((a, b) => order[a.status] - order[b.status] || a.due_at.localeCompare(b.due_at));
  $("#reminder-list").innerHTML = items.filter((r) => r.status !== "cancelled").map((r) => `
    <li class="${r.status === "done" ? "done" : ""}">
      <div class="grow"><div class="title">${r.status === "fired" ? "🔔 " : ""}${esc(r.title)}</div>
      <div class="sub">${fmtDate(r.due_at)} ${REC[r.recurrence] || ""}</div></div>
      ${r.status !== "done" ? `<button class="sm" data-done="${r.id}">✓</button>` : ""}
      <button class="sm" data-del="${r.id}">✕</button>
    </li>`).join("") || `<li class="muted">Aucun rappel</li>`;
}
$("#reminder-list").onclick = async (e) => {
  const { done, del } = e.target.dataset;
  if (done) await api(`/reminders/${done}`, { method: "PATCH", body: { status: "done" } });
  if (del) await api(`/reminders/${del}`, { method: "DELETE" });
  if (done || del) loadReminders();
};
$("#reminder-nl").onsubmit = (e) => { e.preventDefault(); busy($("button", e.target), async () => {
  const r = await api("/reminders/parse", { method: "POST", body: { text: $("#reminder-text").value } });
  toast(`Rappel créé : ${r.title} — ${fmtDate(r.due_at)}`, "ok"); $("#reminder-text").value = ""; loadReminders();
}); };
$("#reminder-form").onsubmit = (e) => { e.preventDefault(); busy($("button", e.target), async () => {
  const f = new FormData(e.target);
  await api("/reminders", { method: "POST", body: Object.fromEntries(f) });
  e.target.reset(); loadReminders();
}); };

// Notifications : le serveur déclenche, l'UI affiche + lit à voix haute.
async function pollNotifications() {
  try {
    for (const r of await api("/reminders/notifications")) {
      toast(`⏰ ${r.title}`, "reminder");
      if (Notification.permission === "granted") new Notification("Rappel", { body: r.title });
      speak(`Rappel : ${r.title}`);
      await api(`/reminders/${r.id}/ack`, { method: "POST" });
    }
  } catch {}
}
if ("Notification" in window && Notification.permission === "default") Notification.requestPermission();
setInterval(pollNotifications, 15000); pollNotifications();

// ---------------------------------------------------------------- résumé
function showSummary(text, transcript) {
  const out = $("#summary-out"); out.classList.remove("hidden");
  out.innerHTML = `${transcript ? `<details><summary>Transcription</summary>${esc(transcript)}</details>` : ""}${esc(text)}
    <div class="row"><button class="sm" id="speak-summary">🔊 Écouter</button><button class="sm" id="copy-summary">📋 Copier</button></div>`;
  $("#speak-summary").onclick = () => speak(text);
  $("#copy-summary").onclick = () => navigator.clipboard.writeText(text).then(() => toast("Copié", "ok"));
}
$("#summary-btn").onclick = (e) => busy(e.target, async () => {
  const r = await api("/summarize", { method: "POST", body: { text: $("#summary-input").value, style: $("#summary-style").value } });
  showSummary(r.summary);
});
$("#summary-audio").onchange = async (e) => {
  const file = e.target.files[0]; if (!file) return;
  const form = new FormData(); form.append("file", file); form.append("style", $("#summary-style").value);
  toast("Transcription en cours…");
  try { const r = await api("/summarize/audio", { method: "POST", form }); showSummary(r.summary, r.transcript); }
  catch (err) { toast(err.message, "error"); }
  e.target.value = "";
};

// ---------------------------------------------------------------- emails
async function loadEmails() {
  const cat = $("#email-filter").value;
  const [items, status] = await Promise.all([api(`/emails${cat ? `?category=${encodeURIComponent(cat)}` : ""}`), api("/emails/status")]);
  $("#email-status").textContent = status.imap ? "" : "IMAP non configuré (voir .env)";
  $("#email-list").innerHTML = items.map((m) => `
    <li class="clickable" data-id="${m.id}">
      ${m.priority ? `<span class="badge p${m.priority}">${PRIO[m.priority]}</span>` : ""}
      <div class="grow"><div class="title">${esc(m.subject)}</div>
      <div class="sub">${esc(m.sender)} · ${fmtDate(m.received_at)} — ${esc(m.summary || m.snippet)}</div></div>
      ${m.category ? `<span class="badge">${esc(m.category)}</span>` : ""}${m.action_required ? `<span class="badge p1">action</span>` : ""}
    </li>`).join("") || `<li class="muted">Aucun email — cliquez sur « Synchroniser ».</li>`;
}
$("#email-filter").onchange = loadEmails;
$("#email-sync").onclick = (e) => busy(e.target, async () => {
  const r = await api("/emails/sync?limit=30", { method: "POST" });
  toast(`${r.new} nouveaux · ${r.organized || 0} triés · ${r.tasks_created || 0} tâches`, "ok"); loadEmails();
});
$("#email-list").onclick = async (e) => {
  const li = e.target.closest("li[data-id]"); if (!li) return;
  const m = await api(`/emails/${li.dataset.id}`);
  const d = $("#email-detail"); d.classList.remove("hidden");
  d.innerHTML = `<strong>${esc(m.subject)}</strong>\n<span class="muted">${esc(m.sender)}</span>\n\n${esc(m.summary ? `Résumé : ${m.summary}\n\n` : "")}${esc(m.body)}
    <div class="row wrap"><input id="reply-instr" placeholder="Consignes de réponse (ex. accepter, proposer jeudi)">
    <button class="primary" id="reply-btn">Rédiger une réponse</button><button id="listen-btn">🔊 Écouter le résumé</button></div><div id="reply-zone"></div>`;
  $("#listen-btn").onclick = (ev) => busy(ev.target, async () => speak((await api(`/emails/${m.id}/summarize`, { method: "POST" })).summary));
  $("#reply-btn").onclick = (ev) => busy(ev.target, async () => {
    const draft = await api(`/emails/${m.id}/reply-draft`, { method: "POST", body: { instructions: $("#reply-instr").value || "Réponse polie et concise." } });
    $("#reply-zone").replaceChildren(renderDraft(draft));
  });
  d.scrollIntoView({ behavior: "smooth" });
};

// ---------------------------------------------------------------- organisation
async function loadTasks() {
  const tasks = await api("/tasks?include_done=true");
  $("#task-list").innerHTML = tasks.map((t) => `
    <li class="${t.done ? "done" : ""}">
      <input type="checkbox" data-toggle="${t.id}" ${t.done ? "checked" : ""}>
      <div class="grow"><div class="title">${esc(t.title)}</div>
      <div class="sub">${esc(t.category)}${t.due_date ? ` · échéance ${new Date(t.due_date).toLocaleDateString("fr-FR")}` : ""} · ${esc(t.source)}</div></div>
      <span class="badge p${t.priority}">${PRIO[t.priority]}</span>
      <button class="sm" data-del="${t.id}">✕</button>
    </li>`).join("") || `<li class="muted">Aucune tâche</li>`;
}
$("#task-list").onclick = async (e) => {
  const { toggle, del } = e.target.dataset;
  if (toggle) await api(`/tasks/${toggle}`, { method: "PATCH", body: { done: e.target.checked } });
  if (del) await api(`/tasks/${del}`, { method: "DELETE" });
  if (toggle || del) loadTasks();
};
$("#task-form").onsubmit = (e) => { e.preventDefault(); busy($("button", e.target), async () => {
  const f = Object.fromEntries(new FormData(e.target));
  await api("/tasks", { method: "POST", body: { title: f.title, priority: +f.priority, due_date: f.due_date || null } });
  e.target.reset(); loadTasks();
}); };
$("#braindump-btn").onclick = (e) => busy(e.target, async () => {
  const tasks = await api("/organize/braindump", { method: "POST", body: { text: $("#braindump").value } });
  toast(`${tasks.length} tâches créées`, "ok"); $("#braindump").value = ""; loadTasks();
});
$("#briefing-btn").onclick = (e) => busy(e.target, async () => {
  const { briefing } = await api("/organize/briefing");
  const out = $("#briefing-out"); out.classList.remove("hidden"); out.textContent = briefing; speak(briefing);
});

// ---------------------------------------------------------------- santé
api("/health").then((h) => {
  $("#health").textContent = `Groq ${h.groq ? "✅" : "❌"} · IMAP ${h.imap ? "✅" : "—"} · SMTP ${h.smtp ? "✅" : "—"}`;
  if (!h.groq) toast("GROQ_API_KEY manquant dans .env", "error");
}).catch(() => {});
addMsg("assistant", "Bonjour ! Je peux créer des rappels, résumer des textes, trier vos emails et organiser votre journée. Que puis-je faire pour vous ?");
