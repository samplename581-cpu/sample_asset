const API_BASE = (window.API_BASE_URL || "") + "/api/v1";

let loadedTickets = [];
let nextCursor = null;
let isLoading = false;
let currentTicketId = null;
let currentAssist = null;
let masters = { categories: [], priorities: [], handlingTypes: [], teams: [], statuses: [] };
let replyAuto = { source: null, text: "" };
let memoAuto = { subject: "", text: "" };
let lastCreatedId = null;
let knownIds = null;
const newIds = new Set();

const ticketList         = document.getElementById("ticketList");
const btnLoadMore        = document.getElementById("btnLoadMore");
const filterInput        = document.getElementById("filterKeyword");
const filterCategory     = document.getElementById("filterCategory");
const filterPriority     = document.getElementById("filterPriority");
const filterTeam         = document.getElementById("filterTeam");
const sortSelect         = document.getElementById("sortOrder");
const countTiles         = document.getElementById("countTiles");
const metricsText        = document.getElementById("metricsText");
const providerBadge      = document.getElementById("providerBadge");
const sheetPending       = document.getElementById("sheetPending");
const noSelection        = document.getElementById("noSelection");
const ticketDetail       = document.getElementById("ticketDetail");
const detailId           = document.getElementById("detailId");
const detailStatus       = document.getElementById("detailStatus");
const detailDeadline     = document.getElementById("detailDeadline");
const mailSubject        = document.getElementById("mailSubject");
const mailFrom           = document.getElementById("mailFrom");
const mailBody           = document.getElementById("mailBody");
const mailAttach         = document.getElementById("mailAttach");
const mailThread         = document.getElementById("mailThread");
const followupBox        = document.getElementById("followupBox");
const followupText       = document.getElementById("followupText");
const followupLink       = document.getElementById("followupLink");
const btnAddFollowup     = document.getElementById("btnAddFollowup");
const missingBox         = document.getElementById("missingBox");
const missingList        = document.getElementById("missingList");
const orderSection       = document.getElementById("orderSection");
const orderBody          = document.getElementById("orderBody");
const judgeForm          = document.getElementById("judgeForm");
const jNotes             = document.getElementById("jNotes");
const ruleNotes          = document.getElementById("ruleNotes");
const similarSummary     = document.getElementById("similarSummary");
const similarBody        = document.getElementById("similarBody");
const chkCustomer        = document.getElementById("chkCustomer");
const replyType          = document.getElementById("replyType");
const faqCandidates      = document.getElementById("faqCandidates");
const replyText          = document.getElementById("replyText");
const composerSource     = document.getElementById("composerSource");
const btnHandoffDraft    = document.getElementById("btnHandoffDraft");
const btnDraft           = document.getElementById("btnDraft");
const btnToInternal      = document.getElementById("btnToInternal");
const draftInfo          = document.getElementById("draftInfo");
const citationList       = document.getElementById("citationList");
const draftMeta          = document.getElementById("draftMeta");
const chkInternal        = document.getElementById("chkInternal");
const internalTeam       = document.getElementById("internalTeam");
const memoSubject        = document.getElementById("handoffMemoSubject");
const memoText           = document.getElementById("handoffMemoText");
const confirmSummary     = document.getElementById("confirmSummary");
const btnConfirmAll      = document.getElementById("btnConfirmAll");
const confirmDone        = document.getElementById("confirmDone");
const responseLog        = document.getElementById("responseLog");
const errorBox           = document.getElementById("errorBox");
const loadingSpinner     = document.getElementById("loadingSpinner");
const inquiryForm        = document.getElementById("inquiryForm");
const formInquiry        = document.getElementById("formInquiry");
const inquiryTypes       = document.getElementById("inquiryTypes");
const inquiryDone        = document.getElementById("inquiryDone");
const doneTicketId       = document.getElementById("doneTicketId");
const btnOpenCreated     = document.getElementById("btnOpenCreated");
const btnNewInquiry      = document.getElementById("btnNewInquiry");
const btnSubmitInq       = document.getElementById("btnSubmitInquiry");
const statusCheckboxes   = document.querySelectorAll("input[name='statusFilter']");
const btnToggleFilter    = document.getElementById("btnToggleFilter");
const filterPanel        = document.getElementById("filterPanel");
const judgeSummary       = document.getElementById("judgeSummary");
const btnToggleJudge     = document.getElementById("btnToggleJudge");
const judgeDetail        = document.getElementById("judgeDetail");
const orderSummary       = document.getElementById("orderSummary");
const internalSection    = document.getElementById("internalSection");
const logSummary         = document.getElementById("logSummary");

const HANDOFF = "専門部署へ引き継ぎ";
const DESK = "窓口担当";
const PRIORITY_RANK = { "高": 0, "中": 1, "低": 2 };

function showError(msg) {
  errorBox.textContent = "エラー: " + msg;
  errorBox.classList.remove("hidden");
  errorBox.scrollIntoView({ behavior: "smooth", block: "nearest" });
}
function clearError() { errorBox.classList.add("hidden"); }
function showLoading() { loadingSpinner.classList.remove("hidden"); }
function hideLoading() { loadingSpinner.classList.add("hidden"); }

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text != null) node.textContent = text;
  return node;
}

async function apiFetch(path, options = {}) {
  const res = await fetch(API_BASE + path, {
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    const err = new Error(body.detail || `HTTP ${res.status}`);
    err.status = res.status;
    throw err;
  }
  return res.json();
}

function formatDuration(ms) {
  const totalMin = Math.max(0, Math.floor(ms / 60000));
  const d = Math.floor(totalMin / 1440);
  const h = Math.floor((totalMin % 1440) / 60);
  const m = totalMin % 60;
  if (d > 0) return `${d}日${h}時間`;
  if (h === 0) return `${m}分`;
  return `${h}時間${m}分`;
}

function formatJST(isoStr) {
  if (!isoStr) return "—";
  const parts = new Intl.DateTimeFormat("ja-JP", {
    timeZone: "Asia/Tokyo", month: "2-digit", day: "2-digit",
    hour: "2-digit", minute: "2-digit", hour12: false, weekday: "short",
  }).formatToParts(new Date(isoStr));
  const get = (t) => parts.find(p => p.type === t)?.value ?? "";
  return `${get("month")}/${get("day")}（${get("weekday")}）${get("hour")}:${get("minute")}`;
}

function formatJSTFull(isoStr) {
  const d = new Date(isoStr);
  const f = new Intl.DateTimeFormat("ja-JP", {
    timeZone: "Asia/Tokyo", year: "numeric", month: "2-digit", day: "2-digit",
    hour: "2-digit", minute: "2-digit", hour12: false,
  });
  return f.format(d);
}

function isTodayJST(isoStr) {
  const fmt = (d) => new Intl.DateTimeFormat("ja-JP", { timeZone: "Asia/Tokyo" }).format(d);
  return fmt(new Date(isoStr)) === fmt(new Date());
}

function isDone(t) { return t.deadline_status === "responded" || t.deadline_status === "closed"; }

function remainingLabel(t) {
  if (t.deadline_status === "closed") return "完了";
  if (t.deadline_status === "responded") return "返信済み";
  const diff = new Date(t.due_at) - Date.now();
  const day = 24 * 3600 * 1000;
  if (diff >= 0) return diff >= day ? `あと${Math.floor(diff / day)}日` : `あと${formatDuration(diff)}`;
  return -diff >= day ? "期限を過ぎています" : `${formatDuration(-diff)}過ぎています`;
}

async function loadProvider() {
  const label = { mock: "Mock", watsonx: "watsonx.ai", openai_compatible: "OpenAI互換", local: "ローカル" };
  try {
    const p = await apiFetch("/health/providers");
    const llm = p.llm.provider;
    providerBadge.textContent = `AI: ${label[llm] || llm}`;
    providerBadge.title = `LLM: ${p.llm.model || "—"}`;
    providerBadge.className = "badge " + (llm === "mock" ? "badge-mock" : llm === "watsonx" ? "badge-watsonx" : "badge-other");
  } catch (_) {
    providerBadge.textContent = "接続先を取得できません";
  }
}

async function loadMasters() {
  const get = async (name, key) => {
    try { return (await apiFetch("/masters/" + name)).items.map(i => i[key]); }
    catch (_) { return []; }
  };
  const [categories, priorities, handlingTypes, teams, statuses, types] = await Promise.all([
    get("categories", "category_name"), get("priorities", "priority_name"),
    get("handling-types", "handling_type_name"), get("support-teams", "team_name"),
    get("statuses", "status_name"), apiFetch("/masters/inquiry-types").then(d => d.items).catch(() => []),
  ]);
  masters = { categories, priorities, handlingTypes, teams, statuses };
  categories.forEach(v => filterCategory.appendChild(new Option(v, v)));
  [...priorities, "未判定"].forEach(v => filterPriority.appendChild(new Option(v, v)));
  [...teams, "未設定"].forEach(v => filterTeam.appendChild(new Option(v, v)));
  teams.filter(v => v !== DESK).forEach(v => internalTeam.appendChild(new Option(v, v)));
  renderInquiryTypes(types);
}

let quickFilter = null;

const QUICK_FILTERS = {
  未対応: t => t.status === "未対応",
  対応中: t => t.status === "対応中",
  期限超過: t => t.status !== "完了" && t.deadline_status === "overdue",
  期限間近: t => t.status !== "完了" && t.deadline_status === "warning",
  本日受付: t => isTodayJST(t.created_at),
};

function renderCounts() {
  countTiles.textContent = "";
  const tiles = [
    { label: "未対応" },
    { label: "対応中" },
    { label: "期限超過", cls: "tile-danger" },
    { label: "期限間近", cls: "tile-warn" },
    { label: "本日受付" },
  ];
  tiles.forEach(tile => {
    const value = loadedTickets.filter(QUICK_FILTERS[tile.label]).length;
    const active = quickFilter === tile.label;
    const b = el("button", "count-tile " + (tile.cls || "") + (active ? " active" : ""));
    b.type = "button";
    b.setAttribute("aria-pressed", active ? "true" : "false");
    b.title = active ? "もう一度押すと元に戻します" : `${tile.label}の件だけを表示`;
    b.appendChild(el("span", "tile-value", String(value)));
    b.appendChild(el("span", "tile-label", tile.label));
    b.addEventListener("click", () => {
      quickFilter = active ? null : tile.label;
      renderCounts();
      renderTicketList();
    });
    countTiles.appendChild(b);
  });
}

async function loadSheetStatus() {
  try {
    const st = await apiFetch("/sheet/status");
    sheetPending.textContent = `管理シート反映待ち ${st.pending}件`;
    sheetPending.classList.toggle("hidden", st.pending === 0);
  } catch (_) {}
}

async function loadMetrics() {
  loadSheetStatus();
  try {
    const m = await apiFetch("/metrics/response-time");
    const fmtMin = (min) => (min == null ? "—" : formatDuration(min * 60000));
    const pct = (r) => (r == null ? "—" : Math.round(r * 100) + "%");
    metricsText.textContent =
      `初回返信まで 平均 ${fmtMin(m.frt_avg_minutes)}（${m.responded}件）／ 1営業日以内 ${pct(m.sl_rate)}` +
      (m.draft_edited_rate != null ? ` ／ 下書きの修正率 ${pct(m.draft_edited_rate)}` : "");
    metricsText.title = "導入前：初回返信まで約12時間、1営業日以内の返信は約60%";
  } catch (_) {
    metricsText.textContent = "集計を取得できません";
  }
}

function effectivePriority(t) { return t.priority || t.suggested_priority || null; }

function ticketMatchesFilter(t) {
  if (quickFilter) {
    if (!QUICK_FILTERS[quickFilter](t)) return false;
  } else {
    const statuses = new Set([...statusCheckboxes].filter(cb => cb.checked).map(cb => cb.value));
    if (statuses.size > 0 && !statuses.has(t.status)) return false;
  }
  if (filterCategory.value && (t.category || t.suggested_category) !== filterCategory.value) return false;
  if (filterPriority.value) {
    const p = effectivePriority(t) || "未判定";
    if (p !== filterPriority.value) return false;
  }
  if (filterTeam.value && (t.assigned_team || "未設定") !== filterTeam.value) return false;
  const kw = filterInput.value.trim().toLowerCase();
  if (kw) {
    const hay = [t.ticket_id, t.title, t.description, t.customer_name, t.order_number, t.product_name]
      .filter(Boolean).join(" ").toLowerCase();
    if (!hay.includes(kw)) return false;
  }
  return true;
}

function sortedTickets() {
  const byId = (a, b) => (a.ticket_id < b.ticket_id ? -1 : a.ticket_id > b.ticket_id ? 1 : 0);
  const done = (t) => (isDone(t) ? 1 : 0);
  const due = (t) => new Date(t.due_at).getTime();
  const created = (t) => new Date(t.created_at).getTime();
  const rank = (t) => PRIORITY_RANK[effectivePriority(t)] ?? 1.5;
  const sorters = {
    deadline: (a, b) => done(a) - done(b) || due(a) - due(b) || byId(a, b),
    priority: (a, b) => done(a) - done(b) || rank(a) - rank(b) || due(a) - due(b) || byId(a, b),
    oldest: (a, b) => created(a) - created(b) || byId(a, b),
    newest: (a, b) => created(b) - created(a) || byId(a, b),
  };
  return [...loadedTickets].sort(sorters[sortSelect.value] || sorters.deadline);
}

function renderTicketList() {
  ticketList.textContent = "";
  const tickets = sortedTickets().filter(ticketMatchesFilter);
  if (tickets.length === 0) {
    ticketList.appendChild(el("li", "placeholder", "該当する問い合わせはありません"));
    return;
  }
  tickets.forEach(t => {
    const li = el("li", "ticket-item lane-" + t.deadline_status);
    li.dataset.id = t.ticket_id;
    if (t.ticket_id === currentTicketId) li.classList.add("active");
    const title = el("div", "t-title");
    if (!isDone(t) && effectivePriority(t) === "高") title.appendChild(el("span", "urgent-chip", "急ぎ"));
    if (newIds.has(t.ticket_id)) title.appendChild(el("span", "new-chip", "新着"));
    if (t.awaiting_reply_since) title.appendChild(el("span", "followup-chip", "追加連絡"));
    title.appendChild(document.createTextNode(t.title));
    li.appendChild(title);
    const meta = el("div", "t-meta");
    meta.appendChild(el("span", "t-id", `${t.ticket_id} ・ ${formatJST(t.created_at)}`));
    meta.appendChild(el("span", "t-remain t-remain-" + t.deadline_status, remainingLabel(t)));
    li.appendChild(meta);
    li.addEventListener("click", () => selectTicket(t.ticket_id));
    ticketList.appendChild(li);
  });
}

async function loadTickets(reset = false) {
  if (isLoading) return;
  isLoading = true;
  btnLoadMore.disabled = true;
  if (reset) { loadedTickets = []; nextCursor = null; }
  const params = new URLSearchParams({ limit: "200" });
  if (nextCursor) params.set("cursor", nextCursor);
  try {
    const data = await apiFetch("/tickets?" + params.toString());
    loadedTickets = loadedTickets.concat(data.items);
    nextCursor = data.next_cursor;
    rememberIds();
    renderCounts();
    renderTicketList();
    btnLoadMore.disabled = !nextCursor;
    loadMetrics();
  } catch (e) {
    showError("問い合わせ一覧の取得に失敗しました: " + e.message);
  } finally {
    isLoading = false;
  }
}

function rememberIds() {
  if (!knownIds) knownIds = new Set();
  loadedTickets.forEach(t => knownIds.add(t.ticket_id));
}

async function refreshTickets() {
  if (isLoading) return false;
  isLoading = true;
  try {
    const limit = Math.min(500, Math.max(200, loadedTickets.length));
    const data = await apiFetch("/tickets?" + new URLSearchParams({ limit: String(limit) }).toString());
    if (knownIds) data.items.forEach(t => { if (!knownIds.has(t.ticket_id)) newIds.add(t.ticket_id); });
    loadedTickets = data.items;
    nextCursor = data.next_cursor;
    btnLoadMore.disabled = !nextCursor;
    rememberIds();
    const scroller = ticketList.closest(".pane-left") || ticketList;
    const top = scroller.scrollTop;
    const listTop = ticketList.scrollTop;
    renderCounts();
    renderTicketList();
    const cur = currentTicket();
    if (cur && !ticketDetail.classList.contains("hidden") && String((cur.customer_messages || []).length) !== mailThread.dataset.count) {
      renderThread(cur);
      detailDeadline.textContent = "";
      if (cur.awaiting_reply_since) detailDeadline.appendChild(el("span", "followup-chip", "追加連絡あり"));
      detailDeadline.appendChild(el("span", "detail-remain t-remain-" + cur.deadline_status, isDone(cur) ? remainingLabel(cur) : `返信の期限 ${formatJST(cur.due_at)} ・ ${remainingLabel(cur)}`));
    }
    scroller.scrollTop = top;
    ticketList.scrollTop = listTop;
    loadMetrics();
    return true;
  } catch (_) {
    return false;
  } finally {
    isLoading = false;
  }
}

function upsertLoaded(ticket) {
  const idx = loadedTickets.findIndex(t => t.ticket_id === ticket.ticket_id);
  if (idx === -1) loadedTickets.push(ticket); else loadedTickets[idx] = ticket;
  renderCounts();
  renderTicketList();
  loadMetrics();
}

function currentTicket() {
  return loadedTickets.find(t => t.ticket_id === currentTicketId) || null;
}

async function selectTicket(ticketId) {
  clearError();
  newIds.delete(ticketId);
  currentTicketId = ticketId;
  currentAssist = null;
  inquiryForm.classList.add("hidden");
  noSelection.classList.add("hidden");
  ticketDetail.classList.remove("hidden");
  confirmDone.classList.add("hidden");
  draftInfo.classList.add("hidden");
  judgeDetail.classList.add("hidden");
  btnToggleJudge.textContent = "変更する";
  ticketList.querySelectorAll("li").forEach(li => li.classList.toggle("active", li.dataset.id === ticketId));

  let ticket = currentTicket();
  try {
    ticket = await apiFetch("/tickets/" + encodeURIComponent(ticketId));
    upsertLoaded(ticket);
  } catch (e) {
    if (!ticket) { showError("問い合わせの取得に失敗しました: " + e.message); return; }
  }
  renderDetail(ticket);
  loadFollowupLink(ticketId);
  renderJudgeForm(ticket, null);
  resetComposers();

  try {
    const assist = await apiFetch(`/tickets/${encodeURIComponent(ticketId)}/assist`);
    if (currentTicketId !== ticketId) return;
    currentAssist = assist;
    renderAssist(ticket, assist);
    await prepareDrafts(true);
  } catch (e) {
    showError("候補を取得できませんでした: " + e.message);
  }
  updateSummary();
}

function renderDetail(t) {
  detailId.textContent = t.ticket_id;
  detailStatus.textContent = t.status;
  detailDeadline.textContent = "";
  if (t.awaiting_reply_since) detailDeadline.appendChild(el("span", "followup-chip", "追加連絡あり"));
  const text = isDone(t)
    ? remainingLabel(t)
    : `返信の期限 ${formatJST(t.due_at)} ・ ${remainingLabel(t)}`;
  detailDeadline.appendChild(el("span", "detail-remain t-remain-" + t.deadline_status, text));
  renderMail(t);
  renderLog(t);
}

function renderMail(t) {
  mailSubject.textContent = `【お問い合わせ】${t.ticket_id} ${t.inquiry_type || ""}`.trim();
  mailFrom.textContent = `問い合わせフォーム（自動送信）　${formatJSTFull(t.created_at)}`;
  mailBody.textContent = [
    "お問い合わせフォームから、新しいお問い合わせがありました。",
    "",
    `受付番号：${t.ticket_id}`,
    `受付日時：${formatJSTFull(t.created_at)}`,
    `お名前：${t.customer_name}`,
    `メールアドレス：${t.customer_email || "（記入なし）"}`,
    `注文番号：${t.order_number || "（記入なし）"}`,
    `商品名：${t.product_name || "（記入なし）"}`,
    `お問い合わせの種類：${t.inquiry_type || "（記入なし）"}`,
    "",
    "お問い合わせ内容：",
    t.description,
  ].join("\n");
  mailAttach.textContent = t.has_attachment ? "📎 写真が添付されています" : "";
  mailAttach.classList.toggle("hidden", !t.has_attachment);
  renderThread(t);
  followupText.value = "";
  followupBox.open = false;
}

function renderThread(t) {
  mailThread.textContent = "";
  mailThread.dataset.count = String((t.customer_messages || []).length);
  (t.customer_messages || []).forEach(m => {
    const box = el("div", "mail-followup");
    const via = m.channel ? `（${m.channel}）` : "";
    box.appendChild(el("div", "mail-followup-head", `お客様からの追加連絡${via}　${formatJSTFull(m.received_at)}`));
    box.appendChild(el("pre", "mail-body", m.body));
    mailThread.appendChild(box);
  });
}

async function loadFollowupLink(ticketId) {
  followupLink.removeAttribute("href");
  try {
    const { url } = await apiFetch(`/tickets/${encodeURIComponent(ticketId)}/followup-link`);
    if (currentTicketId === ticketId) followupLink.href = url;
  } catch (_) {}
}

const JUDGE_FIELDS = [
  { key: "category", label: "カテゴリ", options: () => masters.categories },
  { key: "priority", label: "緊急度", options: () => masters.priorities },
  { key: "handling_type", label: "対応区分", options: () => masters.handlingTypes },
  { key: "assigned_team", label: "担当", options: () => masters.teams },
  { key: "faq_id", label: "FAQ番号", options: () => Array.from({ length: 15 }, (_, i) => `FAQ-${String(i + 1).padStart(2, "0")}`) },
  { key: "status", label: "ステータス", options: () => masters.statuses },
];

function judgeSelect(key) { return document.getElementById("j_" + key); }
function judgeValue(key) { const s = judgeSelect(key); return s ? s.value : ""; }

function renderJudgeForm(t, suggestion) {
  judgeForm.textContent = "";
  JUDGE_FIELDS.forEach(f => {
    const wrap = el("div", "judge-field");
    const label = el("label", null, f.label);
    label.htmlFor = "j_" + f.key;
    const select = el("select");
    select.id = "j_" + f.key;
    select.dataset.key = f.key;
    if (f.key !== "status") select.appendChild(new Option("（未判定）", ""));
    f.options().forEach(v => select.appendChild(new Option(v, v)));
    const s = suggestion && suggestion[f.key];
    select.value = t[f.key] || (s ? s.value : "");
    wrap.appendChild(label);
    wrap.appendChild(select);
    if (s && !t[f.key]) {
      const note = el("span", "suggest-note", `候補 ${Math.round(s.confidence * 100)}%（${s.source}）`);
      wrap.appendChild(note);
    }
    select.addEventListener("change", () => { markChanged(select); onJudgeChange(f.key); });
    markChanged(select);
    judgeForm.appendChild(wrap);
  });
  if (suggestion) {
    const st = judgeSelect("status");
    if (t.status === "未対応") {
      st.value = judgeValue("handling_type") === HANDOFF || !judgeValue("handling_type") ? "対応中" : "完了";
      markChanged(st);
    }
  }
  jNotes.value = t.notes || "";
  renderJudgeSummary();
}

function renderJudgeSummary() {
  const v = (k) => judgeValue(k);
  const parts = [
    v("category") || "カテゴリ未判定",
    v("priority") ? `緊急度 ${v("priority")}` : "緊急度 未判定",
    v("handling_type") === HANDOFF ? `${v("assigned_team") || "専門部署"}へ引き継ぎ` : (v("handling_type") || "対応区分 未判定"),
  ];
  if (v("faq_id")) parts.push(v("faq_id"));
  parts.push(v("status"));
  judgeSummary.textContent = parts.join(" ／ ");
  judgeSummary.classList.toggle("unsaved", Object.keys(judgeChanges()).length > 0);
  judgeSummary.title = judgeSummary.classList.contains("unsaved") ? "候補が入っています（確定するまで保存されません）" : "";
}

function markChanged(select) {
  const t = currentTicket();
  if (!t) return;
  select.classList.toggle("changed", (t[select.dataset.key] || "") !== select.value);
}

async function onJudgeChange(key) {
  renderJudgeSummary();
  if (["handling_type", "assigned_team", "priority", "category"].includes(key)) await prepareDrafts(false);
  updateInternalVisibility();
  updateSummary();
}

function renderAssist(t, a) {
  renderJudgeForm(t, a.suggestion);
  missingList.textContent = "";
  a.missing_information.forEach(m => missingList.appendChild(el("li", null, m)));
  missingBox.classList.toggle("hidden", a.missing_information.length === 0);
  ruleNotes.textContent = "";
  a.rule_notes.forEach(n => ruleNotes.appendChild(el("li", null, n.reason)));
  similarSummary.textContent = a.similar_cases.length
    ? `過去の似た問い合わせ（${a.basis_rows}件）`
    : "過去の似た問い合わせはありません";
  similarBody.textContent = "";
  a.similar_cases.forEach(c => {
    const tr = el("tr");
    [c.text, `${c.count}件`, c.category, c.priority, c.handling_type, c.faq_id || "—", c.notes.join(" / ")]
      .forEach(v => tr.appendChild(el("td", null, v || "—")));
    similarBody.appendChild(tr);
  });
  renderOrder(a);
  renderFaqChips(a.faq_candidates);
}

function orderTable(o) {
  const table = el("table", "order-table");
  [
    ["注文番号", o.order_number], ["注文日", o.ordered_on], ["お名前", o.customer_name],
    ["商品", `${o.product_name || "—"}（品番 ${o.product_code || "—"}／色 ${o.color || "—"}／数量 ${o.quantity ?? "—"}）`],
    ["注文経路", o.channel], ["配送状況", o.shipping_status], ["配送予定日", o.delivery_date],
    ["組み立て設置", o.assembly], ["履歴", (o.history || []).join(" → ")],
  ].forEach(([k, v]) => {
    const tr = el("tr");
    tr.appendChild(el("th", null, k));
    const td = el("td", null, v || "—");
    if (k === "配送状況") td.className = "ship-" + (v || "");
    tr.appendChild(td);
    table.appendChild(tr);
  });
  return table;
}

function renderOrder(a) {
  orderBody.textContent = "";
  const o = a.order || (a.order_candidates.length === 1 ? a.order_candidates[0] : null);
  orderSummary.textContent = o
    ? `注文情報　${o.order_number}　${o.shipping_status || ""}　配送予定日 ${o.delivery_date || "—"}${a.order ? "" : "（お名前が一致する注文）"}`
    : "注文情報";
  if (a.order) {
    orderBody.appendChild(orderTable(a.order));
  } else if (a.order_candidates.length) {
    orderBody.appendChild(el("p", "meta-text", "注文番号の記入がないため、お名前が一致する注文を表示しています。"));
    a.order_candidates.forEach(o => orderBody.appendChild(orderTable(o)));
  }
  orderSection.classList.toggle("hidden", !a.order && a.order_candidates.length === 0);
}

function renderFaqChips(items) {
  faqCandidates.textContent = "";
  items.forEach(f => {
    const chip = el("button", "faq-chip", `${f.faq_id} ${f.title}`);
    chip.type = "button";
    chip.title = f.answer || "";
    chip.disabled = !f.reply_text;
    chip.addEventListener("click", () => {
      setReply(f.reply_text, "FAQひな形", "回答", true);
      const fq = judgeSelect("faq_id");
      if (fq && !fq.value) { fq.value = f.faq_id; markChanged(fq); }
    });
    faqCandidates.appendChild(chip);
  });
}

function resetComposers() {
  replyAuto = { source: null, text: "" };
  memoAuto = { subject: "", text: "" };
  replyText.value = "";
  replyType.value = "回答";
  chkCustomer.checked = false;
  composerSource.textContent = "";
  memoSubject.value = "";
  memoText.value = "";
  chkInternal.checked = false;
  citationList.textContent = "";
}

function setReply(text, source, type, confirmReplace) {
  if (confirmReplace && replyText.value.trim() && replyText.value !== replyAuto.text) {
    if (!confirm("返信欄の文章を置き換えます。よろしいですか？")) return;
  }
  replyAuto = { source, text };
  replyText.value = text;
  replyType.value = type;
  composerSource.textContent = source ? `下書き：${source}` : "";
  chkCustomer.checked = !!text.trim();
  updateSummary();
}

function judgeQuery() {
  const p = new URLSearchParams();
  ["priority", "assigned_team", "category"].forEach(k => { const v = judgeValue(k); if (v) p.set(k, v); });
  return p.toString();
}

async function prepareDrafts(initial) {
  const t = currentTicket();
  if (!t || !currentAssist) return;
  const handoff = judgeValue("handling_type") === HANDOFF;
  const team = judgeValue("assigned_team");
  const q = judgeQuery();

  const replyUntouched = replyText.value === replyAuto.text;
  if (!t.first_response_at && replyUntouched) {
    if (handoff) {
      try {
        const d = await apiFetch(`/tickets/${encodeURIComponent(t.ticket_id)}/handoff-draft?${q}`);
        setReply(d.draft_text, "一次返信ひな形", "一次返信", false);
      } catch (_) {}
    } else {
      const faq = currentAssist.faq_candidates[0];
      if (faq && faq.reply_text) setReply(faq.reply_text, "FAQひな形", "回答", false);
      else if (initial) setReply("", null, "回答", false);
    }
  }

  const memoUntouched = memoText.value === memoAuto.text && memoSubject.value === memoAuto.subject;
  if (team && team !== DESK) internalTeam.value = team;
  if (memoUntouched && (handoff || !initial)) {
    try {
      const m = await apiFetch(`/tickets/${encodeURIComponent(t.ticket_id)}/handoff-memo?${q}&team=${encodeURIComponent(internalTeam.value)}`);
      memoAuto = { subject: m.subject, text: m.body };
      memoSubject.value = m.subject;
      memoText.value = m.body;
    } catch (_) {}
  }
  if (initial || memoUntouched) chkInternal.checked = handoff && !(t.internal_messages || []).length;
  updateInternalVisibility();
  updateSummary();
}

function updateInternalVisibility() {
  const show = chkInternal.checked || judgeValue("handling_type") === HANDOFF;
  internalSection.classList.toggle("hidden", !show);
}

function judgeChanges() {
  const t = currentTicket();
  const body = {};
  if (!t) return body;
  JUDGE_FIELDS.forEach(f => {
    const v = judgeValue(f.key);
    if (v !== (t[f.key] || "")) body[f.key] = v || null;
  });
  if (body.status === null) delete body.status;
  if (jNotes.value.trim() !== (t.notes || "")) body.notes = jNotes.value.trim() || null;
  return body;
}

function updateSummary() {
  const parts = [];
  if (Object.keys(judgeChanges()).length) parts.push("判定を保存");
  if (chkCustomer.checked && replyText.value.trim()) parts.push(`お客様へ${replyType.value}`);
  if (chkInternal.checked && memoText.value.trim()) parts.push(`${internalTeam.value}へ連絡`);
  confirmSummary.textContent = parts.length ? parts.join(" ＋ ") : "変更はありません";
  btnConfirmAll.disabled = parts.length === 0;
}

btnConfirmAll.addEventListener("click", async () => {
  const t = currentTicket();
  if (!t) return;
  const changes = judgeChanges();
  const sendCustomer = chkCustomer.checked && replyText.value.trim();
  const sendInternal = chkInternal.checked && memoText.value.trim();
  if (!confirm(`次の内容で確定します。\n\n${confirmSummary.textContent}\n\n内容を確認しましたか？`)) return;
  clearError();
  btnConfirmAll.disabled = true;
  showLoading();
  const done = [];
  try {
    let latest = t;
    if (Object.keys(changes).length) {
      latest = await apiFetch("/tickets/" + encodeURIComponent(t.ticket_id), {
        method: "PATCH",
        body: JSON.stringify({ version: t.version, ...changes }),
      });
      done.push("判定を保存しました（管理シートにも反映）");
    }
    let recordedFirst = false;
    if (sendCustomer) {
      const body = replyText.value.trim();
      const res = await apiFetch(`/tickets/${encodeURIComponent(t.ticket_id)}/reply`, {
        method: "POST",
        body: JSON.stringify({
          body,
          subject: `【受付番号 ${t.ticket_id}】お問い合わせへのご返信`,
          response_type: replyType.value,
          draft_source: replyAuto.source || "手入力",
          edited: replyAuto.source ? body !== replyAuto.text.trim() : null,
        }),
      });
      latest = res.ticket;
      recordedFirst = res.first_response_recorded;
      done.push(res.delivery === "smtp" ? "お客様へ送信しました" : "お客様への返信を記録しました");
    }
    if (sendInternal) {
      const res = await apiFetch(`/tickets/${encodeURIComponent(t.ticket_id)}/internal-message`, {
        method: "POST",
        body: JSON.stringify({ to_team: internalTeam.value, subject: memoSubject.value.trim() || "引き継ぎ", body: memoText.value.trim() }),
      });
      latest = res.ticket;
      done.push(res.delivery === "smtp" ? `${internalTeam.value}へ送信しました` : `${internalTeam.value}への連絡を記録しました`);
    }
    if (recordedFirst) done.push("初回返信の時刻を記録しました");
    upsertLoaded(latest);
    renderDetail(latest);
    renderJudgeForm(latest, null);
    chkCustomer.checked = false;
    chkInternal.checked = false;
    updateInternalVisibility();
    confirmDone.textContent = "✓ " + done.join("／");
    confirmDone.classList.remove("hidden");
  } catch (e) {
    if (e.status === 409) {
      showError("ほかの人が先にこの問い合わせを更新しました。最新の内容を読み込み直します。");
      selectTicket(t.ticket_id);
    } else {
      showError("確定できませんでした: " + e.message + (done.length ? `（完了済み：${done.join("／")}）` : ""));
      try { const fresh = await apiFetch("/tickets/" + encodeURIComponent(t.ticket_id)); upsertLoaded(fresh); renderDetail(fresh); } catch (_) {}
    }
  } finally {
    hideLoading();
    updateSummary();
  }
});

btnHandoffDraft.addEventListener("click", async () => {
  if (!currentTicketId) return;
  try {
    const d = await apiFetch(`/tickets/${encodeURIComponent(currentTicketId)}/handoff-draft?${judgeQuery()}`);
    setReply(d.draft_text, "一次返信ひな形", "一次返信", true);
  } catch (e) {
    showError("一次返信のひな形を作れませんでした: " + e.message);
  }
});

btnDraft.addEventListener("click", async () => {
  if (!currentTicketId) return;
  clearError();
  showLoading();
  btnDraft.disabled = true;
  try {
    const data = await apiFetch("/answers/draft", {
      method: "POST",
      body: JSON.stringify({ ticket_id: currentTicketId, top_k: 5 }),
    });
    setReply(data.draft_answer || "", "AI回答案", "回答", true);
    citationList.textContent = "";
    (data.citations || []).forEach(c => {
      const li = el("li");
      li.appendChild(el("span", "citation-id", c.citation_id));
      li.appendChild(el("span", "s-title", c.title));
      li.appendChild(el("div", "s-snippet", c.snippet));
      citationList.appendChild(li);
    });
    if (!citationList.children.length) citationList.appendChild(el("li", null, "参照元なし"));
    const missing = (data.missing_information || []).join(" / ");
    draftMeta.textContent = `AI: ${data.metadata?.provider || "—"}` + (missing ? ` ／ 確認が必要：${missing}` : "");
    draftInfo.classList.remove("hidden");
  } catch (e) {
    showError("AI の回答案を作れませんでした: " + e.message);
  } finally {
    hideLoading();
    btnDraft.disabled = false;
  }
});

btnToInternal.addEventListener("click", () => {
  const text = replyText.value.trim();
  if (!text) return;
  const t = currentTicket();
  memoText.value = `${memoText.value.trim()}\n\n■お客様への返信案（${replyType.value}）：\n${text}`.trim();
  if (!memoSubject.value && t) memoSubject.value = `【共有】${t.ticket_id} お客様への返信案`;
  chkInternal.checked = true;
  updateInternalVisibility();
  updateSummary();
  memoText.scrollIntoView({ behavior: "smooth", block: "center" });
});

[replyText, memoText, memoSubject, jNotes].forEach(x => x.addEventListener("input", updateSummary));
replyText.addEventListener("input", () => {
  if (replyText.value.trim() && !chkCustomer.checked && replyText.value !== replyAuto.text) {
    chkCustomer.checked = true;
    updateSummary();
  }
});
[chkCustomer, chkInternal, replyType].forEach(x => x.addEventListener("change", () => { updateInternalVisibility(); updateSummary(); }));
internalTeam.addEventListener("change", async () => {
  const t = currentTicket();
  if (!t) return;
  if (memoText.value === memoAuto.text && memoSubject.value === memoAuto.subject) {
    try {
      const m = await apiFetch(`/tickets/${encodeURIComponent(t.ticket_id)}/handoff-memo?${judgeQuery()}&team=${encodeURIComponent(internalTeam.value)}`);
      memoAuto = { subject: m.subject, text: m.body };
      memoSubject.value = m.subject;
      memoText.value = m.body;
    } catch (_) {}
  }
  updateSummary();
});

function renderLog(t) {
  responseLog.textContent = "";
  const items = [];
  (t.responses || []).forEach(r => {
    const extra = r.draft_source ? `（${r.draft_source}${r.edited === true ? "・修正あり" : r.edited === false ? "・修正なし" : ""}）` : "";
    items.push({ at: r.sent_at, text: `お客様へ ${r.response_type}${extra}` });
  });
  (t.internal_messages || []).forEach(m => items.push({ at: m.sent_at, text: `${m.to_team}へ連絡「${m.subject}」` }));
  if (t.first_response_at && !(t.responses || []).length) {
    items.push({ at: t.first_response_at, text: `お客様へ ${t.first_response_type || "返信"}` });
  }
  items.sort((a, b) => new Date(a.at) - new Date(b.at));
  logSummary.textContent = `対応の記録（${items.length}件）`;
  if (!items.length) { responseLog.appendChild(el("li", "meta-text", "まだ対応の記録はありません")); return; }
  items.forEach(i => responseLog.appendChild(el("li", null, `${formatJST(i.at)}　${i.text}`)));
}

const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;
const ORDER_RE = /^[A-Z0-9-]{1,40}$/;

function renderInquiryTypes(items) {
  inquiryTypes.textContent = "";
  items.forEach(item => {
    const label = el("label");
    const radio = el("input");
    radio.type = "radio";
    radio.name = "inquiryType";
    radio.value = item.inquiry_type_name;
    label.appendChild(radio);
    label.appendChild(document.createTextNode(item.inquiry_type_name));
    inquiryTypes.appendChild(label);
  });
}

function checkField(field) {
  let ok = true;
  const type = field.dataset.type;
  if (type === "radio") {
    ok = !!field.querySelector("input:checked");
  } else {
    const v = field.querySelector("input,textarea").value.trim();
    if (type === "order") ok = v === "" || ORDER_RE.test(v);
    else ok = v.length > 0 && (type !== "email" || EMAIL_RE.test(v));
  }
  field.classList.toggle("invalid", !ok);
  return ok;
}

btnNewInquiry.addEventListener("click", () => {
  clearError();
  currentTicketId = null;
  ticketList.querySelectorAll("li").forEach(li => li.classList.remove("active"));
  noSelection.classList.add("hidden");
  ticketDetail.classList.add("hidden");
  formInquiry.reset();
  formInquiry.classList.remove("hidden");
  inquiryDone.classList.add("hidden");
  formInquiry.querySelectorAll(".invalid").forEach(f => f.classList.remove("invalid"));
  inquiryForm.classList.remove("hidden");
});

formInquiry.addEventListener("submit", async e => {
  e.preventDefault();
  clearError();
  const fields = [...formInquiry.querySelectorAll(".field[data-req], .field[data-type=order]")];
  const results = fields.map(checkField);
  if (results.includes(false)) {
    fields[results.indexOf(false)].scrollIntoView({ behavior: "smooth", block: "center" });
    return;
  }
  const payload = {
    customer_name: document.getElementById("fName").value.trim(),
    customer_email: document.getElementById("fEmail").value.trim(),
    order_number: document.getElementById("fOrder").value.trim() || null,
    product_name: document.getElementById("fProduct").value.trim() || null,
    inquiry_type: formInquiry.querySelector("input[name=inquiryType]:checked").value,
    description: document.getElementById("fBody").value.trim(),
    has_attachment: document.getElementById("fPhoto").files.length > 0,
  };
  btnSubmitInq.disabled = true;
  try {
    const ticket = await apiFetch("/tickets", { method: "POST", body: JSON.stringify(payload) });
    lastCreatedId = ticket.ticket_id;
    doneTicketId.textContent = ticket.ticket_id;
    formInquiry.classList.add("hidden");
    inquiryDone.classList.remove("hidden");
    loadTickets(true);
  } catch (err) {
    showError("送信に失敗しました: " + err.message);
  } finally {
    btnSubmitInq.disabled = false;
  }
});

btnAddFollowup.addEventListener("click", async () => {
  const t = currentTicket();
  const body = followupText.value.trim();
  if (!t || !body) return;
  clearError();
  btnAddFollowup.disabled = true;
  try {
    const updated = await apiFetch(`/tickets/${encodeURIComponent(t.ticket_id)}/customer-message`, {
      method: "POST",
      body: JSON.stringify({ body }),
    });
    upsertLoaded(updated);
    renderDetail(updated);
    renderJudgeForm(updated, currentAssist && currentAssist.suggestion);
    resetComposers();
    updateInternalVisibility();
    updateSummary();
    replyText.focus();
  } catch (e) {
    showError("追加連絡を保存できませんでした: " + e.message);
  } finally {
    btnAddFollowup.disabled = false;
  }
});

btnToggleJudge.addEventListener("click", () => {
  const open = judgeDetail.classList.toggle("hidden") === false;
  btnToggleJudge.textContent = open ? "閉じる" : "変更する";
});

btnToggleFilter.addEventListener("click", () => {
  filterPanel.classList.toggle("hidden");
});

function updateFilterBadge() {
  const statuses = [...statusCheckboxes].filter(cb => cb.checked).map(cb => cb.value).join(",");
  const n = [filterCategory.value, filterPriority.value, filterTeam.value].filter(Boolean).length
    + (statuses === "未対応,対応中" ? 0 : 1) + (sortSelect.value === "deadline" ? 0 : 1);
  btnToggleFilter.textContent = n ? `絞り込み（${n}）` : "絞り込み";
  btnToggleFilter.classList.toggle("active", n > 0);
}

btnOpenCreated.addEventListener("click", () => { if (lastCreatedId) selectTicket(lastCreatedId); });

[filterCategory, filterPriority, filterTeam, sortSelect].forEach(x => x.addEventListener("change", () => { updateFilterBadge(); renderTicketList(); }));
filterInput.addEventListener("input", renderTicketList);
statusCheckboxes.forEach(cb => cb.addEventListener("change", () => { quickFilter = null; renderCounts(); updateFilterBadge(); renderTicketList(); }));
btnLoadMore.addEventListener("click", () => loadTickets(false));

setInterval(async () => {
  if (await refreshTickets()) return;
  const now = Date.now();
  loadedTickets.forEach(t => {
    if (isDone(t)) return;
    const left = new Date(t.due_at).getTime() - now;
    t.deadline_status = left < 0 ? "overdue" : left <= 2 * 3600 * 1000 ? "warning" : "ok";
  });
  if (loadedTickets.length) { renderCounts(); renderTicketList(); }
  loadSheetStatus();
}, 60000);

const HELP = {
  list: ["一覧と絞り込み",
    "問い合わせは、返信の期限が近い順に並んでいます。期限は、受付の時刻と緊急度（内容）から決まります。\n" +
    "左端の色は、赤が期限超過、黄が期限間近（残り2時間）、緑が期限内です。「候補 高」は、まだ判定していない件に出す緊急度の候補です。\n" +
    "上の件数の「未対応」「対応中」を押すと、その件だけになります。「絞り込み」では、カテゴリ・緊急度・担当と並び順を変えられます。"],
  judge: ["判定",
    "カテゴリ・緊急度・対応区分・担当などの候補が入っています。候補は、過去4か月の管理シートで内容が似ている問い合わせの判定と、分類基準表、注文情報（配送状況・配送予定日）から出しています。\n" +
    "紫の文字は、まだ保存されていない候補です。直したいときは「変更する」を押してください。理由と過去の似た問い合わせも見られます。"],
  reply: ["お客様への返信",
    "返信の下書きが入っています。専門部署へ引き継ぐ件は「担当部署から○日までにご連絡します」という一次返信、FAQ で答えられる件は FAQ の回答文です。\n" +
    "上の FAQ の札を押すと、その FAQ の文面に入れ替わります。「その他」からは AI の回答案も作れます。文面は自由に直せます。チェックを外すと返信しません。\n" +
    "お客様から2通目以降のメールが届いたら、受信メールの下の「追加連絡を貼り付ける」に本文を貼ってください。"],
  internal: ["専門部署への連絡",
    "配送センターや修理の担当へ送る引き継ぎの文面です。緊急度・期限・注文情報・お客様への連絡状況が入っています。\n" +
    "専門部署へ引き継ぐ件のときに表示されます。連絡した記録は、管理シートの「専門部署へ連絡」の列にも残ります。"],
  confirm: ["確認して確定",
    "ここに書かれていること（判定の保存・お客様への返信・専門部署への連絡）を、まとめて行います。押す前に、上の内容を確認してください。\n" +
    "お客様への最初の返信の時刻は自動で記録され、左下の「初回返信まで」の集計に入ります。AI が自動で送ることはありません。\n" +
    "確定した内容は管理シート（Excel）にも自動で入ります。Excel で書き換えた値は上書きしません。Excel を開いている間は右上に「反映待ち」と出て、閉じると入ります。"],
};

const SUPPORT_KEY = "helpdesk.support";
const settingsBtn = document.getElementById("settingsBtn");
const settingsDlg = document.getElementById("settingsDlg");
const settingsClose = document.getElementById("settingsClose");
const supportToggle = document.getElementById("supportToggle");
const supportGuide = document.getElementById("supportGuide");
const helpPop = document.getElementById("helpPop");

function applySupport(on) {
  document.body.classList.toggle("support-on", on);
  supportToggle.checked = on;
  supportGuide.hidden = !on;
  if (!on) hideHelp();
}

function showHelp(btn) {
  const open = document.querySelector('[data-help][aria-expanded="true"]');
  if (open) open.setAttribute("aria-expanded", "false");
  if (open === btn) { helpPop.hidden = true; return; }
  const entry = HELP[btn.dataset.help];
  if (!entry) return;
  const [title, body] = entry;
  helpPop.textContent = "";
  helpPop.appendChild(el("b", null, title));
  body.split("\n").forEach(para => helpPop.appendChild(el("p", null, para)));
  helpPop.hidden = false;
  btn.setAttribute("aria-expanded", "true");
  placeNear(helpPop, btn);
}

function hideHelp() {
  helpPop.hidden = true;
  document.querySelector('[data-help][aria-expanded="true"]')?.setAttribute("aria-expanded", "false");
}

function placeNear(pop, btn) {
  const r = btn.getBoundingClientRect();
  const w = pop.offsetWidth;
  const h = pop.offsetHeight;
  let left = Math.min(Math.max(8, r.left + r.width / 2 - w / 2), window.innerWidth - w - 8);
  let top = r.bottom + 6;
  if (top + h > window.innerHeight - 8) top = Math.max(8, r.top - h - 6);
  pop.style.left = `${left}px`;
  pop.style.top = `${top}px`;
}

document.addEventListener("click", e => {
  const btn = e.target.closest("[data-help]");
  if (btn) { e.preventDefault(); e.stopPropagation(); showHelp(btn); return; }
  if (!e.target.closest("#helpPop")) hideHelp();
}, true);
document.addEventListener("keydown", e => { if (e.key === "Escape") hideHelp(); });
window.addEventListener("resize", hideHelp);
document.getElementById("detailPane").addEventListener("scroll", hideHelp);

settingsBtn.addEventListener("click", () => settingsDlg.showModal());
settingsClose.addEventListener("click", () => settingsDlg.close());
settingsDlg.addEventListener("click", e => { if (e.target === settingsDlg) settingsDlg.close(); });
supportToggle.addEventListener("change", () => {
  localStorage.setItem(SUPPORT_KEY, supportToggle.checked ? "on" : "off");
  applySupport(supportToggle.checked);
});
applySupport(localStorage.getItem(SUPPORT_KEY) !== "off");

async function initialize() {
  loadProvider();
  await loadMasters();
  await loadTickets(true);
}

document.addEventListener("DOMContentLoaded", initialize, { once: true });
