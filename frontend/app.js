/**
 * 問い合わせ対応 Helpdesk – 依存なしの Vanilla JS フロントエンド
 *
 * 方針
 * - AI・過去事例・ルールが出すのは「案」。確定（保存）と送信は担当者がボタンで行う（ゲート G3）。
 * - DOM への書き込みは textContent / createElement だけを使う（XSS 対策）。
 * - API の base URL は window.API_BASE_URL で上書きできる（既定は同じオリジン）。
 */

const API_BASE = (window.API_BASE_URL || "") + "/api/v1";

// ── State ──────────────────────────────────────────────────────────────────
let loadedTickets = [];
let nextCursor = null;
let isLoading = false;
let currentTicketId = null;
let currentAssist = null;
let masters = { categories: [], priorities: [], handlingTypes: [], teams: [], statuses: [] };
/** 返信欄に入れた下書き（送信時に「人が書き換えたか」を判定する） */
let composerDraft = { source: null, text: "" };
let lastCreatedId = null;

// ── DOM refs ───────────────────────────────────────────────────────────────
const ticketList        = document.getElementById("ticketList");
const btnLoadMore       = document.getElementById("btnLoadMore");
const filterInput       = document.getElementById("filterKeyword");
const filterCategory    = document.getElementById("filterCategory");
const filterPriority    = document.getElementById("filterPriority");
const filterTeam        = document.getElementById("filterTeam");
const sortSelect        = document.getElementById("sortOrder");
const countTiles        = document.getElementById("countTiles");
const metricsText       = document.getElementById("metricsText");
const providerBadge     = document.getElementById("providerBadge");
const noSelection       = document.getElementById("noSelection");
const ticketDetail      = document.getElementById("ticketDetail");
const detailId          = document.getElementById("detailId");
const detailStatus      = document.getElementById("detailStatus");
const detailDeadline    = document.getElementById("detailDeadline");
const detailTitle       = document.getElementById("detailTitle");
const detailMeta        = document.getElementById("detailMeta");
const detailDesc        = document.getElementById("detailDesc");
const missingBox        = document.getElementById("missingBox");
const missingList       = document.getElementById("missingList");
const orderSection      = document.getElementById("orderSection");
const orderBody         = document.getElementById("orderBody");
const judgeForm         = document.getElementById("judgeForm");
const jNotes            = document.getElementById("jNotes");
const btnApplySuggestion = document.getElementById("btnApplySuggestion");
const btnSaveJudge      = document.getElementById("btnSaveJudge");
const judgeSaved        = document.getElementById("judgeSaved");
const ruleNotes         = document.getElementById("ruleNotes");
const similarSummary    = document.getElementById("similarSummary");
const similarBody       = document.getElementById("similarBody");
const faqCandidates     = document.getElementById("faqCandidates");
const btnHandoffDraft   = document.getElementById("btnHandoffDraft");
const btnDraft          = document.getElementById("btnDraft");
const draftInfo         = document.getElementById("draftInfo");
const citationList      = document.getElementById("citationList");
const draftMeta         = document.getElementById("draftMeta");
const composerSource    = document.getElementById("composerSource");
const replyType         = document.getElementById("replyType");
const replyText         = document.getElementById("replyText");
const btnCopyReply      = document.getElementById("btnCopyReply");
const btnSendReply      = document.getElementById("btnSendReply");
const btnRecordOnly     = document.getElementById("btnRecordOnly");
const replyDone         = document.getElementById("replyDone");
const btnHandoffMemo    = document.getElementById("btnHandoffMemo");
const handoffMemoBox    = document.getElementById("handoffMemoBox");
const handoffMemoSubject = document.getElementById("handoffMemoSubject");
const handoffMemoText   = document.getElementById("handoffMemoText");
const btnCopyMemo       = document.getElementById("btnCopyMemo");
const responseLog       = document.getElementById("responseLog");
const errorBox          = document.getElementById("errorBox");
const loadingSpinner    = document.getElementById("loadingSpinner");
const inquiryForm       = document.getElementById("inquiryForm");
const formInquiry       = document.getElementById("formInquiry");
const inquiryTypes      = document.getElementById("inquiryTypes");
const inquiryDone       = document.getElementById("inquiryDone");
const doneTicketId      = document.getElementById("doneTicketId");
const btnOpenCreated    = document.getElementById("btnOpenCreated");
const btnNewInquiry     = document.getElementById("btnNewInquiry");
const btnSubmitInq      = document.getElementById("btnSubmitInquiry");
const statusCheckboxes  = document.querySelectorAll("input[name='statusFilter']");

// ── Utilities ──────────────────────────────────────────────────────────────
function showError(msg) {
  errorBox.textContent = "エラー: " + msg;
  errorBox.classList.remove("hidden");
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

async function copyText(text, button) {
  if (!text) return;
  try {
    await navigator.clipboard.writeText(text);
    if (button) {
      const label = button.textContent;
      button.textContent = "コピーしました";
      setTimeout(() => { button.textContent = label; }, 1500);
    }
  } catch (_) {
    showError("クリップボードへのコピーに失敗しました");
  }
}

// ── 時間の表示 ────────────────────────────────────────────────────────────
const WEEKDAYS = ["日", "月", "火", "水", "木", "金", "土"];

function formatDuration(ms) {
  const totalMin = Math.max(0, Math.floor(ms / 60000));
  const d = Math.floor(totalMin / 1440);
  const h = Math.floor((totalMin % 1440) / 60);
  const m = totalMin % 60;
  if (d > 0) return `${d}日${h}時間`;
  if (h === 0) return `${m}分`;
  return `${h}時間${m}分`;
}

/** ISO 文字列を日本時間の「MM/DD（曜）HH:MM」にする */
function formatJST(isoStr) {
  if (!isoStr) return "—";
  const parts = new Intl.DateTimeFormat("ja-JP", {
    timeZone: "Asia/Tokyo", month: "2-digit", day: "2-digit",
    hour: "2-digit", minute: "2-digit", hour12: false, weekday: "short",
  }).formatToParts(new Date(isoStr));
  const get = (t) => parts.find(p => p.type === t)?.value ?? "";
  return `${get("month")}/${get("day")}（${get("weekday")}）${get("hour")}:${get("minute")}`;
}

function isTodayJST(isoStr) {
  const fmt = (d) => new Intl.DateTimeFormat("ja-JP", { timeZone: "Asia/Tokyo" }).format(d);
  return fmt(new Date(isoStr)) === fmt(new Date());
}

function remainingLabel(t) {
  if (t.deadline_status === "closed") return "完了（返信の記録なし）";
  if (t.deadline_status === "responded") {
    const frt = new Date(t.first_response_at) - new Date(t.created_at);
    return `返信済み（受付から ${formatDuration(frt)}）`;
  }
  const diff = new Date(t.due_at) - Date.now();
  return diff >= 0 ? `残り ${formatDuration(diff)}` : `${formatDuration(-diff)} 超過`;
}

function deadlineBadge(status) {
  switch (status) {
    case "warning":   return { text: "期限間近", className: "dl-badge dl-badge-warning" };
    case "overdue":   return { text: "期限超過", className: "dl-badge dl-badge-overdue" };
    case "responded": return { text: "返信済み", className: "dl-badge dl-badge-responded" };
    case "ok":        return { text: "期限内",   className: "dl-badge dl-badge-ok" };
    case "closed":    return { text: "完了",     className: "dl-badge dl-badge-responded" };
    default:          return null;
  }
}

const PRIORITY_RANK = { "高": 0, "中": 1, "低": 2 };

// ── 接続先 ─────────────────────────────────────────────────────────────────
async function loadProvider() {
  const label = { mock: "Mock", watsonx: "watsonx.ai", openai_compatible: "OpenAI互換", local: "ローカル" };
  try {
    const p = await apiFetch("/health/providers");
    const llm = p.llm.provider;
    providerBadge.textContent = `AI: ${label[llm] || llm}`;
    providerBadge.title = `LLM: ${p.llm.model || "—"}\n埋め込み: ${p.embedding.provider} (${p.embedding.model || "—"})`;
    providerBadge.className = "badge " + (llm === "mock" ? "badge-mock" : llm === "watsonx" ? "badge-watsonx" : "badge-other");
  } catch (_) {
    providerBadge.textContent = "接続先を取得できません";
  }
}

// ── マスター（プルダウンの選択肢） ─────────────────────────────────────────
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
  fillSelect(filterCategory, categories);
  fillSelect(filterPriority, [...priorities, "未判定"]);
  fillSelect(filterTeam, [...teams, "未設定"]);
  renderInquiryTypes(types);
}

function fillSelect(select, values) {
  values.forEach(v => select.appendChild(new Option(v, v)));
}

// ── 件数と集計 ─────────────────────────────────────────────────────────────
function renderCounts() {
  countTiles.textContent = "";
  const open = loadedTickets.filter(t => t.status !== "完了");
  const tiles = [
    { label: "未対応", value: loadedTickets.filter(t => t.status === "未対応").length, status: "未対応" },
    { label: "対応中", value: loadedTickets.filter(t => t.status === "対応中").length, status: "対応中" },
    { label: "期限超過", value: open.filter(t => t.deadline_status === "overdue").length, cls: "tile-danger" },
    { label: "期限間近", value: open.filter(t => t.deadline_status === "warning").length, cls: "tile-warn" },
    { label: "本日受付", value: loadedTickets.filter(t => isTodayJST(t.created_at)).length },
  ];
  tiles.forEach(tile => {
    const b = el("button", "count-tile " + (tile.cls || ""));
    b.type = "button";
    b.appendChild(el("span", "tile-value", String(tile.value)));
    b.appendChild(el("span", "tile-label", tile.label));
    if (tile.status) {
      b.title = `${tile.label}だけを表示`;
      b.addEventListener("click", () => {
        statusCheckboxes.forEach(cb => { cb.checked = cb.value === tile.status; });
        renderTicketList();
      });
    } else {
      b.disabled = true;
    }
    countTiles.appendChild(b);
  });
}

async function loadMetrics() {
  try {
    const m = await apiFetch("/metrics/response-time");
    const fmtMin = (min) => (min == null ? "—" : formatDuration(min * 60000));
    const pct = (r) => (r == null ? "—" : Math.round(r * 100) + "%");
    metricsText.textContent =
      `初回返信まで 平均 ${fmtMin(m.frt_avg_minutes)}（返信済み ${m.responded}件）／ 1営業日以内 ${pct(m.sl_rate)}` +
      (m.draft_edited_rate != null ? ` ／ 下書きの修正率 ${pct(m.draft_edited_rate)}` : "");
    metricsText.title = "導入前の実績：初回返信まで約12時間、1営業日以内の返信は約60%";
  } catch (_) {
    metricsText.textContent = "集計を取得できません";
  }
}

// ── 一覧 ───────────────────────────────────────────────────────────────────
function getCheckedStatuses() {
  return new Set([...statusCheckboxes].filter(cb => cb.checked).map(cb => cb.value));
}

function ticketMatchesFilter(t) {
  const statuses = getCheckedStatuses();
  if (statuses.size > 0 && !statuses.has(t.status)) return false;
  if (filterCategory.value && t.category !== filterCategory.value) return false;
  if (filterPriority.value && (t.priority || "未判定") !== filterPriority.value) return false;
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
  const arr = [...loadedTickets];
  const byId = (a, b) => (a.ticket_id < b.ticket_id ? -1 : a.ticket_id > b.ticket_id ? 1 : 0);
  const responded = (t) => (["responded", "closed"].includes(t.deadline_status) ? 1 : 0);
  const due = (t) => new Date(t.due_at).getTime();
  const created = (t) => new Date(t.created_at).getTime();
  const sorters = {
    // 期限 = 受付日時（経過時間）＋ 緊急度（内容）。返信済みは下へ。
    deadline: (a, b) => responded(a) - responded(b) || due(a) - due(b) || byId(a, b),
    priority: (a, b) => responded(a) - responded(b)
      || (PRIORITY_RANK[a.priority] ?? 1.5) - (PRIORITY_RANK[b.priority] ?? 1.5)
      || due(a) - due(b) || byId(a, b),
    oldest: (a, b) => created(a) - created(b) || byId(a, b),
    newest: (a, b) => created(b) - created(a) || byId(a, b),
  };
  return arr.sort(sorters[sortSelect.value] || sorters.deadline);
}

function renderTicketList() {
  ticketList.textContent = "";
  const tickets = sortedTickets().filter(ticketMatchesFilter);
  if (tickets.length === 0) {
    ticketList.appendChild(el("li", "placeholder", "該当する問い合わせはありません"));
    return;
  }
  tickets.forEach(t => {
    const li = el("li");
    li.dataset.id = t.ticket_id;
    if (t.ticket_id === currentTicketId) li.classList.add("active");

    const row1 = el("div", "t-row1");
    row1.appendChild(el("span", "t-id", t.ticket_id));
    const badge = deadlineBadge(t.deadline_status);
    if (badge) row1.appendChild(el("span", badge.className, badge.text));
    row1.appendChild(el("span", "prio-chip prio-" + (t.priority || "none"), t.priority ? `緊急度 ${t.priority}` : "未判定"));
    li.appendChild(row1);
    li.appendChild(el("div", "t-title", t.title));
    li.appendChild(el("div", "t-status", [t.status, t.category || "カテゴリ未判定", t.assigned_team || ""].filter(Boolean).join(" ・ ")));
    li.appendChild(el("div", "t-due", `受付 ${formatJST(t.created_at)} → 期限 ${formatJST(t.due_at)}`));
    li.appendChild(el("div", "t-remain t-remain-" + t.deadline_status, remainingLabel(t)));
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

/** 1件分を一覧のキャッシュに反映して再描画する */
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

// ── 詳細 ───────────────────────────────────────────────────────────────────
async function selectTicket(ticketId) {
  clearError();
  currentTicketId = ticketId;
  currentAssist = null;
  inquiryForm.classList.add("hidden");
  noSelection.classList.add("hidden");
  ticketDetail.classList.remove("hidden");
  ticketList.querySelectorAll("li").forEach(li => li.classList.toggle("active", li.dataset.id === ticketId));

  let ticket = currentTicket();
  try {
    ticket = await apiFetch("/tickets/" + encodeURIComponent(ticketId));
    upsertLoaded(ticket);
  } catch (e) {
    if (!ticket) { showError("問い合わせの取得に失敗しました: " + e.message); return; }
  }
  renderDetail(ticket);
  resetComposer();
  draftInfo.classList.add("hidden");
  handoffMemoBox.classList.add("hidden");

  try {
    const assist = await apiFetch(`/tickets/${encodeURIComponent(ticketId)}/assist`);
    if (currentTicketId !== ticketId) return; // 別の件に切り替わった
    currentAssist = assist;
    renderAssist(ticket, assist);
  } catch (e) {
    showError("判定の案を取得できませんでした: " + e.message);
  }
}

function renderDetail(t) {
  detailId.textContent = t.ticket_id;
  detailStatus.textContent = t.status;
  detailDeadline.textContent = "";
  const badge = deadlineBadge(t.deadline_status);
  if (badge) {
    detailDeadline.appendChild(el("span", badge.className, badge.text));
    detailDeadline.appendChild(el("span", "detail-remain", ` 期限 ${formatJST(t.due_at)}（${remainingLabel(t)}）`));
  }
  detailTitle.textContent = t.title;

  detailMeta.textContent = "";
  const rows = [
    ["受付日時", formatJST(t.created_at)],
    ["お客様", t.customer_name],
    ["メール", t.customer_email || "—"],
    ["注文番号", t.order_number || "（記入なし）"],
    ["商品", t.product_name || "（記入なし）"],
    ["お客様が選んだ種類", t.inquiry_type || "—"],
    ["写真", t.has_attachment ? "あり" : "なし"],
  ];
  rows.forEach(([k, v]) => { detailMeta.appendChild(el("dt", null, k)); detailMeta.appendChild(el("dd", null, v)); });
  detailDesc.textContent = t.description;

  renderJudgeForm(t, null);
  renderResponseLog(t);
  btnHandoffDraft.className = t.handling_type === "専門部署へ引き継ぎ" ? "btn-primary" : "btn-secondary";
}

// ── 判定フォーム ───────────────────────────────────────────────────────────
const JUDGE_FIELDS = [
  { key: "category", label: "カテゴリ", options: () => masters.categories },
  { key: "priority", label: "緊急度", options: () => masters.priorities },
  { key: "handling_type", label: "対応区分", options: () => masters.handlingTypes },
  { key: "assigned_team", label: "担当", options: () => masters.teams },
  { key: "faq_id", label: "FAQ番号", options: () => Array.from({ length: 15 }, (_, i) => `FAQ-${String(i + 1).padStart(2, "0")}`) },
  { key: "status", label: "ステータス", options: () => masters.statuses },
];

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
    select.value = t[f.key] || "";
    wrap.appendChild(label);
    wrap.appendChild(select);

    const s = suggestion && suggestion[f.key];
    if (s) {
      const chip = el("button", "suggest-chip" + (s.value === (t[f.key] || "") ? " same" : ""));
      chip.type = "button";
      chip.textContent = `案：${s.value}`;
      chip.title = `${s.source}（確からしさ ${Math.round(s.confidence * 100)}%）。クリックで入れる`;
      chip.appendChild(el("span", "conf", ` ${Math.round(s.confidence * 100)}%`));
      chip.addEventListener("click", () => { select.value = s.value; markChanged(select); });
      wrap.appendChild(chip);
    }
    select.addEventListener("change", () => markChanged(select));
    judgeForm.appendChild(wrap);
  });
  jNotes.value = t.notes || "";
  judgeSaved.classList.add("hidden");
}

function markChanged(select) {
  const t = currentTicket();
  if (!t) return;
  select.classList.toggle("changed", (t[select.dataset.key] || "") !== select.value);
}

btnApplySuggestion.addEventListener("click", () => {
  if (!currentAssist) return;
  const s = currentAssist.suggestion;
  JUDGE_FIELDS.forEach(f => {
    if (!s[f.key]) return;
    const select = document.getElementById("j_" + f.key);
    select.value = s[f.key].value;
    markChanged(select);
  });
  const t = currentTicket();
  if (t && t.status === "未対応") {
    const st = document.getElementById("j_status");
    st.value = "対応中";
    markChanged(st);
  }
});

btnSaveJudge.addEventListener("click", async () => {
  const t = currentTicket();
  if (!t) return;
  clearError();
  const body = { version: t.version };
  JUDGE_FIELDS.forEach(f => {
    const v = document.getElementById("j_" + f.key).value;
    if (v !== (t[f.key] || "")) body[f.key] = v || null;
  });
  if (jNotes.value.trim() !== (t.notes || "")) body.notes = jNotes.value.trim() || null;
  if (Object.keys(body).length === 1) { flashSaved("変更はありません"); return; }
  if (body.status === null) delete body.status;

  btnSaveJudge.disabled = true;
  try {
    const updated = await apiFetch("/tickets/" + encodeURIComponent(t.ticket_id), {
      method: "PATCH",
      body: JSON.stringify(body),
    });
    upsertLoaded(updated);
    renderDetail(updated);
    renderJudgeForm(updated, currentAssist && currentAssist.suggestion);
    flashSaved("保存しました（管理シートにも反映）");
  } catch (e) {
    if (e.status === 409) {
      showError("ほかの人が先にこの問い合わせを更新しました。最新の内容を読み込み直します。");
      selectTicket(t.ticket_id);
    } else {
      showError("判定の保存に失敗しました: " + e.message);
    }
  } finally {
    btnSaveJudge.disabled = false;
  }
});

function flashSaved(text) {
  judgeSaved.textContent = text;
  judgeSaved.classList.remove("hidden");
  setTimeout(() => judgeSaved.classList.add("hidden"), 3000);
}

// ── 判定の案・注文情報・FAQ 候補 ───────────────────────────────────────────
function renderAssist(t, a) {
  renderJudgeForm(t, a.suggestion);

  missingList.textContent = "";
  a.missing_information.forEach(m => missingList.appendChild(el("li", null, m)));
  missingBox.classList.toggle("hidden", a.missing_information.length === 0);

  ruleNotes.textContent = "";
  a.rule_notes.forEach(n => ruleNotes.appendChild(el("li", null, `分類基準表より：${n.reason}`)));

  similarSummary.textContent = a.similar_cases.length
    ? `過去の似た問い合わせ（8〜11月の管理シート ${a.basis_rows}件が根拠）`
    : "過去の似た問い合わせはありません";
  similarBody.textContent = "";
  a.similar_cases.forEach(c => {
    const tr = el("tr");
    [c.text, `${c.count}件`, c.category, c.priority, c.handling_type, c.faq_id || "—", c.notes.join(" / ") || ""]
      .forEach(v => tr.appendChild(el("td", null, v || "—")));
    tr.title = `類似度 ${Math.round(c.similarity * 100)}%`;
    similarBody.appendChild(tr);
  });

  renderOrder(a);
  renderFaqCandidates(a.faq_candidates);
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
  if (a.order) {
    orderBody.appendChild(orderTable(a.order));
  } else if (a.order_candidates.length) {
    orderBody.appendChild(el("p", "meta-text", "注文番号の記入がないため、お名前が一致する注文を表示しています。お客様の注文か確認してください。"));
    a.order_candidates.forEach(o => orderBody.appendChild(orderTable(o)));
  }
  orderSection.classList.toggle("hidden", !a.order && a.order_candidates.length === 0);
}

function renderFaqCandidates(items) {
  faqCandidates.textContent = "";
  if (!items.length) {
    faqCandidates.appendChild(el("p", "meta-text", "この内容に合う FAQ は見つかりませんでした。過去の似た問い合わせの備考や、AI の回答案を参考にしてください。"));
    return;
  }
  faqCandidates.appendChild(el("p", "meta-text", "似た問い合わせで使われた FAQ（使われた割合の高い順）"));
  items.forEach(f => {
    const card = el("div", "faq-card");
    const head = el("div", "faq-card-head");
    head.appendChild(el("span", "citation-id", f.faq_id));
    head.appendChild(el("strong", null, f.title));
    if (f.share != null) head.appendChild(el("span", "faq-share", `前例の ${Math.round(f.share * 100)}%`));
    card.appendChild(head);
    card.appendChild(el("div", "faq-answer", f.answer || "（回答文を取り出せませんでした）"));
    if (f.completion_policy && !f.completion_policy.startsWith("はい")) {
      card.appendChild(el("div", "faq-policy", `窓口で完結：${f.completion_policy}`));
    }
    const btn = el("button", "btn-secondary btn-small", "この FAQ で返信を作る");
    btn.type = "button";
    btn.disabled = !f.reply_text;
    btn.addEventListener("click", () => {
      setComposer(f.reply_text, "FAQひな形", "回答");
      const fq = document.getElementById("j_faq_id");
      if (fq && !fq.value) { fq.value = f.faq_id; markChanged(fq); }
    });
    card.appendChild(btn);
    faqCandidates.appendChild(card);
  });
}

// ── 返信欄 ─────────────────────────────────────────────────────────────────
function resetComposer() {
  composerDraft = { source: null, text: "" };
  replyText.value = "";
  replyType.value = "回答";
  composerSource.textContent = "下書き：なし";
  replyDone.classList.add("hidden");
}

function setComposer(text, source, type) {
  if (replyText.value.trim() && replyText.value !== composerDraft.text) {
    if (!confirm("返信欄の書きかけの文章を置き換えます。よろしいですか？")) return;
  }
  composerDraft = { source, text };
  replyText.value = text;
  replyType.value = type;
  composerSource.textContent = `下書き：${source}（確認・修正してから送ってください）`;
  replyDone.classList.add("hidden");
  replyText.focus();
}

btnHandoffDraft.addEventListener("click", async () => {
  if (!currentTicketId) return;
  clearError();
  try {
    const data = await apiFetch(`/tickets/${encodeURIComponent(currentTicketId)}/handoff-draft`);
    setComposer(data.draft_text, "一次返信ひな形", "一次返信");
  } catch (e) {
    showError("一次返信の下書きを作れませんでした: " + e.message);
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
    setComposer(data.draft_answer || "", "AI回答案", "回答");
    citationList.textContent = "";
    (data.citations || []).forEach(c => {
      const li = el("li");
      li.appendChild(el("span", "citation-id", c.citation_id));
      li.appendChild(el("span", "s-title", c.title));
      li.appendChild(el("div", "s-snippet", c.snippet));
      citationList.appendChild(li);
    });
    if (!data.citations || !data.citations.length) citationList.appendChild(el("li", null, "参照元なし（内容を必ず確認してください）"));
    const missing = (data.missing_information || []).join(" / ");
    draftMeta.textContent = `AI: ${data.metadata?.provider || "—"} (${data.metadata?.model || "—"})` + (missing ? ` ／ 確認が必要：${missing}` : "");
    draftInfo.classList.remove("hidden");
  } catch (e) {
    showError("AI の回答案を作れませんでした: " + e.message);
  } finally {
    hideLoading();
    btnDraft.disabled = false;
  }
});

btnCopyReply.addEventListener("click", () => copyText(replyText.value, btnCopyReply));

btnSendReply.addEventListener("click", async () => {
  const t = currentTicket();
  if (!t) return;
  const body = replyText.value.trim();
  if (!body) { showError("返信の文章が空です"); return; }
  if (!confirm(`${t.customer_name} 様へ「${replyType.value}」を送ります。内容を確認しましたか？`)) return;
  clearError();
  btnSendReply.disabled = true;
  try {
    const res = await apiFetch(`/tickets/${encodeURIComponent(t.ticket_id)}/reply`, {
      method: "POST",
      body: JSON.stringify({
        body,
        subject: `【受付番号 ${t.ticket_id}】お問い合わせへのご返信`,
        response_type: replyType.value,
        draft_source: composerDraft.source || "手入力",
        edited: composerDraft.source ? body !== composerDraft.text.trim() : null,
      }),
    });
    upsertLoaded(res.ticket);
    renderDetail(res.ticket);
    if (currentAssist) renderJudgeForm(res.ticket, currentAssist.suggestion);
    replyDone.textContent = (res.delivery === "smtp"
      ? "✓ メールを送信しました。"
      : "✓ 返信を記録しました（この環境ではメール送信を設定していないため、本文をコピーしてメールソフトから送ってください）。")
      + (res.first_response_recorded ? " 初回返信の時刻も自動で記録しました。" : "");
    replyDone.classList.remove("hidden");
  } catch (e) {
    showError("返信できませんでした: " + e.message);
  } finally {
    btnSendReply.disabled = false;
  }
});

btnRecordOnly.addEventListener("click", async () => {
  const t = currentTicket();
  if (!t) return;
  if (t.first_response_at) { showError("初回返信はすでに記録されています"); return; }
  if (!confirm(`アプリの外で「${replyType.value}」を送ったものとして、今の時刻で初回返信を記録しますか？`)) return;
  clearError();
  try {
    const updated = await apiFetch(`/tickets/${encodeURIComponent(t.ticket_id)}/first-response`, {
      method: "POST",
      body: JSON.stringify({ response_type: replyType.value }),
    });
    upsertLoaded(updated);
    renderDetail(updated);
    if (currentAssist) renderJudgeForm(updated, currentAssist.suggestion);
  } catch (e) {
    showError("初回返信の記録に失敗しました: " + e.message);
  }
});

function renderResponseLog(t) {
  responseLog.textContent = "";
  if (!t.responses || t.responses.length === 0) {
    responseLog.appendChild(el("li", "meta-text", t.first_response_at
      ? `初回返信 ${formatJST(t.first_response_at)}（${t.first_response_type || "—"}）`
      : "まだ返信していません"));
    return;
  }
  t.responses.forEach((r, i) => {
    const parts = [formatJST(r.sent_at), r.response_type, r.channel];
    if (r.draft_source) parts.push(`下書き：${r.draft_source}${r.edited === true ? "（修正あり）" : r.edited === false ? "（修正なし）" : ""}`);
    if (i === 0) parts.push("← 初回返信");
    responseLog.appendChild(el("li", null, parts.join(" ／ ")));
  });
}

// ── 専門部署への引き継ぎメモ ───────────────────────────────────────────────
btnHandoffMemo.addEventListener("click", async () => {
  if (!currentTicketId) return;
  clearError();
  try {
    const memo = await apiFetch(`/tickets/${encodeURIComponent(currentTicketId)}/handoff-memo`);
    handoffMemoSubject.value = memo.subject;
    handoffMemoText.value = memo.body;
    handoffMemoBox.classList.remove("hidden");
  } catch (e) {
    showError("引き継ぎメモを作れませんでした: " + e.message);
  }
});

btnCopyMemo.addEventListener("click", () =>
  copyText(`件名：${handoffMemoSubject.value}\n\n${handoffMemoText.value}`, btnCopyMemo));

// ── 問い合わせフォーム ─────────────────────────────────────────────────────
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

btnOpenCreated.addEventListener("click", () => { if (lastCreatedId) selectTicket(lastCreatedId); });

// ── 絞り込み・並び順 ───────────────────────────────────────────────────────
[filterCategory, filterPriority, filterTeam, sortSelect].forEach(s => s.addEventListener("change", renderTicketList));
filterInput.addEventListener("input", renderTicketList);
statusCheckboxes.forEach(cb => cb.addEventListener("change", renderTicketList));
btnLoadMore.addEventListener("click", () => loadTickets(false));

// 1 分ごとに「残り時間」「期限超過」を更新する（期限の状態は API の値ではなく今の時刻で判定し直す）
setInterval(() => {
  const now = Date.now();
  loadedTickets.forEach(t => {
    if (["responded", "closed"].includes(t.deadline_status)) return;
    const left = new Date(t.due_at).getTime() - now;
    t.deadline_status = left < 0 ? "overdue" : left <= 2 * 3600 * 1000 ? "warning" : "ok";
  });
  if (loadedTickets.length) { renderCounts(); renderTicketList(); }
}, 60000);

// ── Init ───────────────────────────────────────────────────────────────────
async function initialize() {
  loadProvider();
  await loadMasters();
  await loadTickets(true);
}

document.addEventListener("DOMContentLoaded", initialize, { once: true });
