/* Dociqen AI client. Vanilla ES6, no build step.
   Sections: helpers, theme, API, toasts, auth, sidebar, history, markdown, conversation,
   chat streaming, uploads, composer, dialogs, init. */

const $ = (selector, scope = document) => scope.querySelector(selector);
const $$ = (selector, scope = document) => Array.from(scope.querySelectorAll(selector));
const root = document.documentElement;

const KEYS = {
  token: "dociqen-token",
  theme: "dociqen-theme",
  sidebar: "dociqen-sidebar",
  last: "dociqen-last-thread",
  voice: "dociqen-voice",
};

const store = {
  get(key) {
    try { return localStorage.getItem(key); } catch { return null; }
  },
  set(key, value) {
    try { localStorage.setItem(key, value); } catch { /* storage blocked: the app still works for this session */ }
  },
  remove(key) {
    try { localStorage.removeItem(key); } catch { /* ignore */ }
  },
};

const icon = (name, cls = "") => `<svg class="i ${cls}" aria-hidden="true"><use href="#i-${name}"/></svg>`;
const escapeHtml = (value) =>
  String(value).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const uid = () => Math.random().toString(36).slice(2, 10);
const mobileQuery = window.matchMedia("(max-width: 860px)");
const darkQuery = window.matchMedia("(prefers-color-scheme: dark)");

const state = {
  token: store.get(KEYS.token),
  user: null,
  config: {},
  conversations: [],
  activeId: null,
  docs: [],
  pending: [],
  streaming: null,
  webSearch: false,
  search: "",
  stick: true,
  epoch: 0,
  uploadChain: Promise.resolve(),
  listSeq: 0,
};

const INTENT_LABEL = {
  document: "From your documents",
  realtime: "Live web search",
  general: "General answer",
};

/* ------------------------------------------------------------------ theme */

function themePreference() {
  const stored = store.get(KEYS.theme);
  return stored === "light" || stored === "dark" ? stored : "system";
}

function applyTheme(preference) {
  const dark = preference === "dark" || (preference === "system" && darkQuery.matches);
  root.dataset.theme = dark ? "dark" : "light";
  root.dataset.themePref = preference;
  const meta = $('meta[name="theme-color"]');
  if (meta) meta.setAttribute("content", dark ? "#0b110d" : "#f3f6f4");
  $$("[data-theme-choice]").forEach((button) =>
    button.setAttribute("aria-pressed", String(button.dataset.themeChoice === preference))
  );
}

darkQuery.addEventListener("change", () => {
  if (themePreference() === "system") applyTheme("system");
});

/* ------------------------------------------------------------------ API */

class ApiError extends Error {
  constructor(message, status = 0) {
    super(message);
    this.status = status;
  }
}

function errorDetail(data) {
  if (!data) return "";
  if (typeof data.detail === "string") return data.detail;
  if (Array.isArray(data.detail) && data.detail[0]?.msg) return data.detail[0].msg;
  return "";
}

async function api(path, { method = "GET", body, signal, auth = true } = {}) {
  const headers = {};
  if (auth && state.token) headers.Authorization = `Bearer ${state.token}`;
  let payload;
  if (body !== undefined) {
    headers["Content-Type"] = "application/json";
    payload = JSON.stringify(body);
  }
  let response;
  try {
    response = await fetch(path, { method, headers, body: payload, signal });
  } catch (error) {
    if (error.name === "AbortError") throw error;
    throw new ApiError("Cannot reach the server. Check your connection and try again.");
  }
  if (response.status === 401 && auth && state.token) {
    handleUnauthorized();
    throw new ApiError("Your session expired. Sign in again.", 401);
  }
  if (response.status === 204) return null;
  const data = await response.json().catch(() => null);
  if (!response.ok) throw new ApiError(errorDetail(data) || `Request failed (${response.status}).`, response.status);
  return data;
}

/* ------------------------------------------------------------------ toasts */

function toast(message, kind = "info", duration = 5200) {
  const host = $("#toasts");
  while (host.children.length >= 4) host.firstElementChild.remove();
  const element = document.createElement("div");
  element.className = "toast";
  element.dataset.kind = kind;
  element.innerHTML = `${icon(kind === "error" ? "alert" : "info")}<div></div><button class="icon-btn" type="button" aria-label="Dismiss">${icon("x", "i-sm")}</button>`;
  $("div", element).textContent = message;
  $("button", element).addEventListener("click", () => element.remove());
  host.append(element);
  if (duration) setTimeout(() => element.remove(), duration);
}

async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    const area = document.createElement("textarea");
    area.value = text;
    area.style.position = "fixed";
    area.style.opacity = "0";
    document.body.append(area);
    area.select();
    let ok = false;
    try { ok = document.execCommand("copy"); } catch { ok = false; }
    area.remove();
    return ok;
  }
}

function flashCopied(button) {
  const label = $("span", button);
  if (!label || button.dataset.busy) return;
  const original = label.textContent;
  button.dataset.busy = "1";
  label.textContent = "Copied";
  setTimeout(() => {
    label.textContent = original;
    delete button.dataset.busy;
  }, 1600);
}

/* ------------------------------------------------------------------ auth */

let authMode = "login";

function setState(next) {
  root.dataset.state = next;
}

function showAuthError(message) {
  const element = $("#auth-error");
  element.textContent = message || "";
  element.hidden = !message;
}

function setAuthMode(mode) {
  authMode = mode;
  const register = mode === "register";
  $$(".tab").forEach((tab) => tab.setAttribute("aria-selected", String(tab.dataset.mode === mode)));
  $("#auth-form").setAttribute("aria-labelledby", register ? "tab-register" : "tab-login");
  $("#name-field").hidden = !register;
  $("#auth-heading").textContent = register ? "Create your account" : "Sign in to Dociqen";
  $("#auth-sub").textContent = register ? "Free to start. Your documents stay in your threads." : "Pick up where you left off.";
  $("#auth-submit").textContent = register ? "Create account" : "Sign in";
  $("#auth-password").autocomplete = register ? "new-password" : "current-password";
  showAuthError("");
}

function showAuth(message) {
  setState("auth");
  showAuthError(message || "");
}

async function submitAuth(event) {
  event.preventDefault();
  showAuthError("");
  const email = $("#auth-email").value.trim();
  const password = $("#auth-password").value;
  const fullName = $("#auth-name").value.trim();
  if (!/^\S+@\S+\.\S+$/.test(email)) return showAuthError("Enter a valid email address.");
  if (!password) return showAuthError("Enter your password.");
  if (authMode === "register" && password.length < 8) return showAuthError("Password must be at least 8 characters.");

  const button = $("#auth-submit");
  const label = button.textContent;
  button.disabled = true;
  button.textContent = authMode === "register" ? "Creating account..." : "Signing in...";
  try {
    const data = await api(authMode === "register" ? "/api/auth/register" : "/api/auth/login", {
      method: "POST",
      auth: false,
      body: authMode === "register" ? { email, password, full_name: fullName } : { email, password },
    });
    state.token = data.token;
    store.set(KEYS.token, data.token);
    state.user = data.user;
    $("#auth-password").value = "";
    await enterApp();
  } catch (error) {
    showAuthError(error.message);
  } finally {
    button.disabled = false;
    button.textContent = label;
  }
}

function resetSession() {
  abortStreaming();
  stopVoice();
  state.epoch += 1;
  state.token = null;
  state.user = null;
  state.conversations = [];
  state.activeId = null;
  state.docs = [];
  state.pending = [];
  state.search = "";
  $("#history-search").value = "";
  $("#messages").innerHTML = "";
  renderHistory();
  renderAttachments();
  store.remove(KEYS.token);
  store.remove(KEYS.last);
  delete root.dataset.nav;
  syncSidebarInert();
}

function logout() {
  resetSession();
  $("#auth-form").reset();
  setAuthMode("login");
  setState("auth");
}

function handleUnauthorized() {
  if (!state.token) return;
  resetSession();
  setAuthMode("login");
  showAuth("Your session expired. Sign in again.");
}

function initials(user) {
  const source = (user.full_name || user.email || "?").trim();
  const parts = source.split(/\s+/).filter(Boolean);
  const letters = parts.length > 1 ? parts[0][0] + parts[1][0] : source.slice(0, 1);
  return letters.toUpperCase();
}

function renderProfile() {
  const user = state.user;
  $("#profile-name").textContent = user.full_name || user.email;
  $("#profile-email").textContent = user.email;
  const avatar = $("#profile-avatar");
  avatar.textContent = "";
  if (user.avatar_url && /^https:\/\//.test(user.avatar_url)) {
    const image = new Image();
    image.alt = "";
    image.referrerPolicy = "no-referrer";
    image.addEventListener("error", () => {
      image.remove();
      avatar.textContent = initials(user);
    });
    image.src = user.avatar_url;
    avatar.append(image);
  } else {
    avatar.textContent = initials(user);
  }
}

async function enterApp() {
  renderProfile();
  setState("app");
  $("#llm-notice").hidden = state.config.llm_configured !== false;
  $("#dropzone-note").textContent = `PDF, DOCX, TXT, PNG or JPG, up to ${state.config.max_upload_mb || 25} MB each`;
  await loadConversations();
  const last = store.get(KEYS.last);
  if (last && state.conversations.some((c) => c.id === last)) {
    await openConversation(last);
  } else {
    newThread({ focus: false });
  }
  if (!mobileQuery.matches) $("#input").focus();
}

/* ------------------------------------------------------------------ sidebar */

function syncSidebarInert() {
  const hidden = mobileQuery.matches ? root.dataset.nav !== "open" : root.dataset.sidebar === "collapsed";
  $("#sidebar").inert = hidden;
}

function sidebarHidden() {
  return mobileQuery.matches ? root.dataset.nav !== "open" : root.dataset.sidebar === "collapsed";
}

function toggleSidebar() {
  if (mobileQuery.matches) {
    if (root.dataset.nav === "open") delete root.dataset.nav;
    else root.dataset.nav = "open";
  } else if (root.dataset.sidebar === "collapsed") {
    delete root.dataset.sidebar;
    store.set(KEYS.sidebar, "open");
  } else {
    root.dataset.sidebar = "collapsed";
    store.set(KEYS.sidebar, "collapsed");
  }
  syncSidebarInert();
}

function closeMobileNav() {
  if (mobileQuery.matches && root.dataset.nav === "open") {
    delete root.dataset.nav;
    syncSidebarInert();
  }
}

mobileQuery.addEventListener("change", syncSidebarInert);

/* ------------------------------------------------------------------ history */

function groupLabel(date) {
  const startOfDay = (d) => new Date(d.getFullYear(), d.getMonth(), d.getDate());
  const days = Math.round((startOfDay(new Date()) - startOfDay(date)) / 86400000);
  if (days <= 0) return "Today";
  if (days === 1) return "Yesterday";
  if (days <= 7) return "Previous 7 days";
  if (days <= 30) return "Previous 30 days";
  return date.toLocaleString(undefined, { month: "long", year: "numeric" });
}

function renderHistory() {
  const host = $("#history");
  if (!state.conversations.length) {
    host.innerHTML = "";
    const empty = document.createElement("p");
    empty.className = "history-empty";
    empty.textContent = state.search.trim()
      ? `No threads match "${state.search.trim()}".`
      : "No threads yet. Start one with a question or a file.";
    host.append(empty);
    return;
  }
  let html = "";
  let currentGroup = "";
  for (const conversation of state.conversations) {
    const label = groupLabel(new Date(conversation.updated_at));
    if (label !== currentGroup) {
      currentGroup = label;
      html += `<div class="history-group">${escapeHtml(label)}</div>`;
    }
    const active = conversation.id === state.activeId;
    const title = escapeHtml(conversation.title);
    html += `<div class="hist-item" data-id="${conversation.id}"${active ? ' aria-current="true"' : ""}>
      <button class="hist-link" type="button" data-action="open"${active ? ' aria-current="page"' : ""}><span class="hist-title">${title}</span></button>
      <div class="hist-actions">
        <button class="icon-btn" type="button" data-action="rename" aria-label="Rename thread: ${title}" title="Rename">${icon("pencil", "i-sm")}</button>
        <button class="icon-btn" type="button" data-action="delete" aria-label="Delete thread: ${title}" title="Delete">${icon("trash", "i-sm")}</button>
      </div>
    </div>`;
  }
  host.innerHTML = html;
}

async function loadConversations({ silent = false } = {}) {
  const query = state.search.trim();
  const sequence = ++state.listSeq;
  try {
    const data = await api(`/api/conversations${query ? `?q=${encodeURIComponent(query)}` : ""}`);
    if (sequence !== state.listSeq) return;
    state.conversations = data.conversations;
    renderHistory();
  } catch (error) {
    if (!silent && error.status !== 401) toast(error.message, "error");
  }
}

function upsertConversation(conversation) {
  if (state.search.trim()) return;
  const now = new Date().toISOString();
  const existing = state.conversations.find((c) => c.id === conversation.id);
  if (existing) Object.assign(existing, conversation, { updated_at: now });
  else state.conversations.unshift({ active_document_name: null, created_at: now, updated_at: now, ...conversation });
  state.conversations.sort((a, b) => b.updated_at.localeCompare(a.updated_at));
  renderHistory();
}

/* ------------------------------------------------------------------ markdown */

const FORBIDDEN_TAGS = [
  "img", "picture", "source", "style", "form", "input", "textarea", "select", "button",
  "iframe", "svg", "math", "link", "meta", "base", "object", "embed",
];

let markdownReady = false;
function setupMarkdown() {
  if (markdownReady || !window.marked || !window.DOMPurify) return;
  window.marked.use({ gfm: true, breaks: false });
  window.DOMPurify.addHook("afterSanitizeAttributes", (node) => {
    if (node.tagName !== "A") return;
    const href = node.getAttribute("href") || "";
    if (/^https?:\/\//i.test(href)) {
      node.setAttribute("target", "_blank");
      node.setAttribute("rel", "noopener noreferrer nofollow");
    } else {
      node.removeAttribute("href");
    }
  });
  markdownReady = true;
}

function enhanceCode(container) {
  $$("pre", container).forEach((pre) => {
    const code = $("code", pre);
    if (!code) return;
    const language = ((code.className.match(/language-([\w+#-]+)/) || [])[1] || "").toLowerCase();
    if (language && window.hljs && window.hljs.getLanguage(language)) {
      try { window.hljs.highlightElement(code); } catch { /* leave unhighlighted */ }
    }
    const wrapper = document.createElement("div");
    wrapper.className = "code";
    const head = document.createElement("div");
    head.className = "code-head";
    head.innerHTML = `<span>${escapeHtml(language || "text")}</span><button class="code-copy" type="button" data-action="copy-code">${icon("copy", "i-sm")}<span>Copy</span></button>`;
    pre.replaceWith(wrapper);
    wrapper.append(head, pre);
  });
}

function wrapTables(container) {
  $$("table", container).forEach((table) => {
    const wrapper = document.createElement("div");
    wrapper.className = "table-wrap";
    table.replaceWith(wrapper);
    wrapper.append(table);
  });
}

function linkCitations(container, sources) {
  if (!sources || !sources.length) return;
  const known = new Set(sources.map((s) => s.id));
  const walker = document.createTreeWalker(container, NodeFilter.SHOW_TEXT, {
    acceptNode(node) {
      if (!/\[S\d/.test(node.nodeValue)) return NodeFilter.FILTER_REJECT;
      for (let parent = node.parentElement; parent && parent !== container; parent = parent.parentElement) {
        if (["CODE", "PRE", "A"].includes(parent.tagName)) return NodeFilter.FILTER_REJECT;
      }
      return NodeFilter.FILTER_ACCEPT;
    },
  });
  const nodes = [];
  while (walker.nextNode()) nodes.push(walker.currentNode);
  const pattern = /\[S(\d+(?:\s*,\s*S?\d+)*)\]/g;
  for (const node of nodes) {
    const text = node.nodeValue;
    const fragment = document.createDocumentFragment();
    let last = 0;
    let changed = false;
    let match;
    pattern.lastIndex = 0;
    while ((match = pattern.exec(text))) {
      const ids = match[1].split(",").map((part) => parseInt(part.replace(/\D/g, ""), 10));
      if (!ids.every((id) => known.has(id))) continue;
      changed = true;
      fragment.append(document.createTextNode(text.slice(last, match.index)));
      for (const id of ids) {
        const button = document.createElement("button");
        button.type = "button";
        button.className = "cite";
        button.dataset.cite = String(id);
        button.textContent = String(id);
        button.setAttribute("aria-label", `Open source ${id}`);
        fragment.append(button);
      }
      last = match.index + match[0].length;
    }
    if (changed) {
      fragment.append(document.createTextNode(text.slice(last)));
      node.replaceWith(fragment);
    }
  }
}

function renderMarkdown(container, text, sources) {
  setupMarkdown();
  if (!markdownReady) {
    container.textContent = text;
    return;
  }
  const html = window.marked.parse(text || "");
  container.innerHTML = window.DOMPurify.sanitize(html, { FORBID_TAGS: FORBIDDEN_TAGS, FORBID_ATTR: ["style", "srcset"] });
  enhanceCode(container);
  wrapTables(container);
  linkCitations(container, sources);
}

/* ------------------------------------------------------------------ conversation view */

const threadEl = $("#thread");
const messagesEl = $("#messages");

function nearBottom() {
  return threadEl.scrollHeight - threadEl.scrollTop - threadEl.clientHeight < 90;
}

function updateJump() {
  $("#jump").hidden = !(state.streaming && !state.stick);
}

function scrollToBottom(force = false) {
  if (force) state.stick = true;
  threadEl.scrollTop = threadEl.scrollHeight;
  updateJump();
}

threadEl.addEventListener("scroll", () => {
  state.stick = nearBottom();
  updateJump();
}, { passive: true });

function setTitle(title) {
  $("#thread-title-text").textContent = title || "New thread";
  $("#thread-title").disabled = !state.activeId;
}

function showWelcome(visible) {
  $("#welcome").hidden = !visible;
  if (visible) renderDashboard();
}

/* ------------------------------------------------------------------ dashboard
   The empty thread is a dashboard. Everything on it comes from data already loaded
   (the signed-in user and the conversation list), so it adds no requests. */

function fileKind(name) {
  const ext = (String(name).split(".").pop() || "").toLowerCase();
  if (ext === "pdf") return { type: "pdf", label: "PDF" };
  if (ext === "docx" || ext === "doc") return { type: "doc", label: "DOC" };
  if (["png", "jpg", "jpeg"].includes(ext)) return { type: "img", label: "IMG" };
  return { type: "txt", label: "TXT" };
}

function greetingText() {
  const hour = new Date().getHours();
  const part = hour < 5 ? "Working late" : hour < 12 ? "Good morning" : hour < 17 ? "Good afternoon" : "Good evening";
  const name = (state.user?.name || "").trim().split(/\s+/)[0];
  return name ? `${part}, ${name}` : part;
}

function whenLabel(iso) {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "";
  const days = Math.floor((Date.now() - date.getTime()) / 86400000);
  if (days <= 0) return date.toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" });
  if (days === 1) return "Yesterday";
  if (days < 7) return date.toLocaleDateString(undefined, { weekday: "long" });
  return date.toLocaleDateString(undefined, { day: "numeric", month: "short" });
}

function renderDashboard() {
  const greeting = $("#greeting");
  if (greeting) greeting.textContent = greetingText();

  const docs = $("#recent-docs");
  const withDocs = state.conversations.filter((c) => c.active_document_name).slice(0, 3);
  docs.innerHTML = "";
  if (!withDocs.length) {
    docs.innerHTML = '<div class="empty-card"><strong>No documents yet</strong><span>Files you add appear here, with the thread they belong to.</span></div>';
  }
  for (const conversation of withDocs) {
    const kind = fileKind(conversation.active_document_name);
    const card = document.createElement("button");
    card.type = "button";
    card.className = "doc-card";
    card.dataset.open = conversation.id;
    card.innerHTML = `<span class="ftype" data-type="${kind.type}" aria-hidden="true">${kind.label}</span>
      <span class="doc-main"><strong></strong><span></span></span>${icon("arrow-right", "i-sm doc-go")}`;
    $("strong", card).textContent = conversation.active_document_name;
    $(".doc-main span", card).textContent = `${conversation.title} \u00b7 ${whenLabel(conversation.updated_at)}`;
    docs.append(card);
  }

  const recent = state.conversations.slice(0, 5);
  $("#recent-section").hidden = recent.length === 0;
  const list = $("#recent-convos");
  list.innerHTML = "";
  for (const conversation of recent) {
    const row = document.createElement("button");
    row.type = "button";
    row.className = "convo-row";
    row.dataset.open = conversation.id;
    row.innerHTML = `${icon("chat", "i-sm")}<span class="convo-title"></span><span class="convo-doc"></span><span class="convo-when"></span>`;
    $(".convo-title", row).textContent = conversation.title;
    $(".convo-when", row).textContent = whenLabel(conversation.updated_at);
    if (conversation.active_document_name) {
      $(".convo-doc", row).innerHTML = `${icon("file", "i-sm")}<span></span>`;
      $(".convo-doc span", row).textContent = conversation.active_document_name;
    }
    list.append(row);
  }
}

function addExchange(question) {
  const element = document.createElement("section");
  element.className = "exchange";
  element.innerHTML = '<div class="q"><span class="sr-only">You: </span></div>';
  $(".q", element).append(document.createTextNode(question));
  messagesEl.append(element);
  showWelcome(false);
  return element;
}

function ensureAssistant(exchange) {
  let block = $(".a", exchange);
  if (!block) {
    block = document.createElement("div");
    block.className = "a";
    block.innerHTML = `<div class="a-meta"><span class="a-avatar" aria-hidden="true">${icon("brand")}</span><span class="a-name">Dociqen</span></div><div class="prose"></div>`;
    exchange.append(block);
  }
  return block;
}

function setIntent(block, intent) {
  const meta = $(".a-meta", block);
  let tag = $(".tag", meta);
  if (!intent) return tag?.remove();
  if (!tag) {
    tag = document.createElement("span");
    tag.className = "tag";
    const anchor = $(".a-name", meta);
    if (anchor) anchor.after(tag);
    else meta.prepend(tag);
  }
  tag.dataset.intent = intent;
  tag.textContent = INTENT_LABEL[intent] || intent;
}

function setStatus(block, text) {
  const meta = $(".a-meta", block);
  let status = $(".status", meta);
  if (!text) return status?.remove();
  if (!status) {
    status = document.createElement("span");
    status.className = "status";
    meta.append(status);
  }
  status.textContent = text;
}

function addNote(block, text) {
  const note = document.createElement("span");
  note.className = "a-note";
  note.textContent = text;
  $(".a-meta", block).append(note);
}

function sourceRow(source) {
  const item = document.createElement("li");
  item.className = "source";
  item.dataset.sourceId = String(source.id);
  const isWeb = source.kind === "web";
  const safeUrl = isWeb && /^https?:\/\//i.test(source.url || "") ? source.url : "";
  const name = isWeb ? source.title || source.domain || "Web result" : source.filename;
  const nameHtml = safeUrl
    ? `<a href="${escapeHtml(safeUrl)}" target="_blank" rel="noopener noreferrer nofollow">${escapeHtml(name)}</a>`
    : escapeHtml(name);
  const meta = isWeb ? escapeHtml(source.domain || "") : `Page ${escapeHtml(source.page)}`;
  item.innerHTML = `<span class="source-id">S${escapeHtml(source.id)}</span>
    <div class="source-main"><div class="source-head"><span class="source-name">${nameHtml}</span><span class="source-meta">${meta}</span></div></div>
    <p class="source-snippet"></p>`;
  $(".source-snippet", item).textContent = source.snippet || "";
  if (typeof source.score === "number") {
    const percent = Math.max(0, Math.min(100, Math.round(source.score * 100)));
    const score = document.createElement("span");
    score.className = "score";
    score.title = "Relevance to your question";
    score.innerHTML = `<span class="score-bar"><i></i></span><span>${percent}%</span>`;
    $("i", score).style.width = `${percent}%`;
    $(".source-head", item).append(score);
  }
  return item;
}

function buildActions(exchange) {
  const block = $(".a", exchange);
  const message = exchange._msg;
  if (!block || !message) return;
  const previousDrawer = $(".sources", block);
  const wasOpen = previousDrawer ? !previousDrawer.hidden : false;
  $(".a-actions", block)?.remove();
  previousDrawer?.remove();

  const actions = document.createElement("div");
  actions.className = "a-actions";
  actions.innerHTML = `<button class="text-btn" type="button" data-action="copy-answer">${icon("copy", "i-sm")}<span>Copy</span></button>`;
  if (voice.canSpeak) {
    actions.insertAdjacentHTML(
      "beforeend",
      `<button class="text-btn" type="button" data-action="speak" aria-label="Read this answer aloud">${icon("volume", "i-sm")}<span>Listen</span></button>`
    );
  }
  block.append(actions);

  if (message.sources && message.sources.length) {
    const count = message.sources.length;
    actions.insertAdjacentHTML(
      "beforeend",
      `<button class="text-btn" type="button" data-action="toggle-sources" aria-expanded="${wasOpen}">${icon("file", "i-sm")}<span>${count === 1 ? "1 source" : `${count} sources`}</span>${icon("chevron-down", "i-sm chev")}</button>`
    );
    const drawer = document.createElement("div");
    drawer.className = "sources";
    drawer.hidden = !wasOpen;
    const list = document.createElement("ol");
    list.className = "source-list";
    message.sources.forEach((source) => list.append(sourceRow(source)));
    drawer.append(list);
    block.append(drawer);
  }
  syncSpeakButtons();
}

function openSourceFor(exchange, id) {
  const block = $(".a", exchange);
  const drawer = $(".sources", block);
  if (!drawer) return;
  drawer.hidden = false;
  const toggle = $('[data-action="toggle-sources"]', block);
  if (toggle) toggle.setAttribute("aria-expanded", "true");
  const row = $(`[data-source-id="${id}"]`, drawer);
  if (!row) return;
  row.scrollIntoView({ block: "nearest", behavior: "smooth" });
  row.classList.add("flash");
  setTimeout(() => row.classList.remove("flash"), 1400);
}

function renderStoredMessages(messages) {
  messagesEl.innerHTML = "";
  let current = null;
  for (const message of messages) {
    if (message.role === "user") {
      current = addExchange(message.content);
    } else {
      if (!current || $(".a", current)) current = addExchange("");
      const block = ensureAssistant(current);
      current._msg = { content: message.content, sources: message.sources || [], intent: message.intent };
      setIntent(block, message.intent);
      renderMarkdown($(".prose", block), message.content, current._msg.sources);
      buildActions(current);
    }
  }
  showWelcome(messages.length === 0);
}

messagesEl.addEventListener("click", async (event) => {
  const target = event.target.closest("button");
  if (!target) return;
  const exchange = target.closest(".exchange");
  if (target.classList.contains("cite")) {
    if (exchange) openSourceFor(exchange, target.dataset.cite);
    return;
  }
  switch (target.dataset.action) {
    case "copy-answer":
      if (exchange?._msg && (await copyText(exchange._msg.content))) flashCopied(target);
      break;
    case "copy-code": {
      const code = $("pre", target.closest(".code"));
      if (code && (await copyText(code.textContent.replace(/\n$/, "")))) flashCopied(target);
      break;
    }
    case "speak":
      if (voice.speaking && voice.speaking.exchange === exchange) stopSpeaking();
      else speakExchange(exchange);
      break;
    case "toggle-sources": {
      const drawer = $(".sources", exchange);
      if (!drawer) break;
      drawer.hidden = !drawer.hidden;
      target.setAttribute("aria-expanded", String(!drawer.hidden));
      break;
    }
    default:
  }
});

async function openConversation(id) {
  if (id === state.activeId && !state.streaming) return closeMobileNav();
  abortStreaming();
  stopVoice();
  state.epoch += 1;
  const epoch = state.epoch;
  threadEl.setAttribute("aria-busy", "true");
  try {
    const data = await api(`/api/conversations/${id}`);
    if (epoch !== state.epoch) return;
    state.activeId = id;
    state.docs = data.documents;
    state.pending = [];
    setTitle(data.conversation.title);
    renderStoredMessages(data.messages);
    renderAttachments();
    renderHistory();
    store.set(KEYS.last, id);
    scrollToBottom(true);
    closeMobileNav();
  } catch (error) {
    if (error.status === 404) {
      store.remove(KEYS.last);
      toast("That thread no longer exists.", "error");
      await loadConversations();
      newThread({ focus: false });
    } else if (error.status !== 401) {
      toast(error.message, "error");
    }
  } finally {
    threadEl.removeAttribute("aria-busy");
  }
}

function newThread({ focus = true } = {}) {
  abortStreaming();
  stopVoice();
  state.epoch += 1;
  state.activeId = null;
  state.docs = [];
  state.pending = [];
  messagesEl.innerHTML = "";
  showWelcome(true);
  setTitle(null);
  renderAttachments();
  renderHistory();
  store.remove(KEYS.last);
  closeMobileNav();
  threadEl.scrollTop = 0;
  if (focus && !mobileQuery.matches) $("#input").focus();
}

/* ------------------------------------------------------------------ chat streaming */

function abortStreaming() {
  if (state.streaming) state.streaming.controller.abort();
}

function showTurnError(turn, message) {
  const block = turn.block;
  $(".a-error", block)?.remove();
  const error = document.createElement("p");
  error.className = "a-error";
  error.setAttribute("role", "alert");
  error.textContent = message;
  $(".prose", block).after(error);
}

function scheduleRender(turn) {
  turn.dirty = true;
  if (turn.timer) return;
  const wait = Math.max(0, 70 - (performance.now() - turn.lastRender));
  turn.timer = setTimeout(() => {
    turn.timer = 0;
    flushRender(turn);
  }, wait);
}

function flushRender(turn) {
  if (!turn.dirty) return;
  turn.dirty = false;
  turn.lastRender = performance.now();
  const message = turn.exchange._msg;
  renderMarkdown($(".prose", turn.block), message.content, message.sources);
  if (state.stick && turn.epoch === state.epoch) scrollToBottom();
}

function handleChatEvent(turn, event) {
  const message = turn.exchange._msg;
  switch (event.type) {
    case "meta":
      if (turn.epoch === state.epoch) {
        if (!state.activeId) {
          state.activeId = event.conversation_id;
          store.set(KEYS.last, event.conversation_id);
        }
        setTitle(event.title);
        upsertConversation({ id: event.conversation_id, title: event.title });
      }
      message.intent = event.intent;
      setIntent(turn.block, event.intent);
      break;
    case "intent":
      message.intent = event.intent;
      setIntent(turn.block, event.intent);
      break;
    case "status":
      setStatus(turn.block, event.text);
      break;
    case "sources":
      message.sources = event.sources;
      buildActions(turn.exchange);
      break;
    case "token":
      if (!message.content) setStatus(turn.block, "");
      message.content += event.text;
      scheduleRender(turn);
      break;
    case "error":
      showTurnError(turn, event.message);
      break;
    default:
  }
}

async function readNdjson(response, onEvent) {
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  const handleLine = (line) => {
    if (!line.trim()) return;
    let parsed;
    try { parsed = JSON.parse(line); } catch { return; }
    onEvent(parsed);
  };
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let index;
    while ((index = buffer.indexOf("\n")) >= 0) {
      handleLine(buffer.slice(0, index));
      buffer = buffer.slice(index + 1);
    }
  }
  handleLine(buffer + decoder.decode());
}

async function sendMessage() {
  if (state.streaming) return;
  const input = $("#input");
  const text = input.value.trim();
  if (!text) return;
  if (state.pending.some((item) => item.kind === "uploading")) {
    toast("Wait for the upload to finish, then send your question.");
    return;
  }

  const viaVoice = voice.pendingSend;
  voice.pendingSend = false;
  if (voice.listening) stopListening({ cancel: true });
  stopSpeaking();

  input.value = "";
  autosize();
  updateComposerUi();

  const exchange = addExchange(text);
  const block = ensureAssistant(exchange);
  exchange._msg = { content: "", sources: [], intent: null };
  setStatus(block, "Thinking");

  const controller = new AbortController();
  const turn = { controller, exchange, block, epoch: state.epoch, stopped: false, dirty: false, timer: 0, lastRender: 0 };
  state.streaming = turn;
  updateComposerUi();
  scrollToBottom(true);

  try {
    const response = await fetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json", Authorization: `Bearer ${state.token}` },
      body: JSON.stringify({ conversation_id: state.activeId, message: text, web_search: state.webSearch }),
      signal: controller.signal,
    });
    if (response.status === 401) {
      handleUnauthorized();
      throw new ApiError("Your session expired. Sign in again.", 401);
    }
    if (!response.ok) {
      const data = await response.json().catch(() => null);
      throw new ApiError(errorDetail(data) || `Request failed (${response.status}).`, response.status);
    }
    await readNdjson(response, (event) => handleChatEvent(turn, event));
  } catch (error) {
    if (error.name === "AbortError") turn.stopped = true;
    else if (error.status !== 401) showTurnError(turn, error.message || "Something went wrong. Try again.");
  } finally {
    clearTimeout(turn.timer);
    turn.dirty = true;
    flushRender(turn);
    setStatus(block, "");
    if (turn.stopped) addNote(block, "Stopped");
    const message = exchange._msg;
    if (message.content) buildActions(exchange);
    else if (!$(".a-error", block)) $(".prose", block).remove();
    state.streaming = null;
    updateComposerUi();
    updateJump();
    if (root.dataset.state === "app") loadConversations({ silent: true });
    if (message.content && !turn.stopped && turn.epoch === state.epoch) onAnswerComplete(exchange, viaVoice);
  }
}

/* ------------------------------------------------------------------ uploads and attachments */

const ALLOWED_FALLBACK = [".pdf", ".docx", ".txt", ".png", ".jpg", ".jpeg"];

function extensionOf(name) {
  const index = name.lastIndexOf(".");
  return index >= 0 ? name.slice(index).toLowerCase() : "";
}

function pagesLabel(count) {
  return `${count} ${count === 1 ? "page" : "pages"}`;
}

function renderAttachments() {
  const box = $("#attachments");
  const items = [
    ...state.docs.map((doc) => ({ kind: "ready", name: doc.filename, meta: pagesLabel(doc.pages) })),
    ...state.pending,
  ];
  box.hidden = items.length === 0;
  const docCount = $("#doc-count");
  docCount.hidden = state.docs.length === 0;
  $("#doc-count-text").textContent = state.docs.length === 1 ? "1 document" : `${state.docs.length} documents`;
  box.innerHTML = "";
  for (const item of items) {
    const chip = document.createElement("div");
    chip.className = "chip";
    chip.dataset.kind = item.kind;
    const kind = fileKind(item.name);
    chip.innerHTML = `<span class="ftype sm" data-type="${kind.type}" aria-hidden="true">${kind.label}</span>
      <span class="chip-body"><span class="chip-name"></span><span class="chip-meta"></span></span>`;
    $(".chip-name", chip).textContent = item.name;
    const meta = $(".chip-meta", chip);
    meta.textContent = item.kind === "uploading" ? item.meta || "Reading" : item.kind === "ready" ? `Ready${item.meta ? ", " + item.meta : ""}` : item.meta || "";
    if (item.kind === "error") meta.title = item.meta || "";
    chip.title = item.name;
    if (item.kind !== "uploading") {
      const remove = document.createElement("button");
      remove.type = "button";
      remove.className = "icon-btn chip-x";
      remove.dataset.kind = item.kind;
      remove.dataset.name = item.name;
      remove.dataset.id = item.id || "";
      remove.setAttribute("aria-label", `Remove ${item.name}`);
      remove.innerHTML = icon("x", "i-sm");
      chip.append(remove);
    } else {
      chip.insertAdjacentHTML("beforeend", '<span class="chip-progress"><i></i></span>');
      const bar = $(".chip-progress", chip);
      if (item.progress >= 1) bar.classList.add("indeterminate");
      else $("i", bar).style.width = `${Math.round((item.progress || 0) * 100)}%`;
    }
    box.append(chip);
  }
}

$("#attachments").addEventListener("click", async (event) => {
  const button = event.target.closest(".chip-x");
  if (!button) return;
  if (button.dataset.kind === "error") {
    state.pending = state.pending.filter((item) => item.id !== button.dataset.id);
    renderAttachments();
    return;
  }
  if (!state.activeId) return;
  const name = button.dataset.name;
  try {
    const data = await api(`/api/conversations/${state.activeId}/documents?filename=${encodeURIComponent(name)}`, {
      method: "DELETE",
    });
    state.docs = data.documents;
    renderAttachments();
    toast(`Removed ${name} from this thread.`);
  } catch (error) {
    if (error.status !== 401) toast(error.message, "error");
  }
});

function uploadFile(file, conversationId, onProgress) {
  return new Promise((resolve, reject) => {
    const request = new XMLHttpRequest();
    request.open("POST", "/api/upload");
    request.setRequestHeader("Authorization", `Bearer ${state.token}`);
    request.upload.onprogress = (event) => {
      if (event.lengthComputable) onProgress(event.loaded / event.total);
    };
    request.onload = () => {
      let data = null;
      try { data = JSON.parse(request.responseText); } catch { data = null; }
      if (request.status >= 200 && request.status < 300) return resolve(data);
      if (request.status === 401) handleUnauthorized();
      reject(new ApiError(errorDetail(data) || `Upload failed (${request.status}).`, request.status));
    };
    request.onerror = () => reject(new ApiError("Upload failed. Check your connection."));
    const form = new FormData();
    form.append("file", file);
    if (conversationId) form.append("conversation_id", conversationId);
    request.send(form);
  });
}

function enqueueUpload(file) {
  const item = { id: uid(), name: file.name, kind: "uploading", progress: 0, meta: "Uploading" };
  state.pending.push(item);
  renderAttachments();
  const epoch = state.epoch;

  state.uploadChain = state.uploadChain.then(async () => {
    if (epoch !== state.epoch) return;
    try {
      const data = await uploadFile(file, state.activeId, (progress) => {
        item.progress = progress;
        item.meta = progress >= 1 ? "Reading file" : `${Math.round(progress * 100)}%`;
        renderAttachments();
      });
      if (epoch !== state.epoch) {
        toast(`${file.name} was added to the thread you left.`);
        return;
      }
      state.pending = state.pending.filter((entry) => entry !== item);
      if (!state.activeId) {
        state.activeId = data.conversation.id;
        store.set(KEYS.last, state.activeId);
        setTitle(data.conversation.title);
      }
      state.docs = data.documents;
      upsertConversation(data.conversation);
      renderAttachments();
      (data.warnings || []).forEach((warning) => toast(warning, "info", 9000));
      if (data.document.ocr_used) toast(`${file.name}: text was recognised with OCR. Check numbers carefully.`, "info", 7000);
    } catch (error) {
      if (epoch !== state.epoch || error.status === 401) return;
      item.kind = "error";
      item.meta = error.message;
      renderAttachments();
      toast(`${file.name}: ${error.message}`, "error", 9000);
    }
  });
}

function handleFiles(fileList) {
  const allowed = state.config.allowed_extensions || ALLOWED_FALLBACK;
  const maxMb = state.config.max_upload_mb || 25;
  for (const file of Array.from(fileList)) {
    if (!allowed.includes(extensionOf(file.name))) {
      toast(`${file.name}: unsupported type. Use ${allowed.join(", ")}.`, "error", 7000);
      continue;
    }
    if (file.size > maxMb * 1024 * 1024) {
      toast(`${file.name} is larger than ${maxMb} MB.`, "error", 7000);
      continue;
    }
    if (file.size === 0) {
      toast(`${file.name} is empty.`, "error");
      continue;
    }
    enqueueUpload(file);
  }
}

/* ------------------------------------------------------------------ composer */

const inputEl = $("#input");

function autosize() {
  inputEl.style.height = "auto";
  inputEl.style.height = `${Math.min(inputEl.scrollHeight, 220)}px`;
}

function updateComposerUi() {
  const streaming = !!state.streaming;
  $("#send-btn").hidden = streaming;
  $("#stop-btn").hidden = !streaming;
  $("#send-btn").disabled = !inputEl.value.trim();
  updateJump();
}

function setWebSearch(on) {
  state.webSearch = on;
  $("#search-toggle").setAttribute("aria-pressed", String(on));
}

const SUGGESTIONS = {
  chat: {},
  summarize: { text: "Summarize the key points of this document, with page references.", attach: true },
  figures: { text: "List every date, amount and name mentioned, with page numbers.", attach: true },
  verify: { text: "Does the document support this claim: ", attach: true },
  web: { web: true },
  voice: { voice: true },
};

function applySuggestion(key) {
  const suggestion = SUGGESTIONS[key];
  if (!suggestion) return;
  if (suggestion.voice) {
    inputEl.focus();
    startListening();
    return;
  }
  if (suggestion.web) setWebSearch(true);
  if (suggestion.text) inputEl.value = suggestion.text;
  autosize();
  updateComposerUi();
  inputEl.focus();
  inputEl.setSelectionRange(inputEl.value.length, inputEl.value.length);
  if (suggestion.attach && !state.docs.length && !state.pending.length) $("#file-input").click();
}

/* ------------------------------------------------------------------ voice
   Input: the browser's SpeechRecognition (dictation into the composer).
   Output: speechSynthesis reads an answer aloud in short chunks.
   Both run entirely in the browser, so the server and its CSP are untouched. */

const SpeechRecognitionApi = window.SpeechRecognition || window.webkitSpeechRecognition || null;
const synth = window.speechSynthesis || null;
const DEFAULT_PLACEHOLDER = inputEl.placeholder;
const DEVANAGARI = /[ऀ-ॿ]/;

const voice = {
  canListen: !!SpeechRecognitionApi,
  canSpeak: !!(synth && window.SpeechSynthesisUtterance),
  prefs: { lang: "en-US", voiceURI: "auto", rate: 1, autoRead: false, autoSend: false },
  rec: null,
  listening: false,
  wanted: false,
  cancel: false,
  heard: false,
  loop: false,
  error: "",
  base: "",
  startedAt: 0,
  pendingSend: false,
  speaking: null,
};

const VOICE_ERRORS = {
  "not-allowed": "Microphone access is blocked. Allow the microphone for this site in your browser settings, then try again.",
  "service-not-allowed": "Microphone access is blocked. Allow the microphone for this site in your browser settings, then try again.",
  "audio-capture": "No microphone was found. Connect one and try again.",
  network: "The browser's speech service could not be reached. Check your connection, or try Chrome or Edge.",
  "language-not-supported": "This browser cannot recognise the selected language. Choose another in voice settings.",
  "no-speech": "Nothing was heard. Press the mic and try again.",
};

function loadVoicePrefs() {
  let saved = {};
  try { saved = JSON.parse(store.get(KEYS.voice) || "{}") || {}; } catch { saved = {}; }
  const langs = Array.from($("#voice-lang").options, (option) => option.value);
  const browser = navigator.language || "en-US";
  const fallback = langs.includes(browser) ? browser : langs.find((code) => code.slice(0, 2) === browser.slice(0, 2)) || "en-US";
  voice.prefs = {
    lang: langs.includes(saved.lang) ? saved.lang : fallback,
    voiceURI: typeof saved.voiceURI === "string" ? saved.voiceURI : "auto",
    rate: Math.min(1.6, Math.max(0.7, Number(saved.rate) || 1)),
    autoRead: saved.autoRead === true,
    autoSend: saved.autoSend === true,
  };
}

function saveVoicePrefs() {
  store.set(KEYS.voice, JSON.stringify(voice.prefs));
}

function langLabel() {
  const option = Array.from($("#voice-lang").options).find((item) => item.value === voice.prefs.lang);
  return option ? option.textContent : voice.prefs.lang;
}

function syncVoiceUi() {
  const { prefs } = voice;
  $("#voice-lang").value = prefs.lang;
  $("#voice-rate").value = String(prefs.rate);
  $("#voice-rate-out").textContent = `${prefs.rate.toFixed(1)}x`;
  $("#voice-autoread").checked = prefs.autoRead;
  $("#voice-autosend").checked = prefs.autoSend;
  const button = $("#autoread-btn");
  button.setAttribute("aria-pressed", String(prefs.autoRead));
  button.dataset.tip = `Read answers aloud: ${prefs.autoRead ? "on" : "off"}`;
  $("use", button).setAttribute("href", prefs.autoRead ? "#i-volume" : "#i-volume-off");
  $("#mic-btn").setAttribute("aria-disabled", String(!voice.canListen));
}

function populateVoices() {
  if (!voice.canSpeak) return;
  const select = $("#voice-voice");
  const voices = synth.getVoices();
  const primary = voice.prefs.lang.slice(0, 2).toLowerCase();
  const rank = (item) => (item.lang.toLowerCase().startsWith(primary) ? 0 : 1);
  const sorted = voices.slice().sort((a, b) => rank(a) - rank(b) || a.lang.localeCompare(b.lang) || a.name.localeCompare(b.name));
  select.innerHTML = "";
  select.append(new Option("Automatic", "auto"));
  for (const item of sorted) select.append(new Option(`${item.name} (${item.lang})`, item.voiceURI));
  select.value = voices.some((item) => item.voiceURI === voice.prefs.voiceURI) ? voice.prefs.voiceURI : "auto";
}

function pickVoice(lang) {
  if (!voice.canSpeak) return null;
  const voices = synth.getVoices();
  if (!voices.length) return null;
  const norm = (code) => code.replace("_", "-").toLowerCase();
  const primary = lang.slice(0, 2).toLowerCase();
  const chosen = voices.find((item) => item.voiceURI === voice.prefs.voiceURI);
  if (chosen && norm(chosen.lang).startsWith(primary)) return chosen;
  return voices.find((item) => norm(item.lang) === norm(lang)) || voices.find((item) => norm(item.lang).startsWith(primary)) || null;
}

/* ---- speaking */

function speakableText(prose) {
  const clone = prose.cloneNode(true);
  $$(".cite", clone).forEach((node) => node.remove());
  $$(".code", clone).forEach((node) => node.replaceWith(document.createTextNode(" Code block omitted. ")));
  $$(".table-wrap", clone).forEach((node) => node.replaceWith(document.createTextNode(" Table omitted. ")));
  $$("p, li, h1, h2, h3, h4, h5, h6, blockquote, tr", clone).forEach((node) => node.append("\n"));
  return clone.textContent
    .split(/\n+/)
    .map((line) => line.replace(/\s+/g, " ").trim())
    .filter(Boolean)
    .map((line) => (/[.!?:;,।…)"'”]$/.test(line) ? line : `${line}.`))
    .join("\n");
}

function chunkText(text, max = 200) {
  const chunks = [];
  let current = "";
  const flush = () => {
    const piece = current.trim();
    if (piece) chunks.push(piece);
    current = "";
  };
  for (const line of text.split(/\n+/)) {
    const pieces = line.match(/[^.!?।]+(?:[.!?।]+|$)\s*/g) || [];
    for (let piece of pieces) {
      while (piece.length > max) {
        let cut = piece.lastIndexOf(" ", max);
        if (cut < max / 2) cut = max;
        flush();
        chunks.push(piece.slice(0, cut).trim());
        piece = piece.slice(cut);
      }
      if (current.length + piece.length > max) flush();
      current += piece;
    }
    flush();
  }
  return chunks.filter(Boolean);
}

function syncSpeakButtons() {
  $$('[data-action="speak"]').forEach((button) => {
    const active = !!voice.speaking && voice.speaking.exchange === button.closest(".exchange");
    button.dataset.active = String(active);
    button.setAttribute("aria-pressed", String(active));
    button.setAttribute("aria-label", active ? "Stop reading aloud" : "Read this answer aloud");
    $("span", button).textContent = active ? "Stop" : "Listen";
    $("use", button).setAttribute("href", active ? "#i-stop" : "#i-volume");
  });
  $("#speaking").hidden = !voice.speaking;
}

function speakChunks(chunks, { exchange = null, onDone = null } = {}) {
  if (!voice.canSpeak || !chunks.length) return;
  stopSpeaking();
  const job = { exchange, chunks, index: 0, cancelled: false, onDone, current: null };
  voice.speaking = job;
  syncSpeakButtons();
  speakNext(job);
}

function speakNext(job) {
  if (job.cancelled) return;
  if (job.index >= job.chunks.length) {
    if (voice.speaking === job) voice.speaking = null;
    syncSpeakButtons();
    if (job.onDone) job.onDone();
    return;
  }
  const piece = job.chunks[job.index];
  job.index += 1;
  const utterance = new window.SpeechSynthesisUtterance(piece);
  const lang = DEVANAGARI.test(piece) ? "hi-IN" : voice.prefs.lang === "hi-IN" ? "en-IN" : voice.prefs.lang;
  utterance.lang = lang;
  const chosen = pickVoice(lang);
  if (chosen) utterance.voice = chosen;
  utterance.rate = voice.prefs.rate;
  utterance.onend = () => speakNext(job);
  utterance.onerror = (event) => {
    if (job.cancelled || event.error === "canceled" || event.error === "interrupted") return;
    if (voice.speaking === job) voice.speaking = null;
    job.cancelled = true;
    syncSpeakButtons();
    toast("Reading aloud stopped. Your browser could not play this voice.", "error", 6000);
  };
  job.current = utterance; // keep a reference so the utterance is not collected before it ends
  synth.speak(utterance);
}

function speakExchange(exchange, options = {}) {
  const prose = $(".prose", exchange);
  if (!prose) return;
  const text = speakableText(prose);
  if (!text) return;
  speakChunks(chunkText(text), { exchange, ...options });
}

function stopSpeaking() {
  const job = voice.speaking;
  if (job) {
    job.cancelled = true;
    voice.speaking = null;
  }
  if (voice.canSpeak && (job || synth.speaking || synth.pending)) synth.cancel();
  syncSpeakButtons();
}

function onAnswerComplete(exchange, viaVoice) {
  if (!voice.prefs.autoRead || !voice.canSpeak) return;
  speakExchange(exchange, {
    onDone: () => {
      const again = viaVoice && voice.prefs.autoSend && voice.canListen;
      if (again && root.dataset.state === "app" && !state.streaming && exchange.isConnected) startListening({ loop: true });
    },
  });
}

/* ---- listening */

function setListenLevel(level) {
  $("#listen").dataset.level = level;
}

function setListeningUi(on) {
  $("#listen").hidden = !on;
  $("#composer").classList.toggle("is-listening", on);
  const mic = $("#mic-btn");
  mic.setAttribute("aria-pressed", String(on));
  const label = on ? "Stop listening" : "Speak your question";
  mic.setAttribute("aria-label", label);
  mic.dataset.tip = label;
  inputEl.placeholder = on ? "Speak now" : DEFAULT_PLACEHOLDER;
  if (on) {
    $("#listen-text").textContent = voice.prefs.autoSend ? `Listening in ${langLabel()}. Pause to send.` : `Listening in ${langLabel()}`;
    setListenLevel("idle");
  }
}

function beginRecognition() {
  const rec = new SpeechRecognitionApi();
  rec.lang = voice.prefs.lang;
  rec.interimResults = true;
  rec.continuous = !voice.prefs.autoSend;
  rec.maxAlternatives = 1;
  const current = inputEl.value;
  voice.base = current && !/\s$/.test(current) ? `${current} ` : current;
  voice.startedAt = Date.now();
  voice.rec = rec;
  voice.listening = true;
  rec.onresult = (event) => {
    let finalText = "";
    let interim = "";
    for (let index = 0; index < event.results.length; index += 1) {
      const result = event.results[index];
      if (result.isFinal) finalText += result[0].transcript;
      else interim += result[0].transcript;
    }
    voice.heard = true;
    inputEl.value = voice.base + finalText + interim;
    autosize();
    updateComposerUi();
  };
  rec.onspeechstart = () => setListenLevel("active");
  rec.onspeechend = () => setListenLevel("idle");
  rec.onerror = (event) => {
    voice.error = event.error || "error";
  };
  rec.onend = () => handleRecognitionEnd(rec);
  try {
    rec.start();
  } catch {
    voice.error = "error";
    handleRecognitionEnd(rec);
  }
}

function handleRecognitionEnd(rec) {
  if (rec !== voice.rec) return;
  voice.rec = null;
  const quick = Date.now() - voice.startedAt < 900;
  if (voice.wanted && !voice.error && rec.continuous && !quick) {
    beginRecognition(); // browsers end long dictation on their own; keep going until the user stops
    return;
  }
  voice.listening = false;
  voice.wanted = false;
  setListeningUi(false);
  const error = voice.error;
  if (voice.cancel || error === "aborted") return;
  if (error) {
    toast(VOICE_ERRORS[error] || "Voice input stopped unexpectedly. Try again.", error === "no-speech" ? "info" : "error", 7000);
    return;
  }
  if (voice.prefs.autoSend && voice.heard && inputEl.value.trim() && !state.streaming) {
    voice.pendingSend = true;
    sendMessage();
    voice.pendingSend = false; // sendMessage consumes the flag synchronously; clear it if it bailed out early
  }
  updateComposerUi();
}

function startListening({ loop = false } = {}) {
  if (!voice.canListen) {
    toast("Voice input is not available in this browser. Use Chrome, Edge or Safari.", "error", 7000);
    return;
  }
  if (voice.listening) return;
  if (state.streaming) {
    toast("Wait for the answer to finish, or press Stop.");
    return;
  }
  stopSpeaking();
  voice.wanted = true;
  voice.cancel = false;
  voice.loop = loop;
  voice.heard = false;
  voice.error = "";
  setListeningUi(true);
  beginRecognition();
}

function stopListening({ cancel = false } = {}) {
  voice.wanted = false;
  voice.cancel = cancel;
  const rec = voice.rec;
  if (!rec) {
    if (voice.listening) {
      voice.listening = false;
      setListeningUi(false);
    }
    return;
  }
  try {
    if (cancel) rec.abort();
    else rec.stop();
  } catch { /* already stopped */ }
}

function stopVoice() {
  stopListening({ cancel: true });
  stopSpeaking();
}

function setVoicePop(open) {
  $("#voice-pop").hidden = !open;
  $("#voice-settings-btn").setAttribute("aria-expanded", String(open));
  if (open) {
    populateVoices();
    syncVoiceUi();
    $("#voice-lang").focus();
  }
}

function initVoice() {
  loadVoicePrefs();
  if (!voice.canSpeak) {
    $("#autoread-btn").hidden = true;
    ["#voice-voice", "#voice-rate"].forEach((selector) => { $(selector).closest(".field").hidden = true; });
    $("#voice-autoread").closest(".switch-row").hidden = true;
    $("#voice-test").hidden = true;
  } else {
    populateVoices();
    if (typeof synth.addEventListener === "function") synth.addEventListener("voiceschanged", populateVoices);
    else synth.onvoiceschanged = populateVoices;
  }
  if (!voice.canListen) {
    $("#voice-autosend").closest(".switch-row").hidden = true;
    $("#voice-note").textContent = "Voice input is not available in this browser. Chrome, Edge and Safari support it. Answers can still be read aloud.";
  }
  syncVoiceUi();

  $("#mic-btn").addEventListener("click", () => (voice.listening ? stopListening() : startListening()));
  $("#listen-stop").addEventListener("click", () => stopListening());
  $("#speaking-stop").addEventListener("click", stopSpeaking);
  $("#voice-settings-btn").addEventListener("click", () => setVoicePop($("#voice-pop").hidden));
  $("#voice-pop-close").addEventListener("click", () => {
    setVoicePop(false);
    $("#voice-settings-btn").focus();
  });
  $("#autoread-btn").addEventListener("click", () => {
    voice.prefs.autoRead = !voice.prefs.autoRead;
    saveVoicePrefs();
    syncVoiceUi();
  });
  $("#voice-lang").addEventListener("change", (event) => {
    voice.prefs.lang = event.target.value;
    saveVoicePrefs();
    populateVoices();
  });
  $("#voice-voice").addEventListener("change", (event) => {
    voice.prefs.voiceURI = event.target.value;
    saveVoicePrefs();
  });
  $("#voice-rate").addEventListener("input", (event) => {
    voice.prefs.rate = Number(event.target.value) || 1;
    $("#voice-rate-out").textContent = `${voice.prefs.rate.toFixed(1)}x`;
    saveVoicePrefs();
  });
  $("#voice-autoread").addEventListener("change", (event) => {
    voice.prefs.autoRead = event.target.checked;
    saveVoicePrefs();
    syncVoiceUi();
  });
  $("#voice-autosend").addEventListener("change", (event) => {
    voice.prefs.autoSend = event.target.checked;
    saveVoicePrefs();
  });
  $("#voice-test").addEventListener("click", () => {
    if (voice.speaking) stopSpeaking();
    else speakChunks(["This is how your answers will sound.", "Change the voice or the speed to suit you."]);
  });
  inputEl.addEventListener("input", () => {
    if (voice.listening) stopListening({ cancel: true }); // typing takes over from dictation
  });
  document.addEventListener("click", (event) => {
    const pop = $("#voice-pop");
    if (pop.hidden) return;
    if (pop.contains(event.target) || event.target.closest("#voice-settings-btn")) return;
    setVoicePop(false);
  });
  window.addEventListener("pagehide", stopVoice);
}

/* ------------------------------------------------------------------ dialogs */

const renameDialog = $("#rename-dialog");
const deleteDialog = $("#delete-dialog");
let renameTarget = null;
let deleteTarget = null;

function openRename(id) {
  const conversation = state.conversations.find((c) => c.id === id);
  if (!conversation) return;
  renameTarget = id;
  $("#rename-input").value = conversation.title;
  $("#rename-error").hidden = true;
  renameDialog.showModal();
  $("#rename-input").select();
}

function openDelete(id) {
  const conversation = state.conversations.find((c) => c.id === id);
  if (!conversation) return;
  deleteTarget = id;
  $("#delete-text").textContent = `"${conversation.title}" and its uploaded documents will be removed permanently.`;
  deleteDialog.showModal();
}

[renameDialog, deleteDialog].forEach((dialog) => {
  dialog.addEventListener("click", (event) => {
    if (event.target === dialog || event.target.closest("[data-close]")) dialog.close();
  });
});

$("#rename-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const title = $("#rename-input").value.trim();
  const error = $("#rename-error");
  if (!title) {
    error.textContent = "Enter a title.";
    error.hidden = false;
    return;
  }
  try {
    const data = await api(`/api/conversations/${renameTarget}`, { method: "PATCH", body: { title } });
    const existing = state.conversations.find((c) => c.id === renameTarget);
    if (existing) existing.title = data.conversation.title;
    if (renameTarget === state.activeId) setTitle(data.conversation.title);
    renderHistory();
    renameDialog.close();
  } catch (failure) {
    error.textContent = failure.message;
    error.hidden = false;
  }
});

$("#delete-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const id = deleteTarget;
  try {
    await api(`/api/conversations/${id}`, { method: "DELETE" });
    deleteDialog.close();
    state.conversations = state.conversations.filter((c) => c.id !== id);
    if (id === state.activeId) newThread({ focus: false });
    else renderHistory();
    toast("Thread deleted.");
  } catch (failure) {
    deleteDialog.close();
    if (failure.status !== 401) toast(failure.message, "error");
  }
});

/* ------------------------------------------------------------------ event wiring */

function bindEvents() {
  // auth
  $$(".tab").forEach((tab) => tab.addEventListener("click", () => setAuthMode(tab.dataset.mode)));
  $("#auth-form").addEventListener("submit", submitAuth);
  $("#pw-toggle").addEventListener("click", (event) => {
    const field = $("#auth-password");
    const reveal = field.type === "password";
    field.type = reveal ? "text" : "password";
    const button = event.currentTarget;
    button.setAttribute("aria-pressed", String(reveal));
    button.setAttribute("aria-label", reveal ? "Hide password" : "Show password");
    $("use", button).setAttribute("href", reveal ? "#i-eye-off" : "#i-eye");
  });
  $("#google-btn").addEventListener("click", () => {
    if (state.config.google_enabled === false) {
      showAuthError("Google sign-in is not set up on this server. Add GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET to .env.");
      return;
    }
    window.location.href = "/api/auth/google";
  });

  // theme
  $$("[data-theme-choice]").forEach((button) =>
    button.addEventListener("click", () => {
      store.set(KEYS.theme, button.dataset.themeChoice);
      applyTheme(button.dataset.themeChoice);
    })
  );

  // sidebar
  $("#sidebar-collapse").addEventListener("click", () => {
    toggleSidebar();
    $("#sidebar-open").focus();
  });
  $("#sidebar-open").addEventListener("click", toggleSidebar);
  $("#scrim").addEventListener("click", closeMobileNav);
  $("#new-thread").addEventListener("click", () => newThread());
  $("#logout").addEventListener("click", logout);

  let searchTimer = 0;
  $("#history-search").addEventListener("input", (event) => {
    state.search = event.target.value;
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => loadConversations(), 250);
  });

  $("#history").addEventListener("click", (event) => {
    const button = event.target.closest("button[data-action]");
    const item = event.target.closest(".hist-item");
    if (!button || !item) return;
    const id = item.dataset.id;
    if (button.dataset.action === "open") openConversation(id);
    else if (button.dataset.action === "rename") openRename(id);
    else if (button.dataset.action === "delete") openDelete(id);
  });

  $("#thread-title").addEventListener("click", () => state.activeId && openRename(state.activeId));

  // composer
  inputEl.addEventListener("input", () => {
    autosize();
    updateComposerUi();
  });
  inputEl.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
      event.preventDefault();
      sendMessage();
    }
  });
  inputEl.addEventListener("paste", (event) => {
    const files = Array.from(event.clipboardData?.files || []);
    if (files.length) {
      event.preventDefault();
      handleFiles(files);
    }
  });
  $("#composer").addEventListener("submit", (event) => {
    event.preventDefault();
    sendMessage();
  });
  $("#stop-btn").addEventListener("click", abortStreaming);
  $("#attach-btn").addEventListener("click", () => $("#file-input").click());
  $("#file-input").addEventListener("change", (event) => {
    handleFiles(event.target.files);
    event.target.value = "";
  });
  $("#search-toggle").addEventListener("click", () => setWebSearch(!state.webSearch));
  $("#jump-btn").addEventListener("click", () => scrollToBottom(true));
  $$("[data-suggest]").forEach((button) => button.addEventListener("click", () => applySuggestion(button.dataset.suggest)));
  $("#welcome").addEventListener("click", (event) => {
    const target = event.target.closest("[data-open]");
    if (target) openConversation(target.dataset.open);
  });
  $("#dropzone").addEventListener("click", () => $("#file-input").click());

  // drag and drop
  const drop = $("#drop");
  let depth = 0;
  const hasFiles = (event) => Array.from(event.dataTransfer?.types || []).includes("Files");
  window.addEventListener("dragenter", (event) => {
    if (!hasFiles(event)) return;
    event.preventDefault();
    if (root.dataset.state !== "app") return;
    depth += 1;
    drop.hidden = false;
    root.dataset.dragging = "1";
  });
  window.addEventListener("dragover", (event) => {
    if (!hasFiles(event)) return;
    event.preventDefault();
    event.dataTransfer.dropEffect = "copy";
  });
  window.addEventListener("dragleave", (event) => {
    if (!hasFiles(event)) return;
    depth = Math.max(0, depth - 1);
    if (depth === 0) {
      drop.hidden = true;
      delete root.dataset.dragging;
    }
  });
  window.addEventListener("drop", (event) => {
    if (!hasFiles(event)) return;
    event.preventDefault();
    depth = 0;
    drop.hidden = true;
    delete root.dataset.dragging;
    if (root.dataset.state === "app") handleFiles(event.dataTransfer.files);
  });

  // keyboard
  document.addEventListener("keydown", (event) => {
    if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k" && root.dataset.state === "app") {
      event.preventDefault();
      if (sidebarHidden()) toggleSidebar();
      $("#history-search").focus();
    } else if (event.key === "Escape") {
      if (!$("#voice-pop").hidden) {
        setVoicePop(false);
        $("#voice-settings-btn").focus();
      } else if (voice.listening) {
        stopListening({ cancel: true });
      } else if (voice.speaking) {
        stopSpeaking();
      } else {
        closeMobileNav();
      }
    }
  });
}

/* ------------------------------------------------------------------ init */

async function init() {
  applyTheme(themePreference());
  bindEvents();
  initVoice();
  setAuthMode("login");
  syncSidebarInert();
  updateComposerUi();
  setupMarkdown();

  const params = new URLSearchParams(window.location.hash.slice(1));
  const hashToken = params.get("token");
  const hashError = params.get("auth_error");
  if (params.has("token") || params.has("auth_error")) {
    history.replaceState(null, "", window.location.pathname + window.location.search);
  }
  if (hashToken) {
    state.token = hashToken;
    store.set(KEYS.token, hashToken);
  }

  try {
    state.config = await api("/api/config", { auth: false });
  } catch {
    state.config = {};
  }

  if (hashError) return showAuth(hashError);
  if (!state.token) return showAuth();

  try {
    const data = await api("/api/auth/me");
    state.user = data.user;
    await enterApp();
  } catch (error) {
    if (error.status !== 401) showAuth(error.message);
  }
}

init();
