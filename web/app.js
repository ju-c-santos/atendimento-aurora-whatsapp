"use strict";

const $ = (id) => document.getElementById(id);
const paths = {
  inbox: "M3 13l3-8h12l3 8v6H3z M3 13h5l2 3h4l2-3h5",
  chat: "M21 11a8 8 0 0 1-8 8H8l-5 3 1-6a8 8 0 1 1 17-5Z",
  search: "M16 16l5 5 M18 10a8 8 0 1 1-16 0 8 8 0 0 1 16 0Z",
  headset: "M4 13v-2a8 8 0 0 1 16 0v5a4 4 0 0 1-4 4h-3 M4 11h3v6H4z M17 11h3v6h-3z",
  person: "M16 7a4 4 0 1 1-8 0 4 4 0 0 1 8 0Z M4 21v-2a8 8 0 0 1 16 0v2",
  building: "M3 21h18 M5 21V4h10v17 M15 9h4v12 M8 8h1m2 0h1m-4 4h1m2 0h1m-3 9v-5h3v5",
  save: "M4 3h13l4 4v14H3V3z M7 3v6h9V3 M7 21v-8h10v8",
  send: "m21 3-6 18-4-8-8-4 18-6Z M11 13l10-10",
  arrow: "M3 12h16m-6-6 6 6-6 6",
  back: "m14 5-7 7 7 7",
  close: "m6 6 12 12 M6 18 18 6",
  logout: "M10 3H4v18h6 M9 12h12m-5-5 5 5-5 5",
  eye: "M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12Z M15 12a3 3 0 1 1-6 0 3 3 0 0 1 6 0Z",
  spark: "m12 3 2.4 6.6L21 12l-6.6 2.4L12 21l-2.4-6.6L3 12l6.6-2.4L12 3Z M20 2v4m-2-2h4",
};

for (const el of document.querySelectorAll("[data-icon]")) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  const path = document.createElementNS(svg.namespaceURI, "path");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("fill", "none");
  svg.setAttribute("stroke", "currentColor");
  svg.setAttribute("stroke-width", "1.7");
  svg.setAttribute("stroke-linecap", "round");
  svg.setAttribute("stroke-linejoin", "round");
  svg.setAttribute("aria-hidden", "true");
  path.setAttribute("d", paths[el.dataset.icon]);
  svg.append(path);
  el.append(svg);
}

async function api(path, method = "GET", body) {
  const options = { method, credentials: "same-origin", cache: "no-store", headers: { Accept: "application/json" } };
  if (method !== "GET") options.headers["X-Requested-With"] = "painel";
  if (body !== undefined) {
    options.headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(body);
  }
  let response;
  try {
    response = await fetch("/api/" + path, options);
  } catch {
    throw new Error("Não foi possível conectar ao painel. Verifique sua conexão.");
  }
  if (response.status === 401 && path !== "login") {
    location.replace("/login");
    throw new Error("Sessão expirada. Entre novamente.");
  }
  if (response.status === 204) return null;
  const result = await response.json().catch(() => null);
  if (!response.ok) {
    const detail = result?.detail ?? result?.error;
    throw new Error(typeof detail === "string" ? detail : "Não foi possível concluir esta operação.");
  }
  return result;
}

function initLogin() {
  $("show-password").addEventListener("click", () => {
    const reveal = $("senha").type === "password";
    $("senha").type = reveal ? "text" : "password";
    $("show-password").setAttribute("aria-pressed", String(reveal));
    $("show-password").setAttribute("aria-label", reveal ? "Ocultar senha" : "Mostrar senha");
  });
  $("login-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const button = event.currentTarget.querySelector(".login-submit");
    if (button.disabled) return;
    button.disabled = true;
    $("login-error").hidden = true;
    try {
      await api("login", "POST", { usuario: $("usuario").value.trim(), senha: $("senha").value });
      location.replace("/");
    } catch (error) {
      $("login-error").textContent = error.message;
      $("login-error").hidden = false;
    } finally {
      button.disabled = false;
    }
  });
}

function element(tag, className, value) {
  const el = document.createElement(tag);
  if (className) el.className = className;
  if (value != null) el.textContent = value;
  return el;
}

function initials(name) {
  const words = String(name || "?").trim().split(/\s+/u);
  return (words[0][0] + (words.length > 1 ? words.at(-1)[0] : "")).toLocaleUpperCase("pt-BR");
}

function avatarTone(name) {
  let hash = 0;
  for (const letter of String(name || "")) hash += letter.codePointAt(0);
  return "tone" + (hash % 5);
}

const clockFormat = new Intl.DateTimeFormat("pt-BR", { hour: "2-digit", minute: "2-digit" });
const shortDate = new Intl.DateTimeFormat("pt-BR", { day: "2-digit", month: "2-digit" });
const longDate = new Intl.DateTimeFormat("pt-BR", { day: "numeric", month: "long", year: "numeric" });
function dayLabel(date) {
  const today = new Date();
  if (date.toDateString() === today.toDateString()) return "Hoje";
  today.setDate(today.getDate() - 1);
  if (date.toDateString() === today.toDateString()) return "Ontem";
  return longDate.format(date);
}

function initPanel() {
  const state = {
    settings: null, contacts: [], activeId: null, activeContact: null, unreadOnly: false,
    drafts: new Map(), saved: null, messagesKey: "", listKey: "", settingsSeq: 0, contactsSeq: 0,
    threadSeq: 0, previousView: "contacts", composing: new Set(), switching: false, saving: false,
  };
  let noticeTimer;
  function notify(message, error = false) {
    clearTimeout(noticeTimer);
    $("notice-text").textContent = message;
    $("notice").classList.toggle("error", error);
    $("notice").hidden = false;
    noticeTimer = setTimeout(() => { $("notice").hidden = true; }, error ? 10000 : 4500);
  }
  $("notice-close").onclick = () => { $("notice").hidden = true; };

  function sync(online) {
    $("sync").textContent = online ? "Painel atualizado" : "Conexão interrompida · tentando novamente";
    $("sync-dot").classList.toggle("online", online);
  }

  const profileForm = $("profile-panel");
  const profileFields = Array.from(profileForm.querySelectorAll("[name]"));
  function readProfile() {
    return Object.fromEntries(profileFields.map((field) => [field.name, field.value]));
  }
  function isDirty() {
    return Boolean(state.saved && profileFields.some((field) => field.value !== (state.saved[field.name] || "")));
  }
  function updateSave() {
    const dirty = isDirty();
    $("save-profile").disabled = state.saving || !dirty;
    $("save-status").textContent = dirty ? "Alterações ainda não salvas" : "";
  }
  function updateSettings(settings) {
    const dirty = isDirty();
    state.settings = settings;
    $("demo").hidden = !settings.demo;
    $("username").textContent = settings.user;
    $("bot-switch").setAttribute("aria-checked", String(settings.bot_enabled));
    $("bot-switch").disabled = state.switching;
    $("bot-label").textContent = settings.bot_enabled ? "Bot ligado" : "Bot desligado";
    if (!dirty && !state.saving) {
      for (const field of profileFields) {
        const value = settings.profile[field.name] || "";
        if (field.value !== value) field.value = value;
      }
      state.saved = { ...settings.profile };
    }
    updateSave();
    if (state.activeContact) renderHeader(state.activeContact);
  }
  async function loadSettings() {
    const version = ++state.settingsSeq;
    const settings = await api("settings");
    if (version === state.settingsSeq) updateSettings(settings);
  }

  function renderList() {
    const rows = state.unreadOnly ? state.contacts.filter((c) => c.unread > 0) : state.contacts;
    const newKey = JSON.stringify([state.activeId, state.unreadOnly, rows]);
    $("contact-count").textContent = String(rows.length);
    if (newKey === state.listKey) return;
    state.listKey = newKey;
    const currentFocus = document.activeElement?.dataset.contactId;
    const list = document.createDocumentFragment();
    for (const c of rows) {
      const button = element("button", "contact");
      button.type = "button";
      const id = String(c.id);
      button.dataset.contactId = id;
      button.setAttribute("aria-current", String(id === state.activeId));
      const name = c.name || c.phone;
      const avatar = element("span", "avatar " + avatarTone(name), initials(name));
      avatar.setAttribute("aria-hidden", "true");
      const main = element("span", "contact-main");
      const first = element("span", "contact-line");
      first.append(element("span", "contact-name", name));
      if (c.last_at) {
        const at = new Date(c.last_at);
        if (Number.isFinite(at.getTime())) first.append(element("span", "contact-time", dayLabel(at) === "Hoje" ? clockFormat.format(at) : shortDate.format(at)));
      }
      const second = element("span", "contact-line");
      second.append(element("span", "contact-preview", c.preview || "Sem mensagens recentes"));
      if (c.unread > 0) {
        const unread = element("span", "unread", c.unread);
        unread.setAttribute("aria-label", c.unread + " não lidas");
        second.append(unread);
      }
      main.append(first, second);
      button.append(avatar, main);
      button.onclick = () => selectContact(id, true);
      list.append(button);
    }
    if (!rows.length) list.append(element("p", "empty-list", state.unreadOnly ? "Nenhuma conversa não lida." : "Nenhum contato encontrado."));
    $("contact-list").replaceChildren(list);
    if (currentFocus) Array.from($("contact-list").children).find((b) => b.dataset.contactId === currentFocus)?.focus({ preventScroll: true });
  }

  async function loadContacts() {
    const version = ++state.contactsSeq;
    const query = $("query").value.trim();
    const contacts = await api("contacts?q=" + encodeURIComponent(query));
    if (version !== state.contactsSeq || query !== $("query").value.trim()) return;
    state.contacts = contacts;
    renderList();
    if (!state.activeId && !query && contacts.length && window.matchMedia("(min-width: 651px)").matches) {
      await selectContact(String(contacts[0].id), false);
    }
  }

  function renderHeader(contact) {
    const name = contact.name || contact.phone;
    $("active-name").textContent = name;
    $("active-phone").textContent = contact.phone;
    const avatar = $("active-avatar");
    avatar.textContent = initials(name);
    avatar.className = "avatar large " + avatarTone(name);
    const owner = contact.owner;
    const me = owner === state.settings?.user;
    $("owner-button").textContent = me ? "Devolver ao bot" : "Assumir atendimento";
    const paused = state.settings && !state.settings.bot_enabled;
    let ownerLabel = "Bot em atendimento";
    if (owner === "humano") ownerLabel = "Aguardando atendente";
    else if (owner !== "bot") ownerLabel = "Atendente · " + owner;
    else if (paused) ownerLabel = "Bot pausado";
    $("owner-label").textContent = ownerLabel;
    $("window-label").textContent = contact.window_open ? "Janela de 24 h aberta" : "Janela encerrada";
    $("handoff-reason").hidden = !contact.reason;
    $("handoff-reason").textContent = contact.reason || "";
    const enabled = contact.window_open && !state.composing.has(String(contact.id));
    $("message-text").disabled = !enabled;
    $("send").disabled = !enabled;
    $("message-text").placeholder = contact.window_open ? "Escreva uma resposta…" : "Aguardando nova mensagem do cliente";
    $("compose-note").lastChild.textContent = contact.window_open ? "Resposta manual" : "Aguardando nova mensagem do cliente";
  }

  const kinds = { audio: "Áudio", image: "Imagem", video: "Vídeo", document: "Documento", sticker: "Figurinha", location: "Localização", contacts: "Contato", interactive: "Interação", reaction: "Reação" };
  function renderThread(thread) {
    const { contact, messages } = thread;
    state.activeContact = contact;
    $("conversation").hidden = false;
    $("chat-empty").hidden = true;
    renderHeader(contact);
    const messagesKey = JSON.stringify([contact.id, contact.name, messages]);
    if (state.messagesKey === messagesKey) return;
    const box = $("messages");
    const previousScroll = box.scrollTop;
    const follow = !state.messagesKey || box.scrollHeight - box.clientHeight - previousScroll < 45;
    const fragment = document.createDocumentFragment();
    let day = "";
    for (const m of messages) {
      const at = new Date(m.at);
      const valid = Number.isFinite(at.getTime());
      const newDay = valid ? dayLabel(at) : "";
      if (newDay !== day) {
        day = newDay;
        fragment.append(element("div", "day", day));
      }
      const role = ["cliente", "bot", "atendente"].includes(m.role) ? m.role : "cliente";
      const item = element("article", "message " + role);
      const sender = role === "cliente" ? (contact.name || "Cliente") : role === "bot" ? "Bot" : (m.agent ? "Atendente · " + m.agent : "Atendente");
      item.append(element("span", "sender", sender));
      const content = m.text || kinds[m.kind] || "Mensagem sem texto";
      item.append(element("p", "bubble-text", content));
      const meta = [valid ? clockFormat.format(at) : "", role !== "cliente" ? m.status : ""].filter(Boolean).join(" · ");
      item.append(element("span", "bubble-meta", meta));
      fragment.append(item);
    }
    if (!messages.length) fragment.append(element("p", "empty-list", "Nenhuma mensagem disponível no período de retenção."));
    box.replaceChildren(fragment);
    box.scrollTop = follow ? box.scrollHeight : previousScroll;
    state.messagesKey = messagesKey;
  }

  async function loadThread() {
    const id = state.activeId;
    if (!id) return;
    const version = ++state.threadSeq;
    const result = await api("contacts/" + encodeURIComponent(id));
    if (state.activeId === id && version === state.threadSeq) {
      renderThread(result);
      const contact = state.contacts.find((c) => String(c.id) === id);
      if (contact?.unread) {
        contact.unread = 0;
        renderList();
      }
    }
  }

  async function selectContact(id, fromClick) {
    if (fromClick) document.body.dataset.view = "chat";
    if (id !== state.activeId) {
      if (state.activeId) state.drafts.set(state.activeId, $("message-text").value);
      state.activeId = id;
      state.activeContact = null;
      state.messagesKey = "";
      $("messages").replaceChildren();
      $("message-text").value = state.drafts.get(id) || "";
      $("conversation").hidden = true;
      $("chat-empty").hidden = false;
      renderList();
    }
    try { await loadThread(); } catch (error) { notify(error.message, true); }
  }

  let queryTimer;
  $("query").addEventListener("input", () => {
    clearTimeout(queryTimer);
    state.contactsSeq++;
    queryTimer = setTimeout(() => loadContacts().catch((error) => notify(error.message, true)), 160);
  });
  for (const [id, unread] of [["all-filter", false], ["unread-filter", true]]) {
    $(id).onclick = () => {
      state.unreadOnly = unread;
      $("all-filter").setAttribute("aria-pressed", String(!unread));
      $("unread-filter").setAttribute("aria-pressed", String(unread));
      renderList();
    };
  }
  document.querySelectorAll(".back-list").forEach((button) => {
    button.onclick = () => { document.body.dataset.view = "contacts"; };
  });
  $("open-company").onclick = () => {
    if (document.body.dataset.view === "company") return;
    state.previousView = document.body.dataset.view;
    document.body.dataset.view = "company";
    $("profile-tab").focus();
  };
  $("close-company").onclick = () => {
    document.body.dataset.view = state.previousView;
    $("open-company").focus();
  };
  function companyTab(preview) {
    for (const [id, active] of [["preview", preview], ["profile", !preview]]) {
      $(id + "-tab").setAttribute("aria-selected", String(active));
      $(id + "-tab").tabIndex = active ? 0 : -1;
      $(id + "-panel").hidden = !active;
    }
  }
  for (const tab of ["profile", "preview"]) {
    $(tab + "-tab").onclick = () => companyTab(tab === "preview");
    $(tab + "-tab").onkeydown = (e) => {
      if (["ArrowLeft", "ArrowRight", "Home", "End"].includes(e.key)) {
        e.preventDefault();
        const preview = e.key === "Home" ? false : e.key === "End" ? true : tab === "profile";
        companyTab(preview);
        $(preview ? "preview-tab" : "profile-tab").focus();
      }
    };
  }
  profileForm.oninput = () => { updateSave(); $("preview-result").hidden = true; };
  profileForm.onsubmit = async (e) => {
    e.preventDefault();
    if (!isDirty() || state.saving) return;
    state.saving = true;
    updateSave();
    const profile = readProfile();
    try {
      await api("profile", "PUT", { profile });
      ++state.settingsSeq;
      state.saved = profile;
      notify("Dados da empresa salvos.");
    } catch (error) { notify(error.message, true); }
    finally { state.saving = false; updateSave(); }
  };
  $("preview-form").onsubmit = async (e) => {
    e.preventDefault();
    const text = $("preview-question").value.trim();
    if (!text || $("preview-submit").disabled) return;
    const profile = readProfile();
    $("preview-submit").disabled = true;
    $("preview-result").hidden = false;
    $("preview-answer").textContent = "Gerando resposta…";
    try {
      const result = await api("preview", "POST", { profile, text });
      if (text === $("preview-question").value.trim() && JSON.stringify(profile) === JSON.stringify(readProfile())) {
        $("preview-answer").textContent = result.text;
      } else { $("preview-result").hidden = true; }
    } catch (error) { $("preview-answer").textContent = error.message; }
    finally { $("preview-submit").disabled = false; }
  };
  $("preview-question").oninput = () => { $("preview-result").hidden = true; };
  $("bot-switch").onclick = async () => {
    if (state.switching || !state.settings) return;
    state.switching = true;
    $("bot-switch").disabled = true;
    try {
      await api("bot", "PUT", { enabled: !state.settings.bot_enabled });
      await loadSettings();
    } catch (error) { notify(error.message, true); }
    finally { state.switching = false; $("bot-switch").disabled = false; }
  };
  $("owner-button").onclick = async () => {
    const c = state.activeContact;
    if (!c) return;
    $("owner-button").disabled = true;
    const action = c.owner === state.settings?.user ? "resume" : "assume";
    try {
      await api("contacts/" + encodeURIComponent(c.id) + "/" + action, "POST");
      if (String(c.id) === state.activeId) await loadThread();
      await loadContacts();
    } catch (error) { notify(error.message, true); }
    finally { $("owner-button").disabled = false; }
  };
  $("composer").onsubmit = async (e) => {
    e.preventDefault();
    const id = state.activeId;
    const text = $("message-text").value.trim();
    if (!id || !state.activeContact?.window_open || !text || state.composing.has(id)) return;
    state.composing.add(id);
    renderHeader(state.activeContact);
    try {
      await api("contacts/" + encodeURIComponent(id) + "/messages", "POST", { text });
      state.drafts.delete(id);
      if (state.activeId === id) { $("message-text").value = ""; await loadThread(); }
      await loadContacts();
    } catch (error) { notify(error.message, true); }
    finally {
      state.composing.delete(id);
      if (state.activeId === id && state.activeContact) renderHeader(state.activeContact);
    }
  };
  $("message-text").addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key === "Enter") { e.preventDefault(); $("composer").requestSubmit(); }
  });
  $("logout").onclick = async () => {
    $("logout").disabled = true;
    try { await api("logout", "POST"); location.replace("/login"); }
    catch (error) { notify(error.message, true); $("logout").disabled = false; }
  };

  let refreshing = false;
  async function refresh() {
    if (refreshing || document.hidden) return;
    refreshing = true;
    try {
      const visibleThread = state.activeId && $("conversation").getClientRects().length > 0;
      await Promise.all([loadSettings(), loadContacts(), visibleThread ? loadThread() : null]);
      sync(true);
    } catch (error) {
      sync(false);
      if (!state.settings) notify(error.message, true);
    } finally { refreshing = false; }
  }
  refresh();
  setInterval(refresh, 5000);
  document.addEventListener("visibilitychange", refresh);
}

if ($("login-form")) initLogin();
if ($("contact-list")) initPanel();
