/**
 * Helpdesk Support – minimal vanilla JS frontend
 * API base URL can be overridden by window.API_BASE_URL (useful for dev with Vite proxy).
 * All DOM writes use textContent / createElement to prevent XSS.
 */

const API_BASE = (window.API_BASE_URL || "http://127.0.0.1:8000") + "/api/v1";

// ── State ──────────────────────────────────────────────────────────────────
let currentTicketId = null;
let nextCursor = null;
let filterKeyword = "";
let isLoading = false;
/** @type {Array<Object>} ページネーションで取得済みのチケット全件キャッシュ */
let loadedTickets = [];
/** @type {"deadline"|"created_at"} */
let sortOrder = "deadline";

// ── DOM refs ───────────────────────────────────────────────────────────────
const ticketList      = document.getElementById("ticketList");
const btnLoadMore     = document.getElementById("btnLoadMore");
const btnFilter       = document.getElementById("btnFilter");
const filterInput     = document.getElementById("filterKeyword");
const sortSelect      = document.getElementById("sortOrder");
const statusCheckboxes = document.querySelectorAll("input[name='statusFilter']");
const noSelection     = document.getElementById("noSelection");
const ticketDetail    = document.getElementById("ticketDetail");
const detailId        = document.getElementById("detailId");
const detailStatus    = document.getElementById("detailStatus");
const detailTitle     = document.getElementById("detailTitle");
const detailMeta      = document.getElementById("detailMeta");
const detailDesc      = document.getElementById("detailDesc");
const btnSearch       = document.getElementById("btnSearch");
const btnDraft        = document.getElementById("btnDraft");
const searchResults   = document.getElementById("searchResults");
const searchList      = document.getElementById("searchList");
const draftSection    = document.getElementById("draftSection");
const draftText       = document.getElementById("draftText");
const citationList    = document.getElementById("citationList");
const draftMeta       = document.getElementById("draftMeta");
const errorBox        = document.getElementById("errorBox");
const loadingSpinner  = document.getElementById("loadingSpinner");
const providerBadge   = document.getElementById("providerBadge");
const btnHandoffDraft    = document.getElementById("btnHandoffDraft");
const handoffSection     = document.getElementById("handoffSection");
const handoffDraftText   = document.getElementById("handoffDraftText");
const btnCopyHandoff     = document.getElementById("btnCopyHandoff");
const btnGoFirstResponse = document.getElementById("btnGoFirstResponse");
const btnReply        = document.getElementById("btnReply");
const replyDone       = document.getElementById("replyDone");
const inquiryForm   = document.getElementById("inquiryForm");
const formInquiry   = document.getElementById("formInquiry");
const inquiryTypes  = document.getElementById("inquiryTypes");
const inquiryDone   = document.getElementById("inquiryDone");
const doneTicketId  = document.getElementById("doneTicketId");
const btnNewInquiry = document.getElementById("btnNewInquiry");
const btnSubmitInq  = document.getElementById("btnSubmitInquiry");
const metricsText   = document.getElementById("metricsText");

// ── Utilities ──────────────────────────────────────────────────────────────
function showError(msg) {
  errorBox.textContent = "エラー: " + msg;
  errorBox.classList.remove("hidden");
}
function clearError() { errorBox.classList.add("hidden"); }
function showLoading() { loadingSpinner.classList.remove("hidden"); }
function hideLoading() { loadingSpinner.classList.add("hidden"); }

async function apiFetch(path, options = {}) {
  const res = await fetch(API_BASE + path, {
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new Error(body.detail || `HTTP ${res.status}`);
  }
  return res.json();
}

// ── 時間フォーマット ──────────────────────────────────────────────────────
const WEEKDAYS = ["日", "月", "火", "水", "木", "金", "土"];

/**
 * ミリ秒を「○時間○分」形式に変換する。
 * @param {number} ms 正の値を想定
 * @returns {string}
 */
function formatDuration(ms) {
  const totalMin = Math.floor(ms / 60000);
  const h = Math.floor(totalMin / 60);
  const m = totalMin % 60;
  if (h === 0) return `${m}分`;
  return `${h}時間${m}分`;
}

/**
 * ISO 8601 UTC 文字列を JST の「MM/DD（曜）HH:MM」形式にする。
 * @param {string} isoStr
 * @returns {string}
 */
function formatJST(isoStr) {
  const d = new Date(isoStr);
  const opts = { timeZone: "Asia/Tokyo", month: "2-digit", day: "2-digit",
                 hour: "2-digit", minute: "2-digit", hour12: false };
  // toLocaleString の出力を分解して曜日を挿入する
  const parts = new Intl.DateTimeFormat("ja-JP", opts).formatToParts(d);
  const get = (t) => parts.find(p => p.type === t)?.value ?? "";
  const month = get("month");
  const day   = get("day");
  const hour  = get("hour");
  const min   = get("minute");
  // 曜日は Date を JST で直接計算する
  const jstOffset = 9 * 60; // 分
  const jstDate = new Date(d.getTime() + jstOffset * 60000);
  const dow = WEEKDAYS[jstDate.getUTCDay()];
  return `${month}/${day}（${dow}）${hour}:${min}`;
}

/**
 * チケットの経過時間ラベルを生成する。
 * @param {Object} ticket
 * @returns {string}
 */
function elapsedLabel(ticket) {
  const elapsed = Date.now() - new Date(ticket.created_at).getTime();
  return "受付から " + formatDuration(elapsed);
}

/**
 * チケットの残り/超過/返信済み時間ラベルを生成する。
 * @param {Object} ticket
 * @returns {string}
 */
function remainingLabel(ticket) {
  const status = ticket.deadline_status;
  if (!status || !ticket.due_at) return "";
  if (status === "responded") {
    if (ticket.first_response_at && ticket.created_at) {
      const frt = new Date(ticket.first_response_at).getTime()
                - new Date(ticket.created_at).getTime();
      return "返信済み（FRT: " + formatDuration(frt) + "）";
    }
    return "返信済み";
  }
  const diff = new Date(ticket.due_at).getTime() - Date.now();
  if (diff >= 0) {
    return "残り " + formatDuration(diff);
  } else {
    return formatDuration(-diff) + "超過";
  }
}

/**
 * deadline_status に対応するバッジ { text, className } を返す。
 * @param {string|undefined} status
 * @returns {{ text: string, className: string }|null}
 */
function deadlineBadge(status) {
  switch (status) {
    case "warning":   return { text: "期限間近",  className: "dl-badge dl-badge-warning" };
    case "overdue":   return { text: "期限超過",  className: "dl-badge dl-badge-overdue" };
    case "responded": return { text: "返信済み",  className: "dl-badge dl-badge-responded" };
    case "ok":        return { text: "対応中",    className: "dl-badge dl-badge-ok" };
    default:          return null;
  }
}

// ── Provider badge ─────────────────────────────────────────────────────────
function setProviderBadge(text, cssClass, title) {
  providerBadge.textContent = text;
  providerBadge.className = "badge " + cssClass;
  providerBadge.title = title || "";
}

function providerBadgeClass(name) {
  if (name === "mock") return "badge-mock";
  if (name === "watsonx") return "badge-watsonx";
  return "badge-other";
}

function providerDisplayName(name) {
  const labels = {
    mock: "Mock",
    watsonx: "watsonx.ai",
    openai_compatible: "OpenAI互換",
    local: "ローカル",
    chroma: "Chroma",
    numpy: "NumPy",
    unavailable: "利用不可",
  };
  return labels[name] || name;
}

async function loadProvider() {
  try {
    const res = await fetch(API_BASE + "/health/providers");
    if (!res.ok) throw new Error("HTTP " + res.status);
    const p = await res.json();
    const llm = p.llm.provider;
    const emb = p.embedding.provider;
    const llmLabel = providerDisplayName(llm);
    const embLabel = providerDisplayName(emb);
    const text = llm === emb
      ? `接続先: ${llmLabel}`
      : `LLM: ${llmLabel} / 埋め込み: ${embLabel}`;
    const title = [
      `LLM: ${llmLabel} (${p.llm.model || "—"})`,
      `埋め込み: ${embLabel} (${p.embedding.model || "—"})`,
      `ベクトルストア: ${providerDisplayName(p.vector_store.provider)}`,
    ].join("\n");
    const cssClass = (llm === "mock" || emb === "mock")
      ? "badge-mock"
      : providerBadgeClass(llm);
    setProviderBadge(text, cssClass, title);
  } catch (_) {
    setProviderBadge("接続先を取得できません", "badge-other", "");
  }
}

// ── Metrics ────────────────────────────────────────────────────────────────
async function loadMetrics() {
  if (!metricsText) return;
  try {
    const m = await apiFetch("/metrics/response-time");
    const fmtMin = (min) => {
      if (min == null) return "—";
      const h = Math.floor(min / 60);
      const rem = Math.round(min % 60);
      return h > 0 ? `${h}時間${rem}分` : `${rem}分`;
    };
    const slText = m.sl_rate != null ? Math.round(m.sl_rate * 100) + "%" : "—";
    metricsText.textContent =
      `FRT 平均 ${fmtMin(m.frt_avg_minutes)} / SL ${slText} / 期限超過 ${m.overdue_open}件`;
  } catch (_) {
    metricsText.textContent = "集計を取得できません";
  }
}

// ── Ticket sort ────────────────────────────────────────────────────────────
/**
 * loadedTickets を現在の sortOrder に従って複製してソートした配列を返す。
 * 元の配列は破壊しない。
 * @returns {Array<Object>}
 */
function sortedTickets() {
  const arr = [...loadedTickets];
  if (sortOrder === "deadline") {
    arr.sort((a, b) => {
      const aResponded = a.deadline_status === "responded";
      const bResponded = b.deadline_status === "responded";
      if (aResponded !== bResponded) return aResponded ? 1 : -1;
      const aDue = a.due_at ? new Date(a.due_at).getTime() : Infinity;
      const bDue = b.due_at ? new Date(b.due_at).getTime() : Infinity;
      if (aDue !== bDue) return aDue - bDue;
      return a.ticket_id < b.ticket_id ? -1 : a.ticket_id > b.ticket_id ? 1 : 0;
    });
  } else {
    // created_at 降順
    arr.sort((a, b) => {
      const aT = new Date(a.created_at).getTime();
      const bT = new Date(b.created_at).getTime();
      return bT - aT;
    });
  }
  return arr;
}

// ── Ticket list ────────────────────────────────────────────────────────────

/** 現在チェックされているステータス値の Set を返す */
function getCheckedStatuses() {
  return new Set(
    [...statusCheckboxes].filter(cb => cb.checked).map(cb => cb.value)
  );
}

/** loadedTickets に対してキーワード＋ステータスフィルタを適用して renderTicketList に委ねる */
function applyFilters() {
  renderTicketList();
}

/** フィルタ条件に合うかどうかを返す */
function ticketMatchesFilter(t) {
  const keyword = filterKeyword.trim().toLowerCase();
  const checkedStatuses = getCheckedStatuses();

  // ステータスフィルタ: チェックがあるものだけ表示（全て外れていたら全表示）
  const statusMatch = checkedStatuses.size === 0 || checkedStatuses.has(t.status);
  if (!statusMatch) return false;
  // キーワードフィルタ: ticket_id / title / description の部分一致
  if (keyword) {
    const haystack = [t.ticket_id, t.title, t.description]
      .filter(Boolean).join(" ").toLowerCase();
    if (!haystack.includes(keyword)) return false;
  }
  return true;
}

async function loadTickets(reset = false) {
  if (isLoading) return;
  isLoading = true;
  btnLoadMore.disabled = true;

  if (reset) {
    loadedTickets = [];
    ticketList.innerHTML = "";
    nextCursor = null;
  }

  const params = new URLSearchParams({ limit: "100" });
  if (nextCursor) params.set("cursor", nextCursor);

  try {
    const data = await apiFetch("/tickets?" + params.toString());
    // キャッシュに追記
    loadedTickets = loadedTickets.concat(data.items);
    nextCursor = data.next_cursor;

    // ソート＋フィルタで全件再描画
    renderTicketList();
    btnLoadMore.disabled = !nextCursor;

    // 集計を更新
    loadMetrics();
  } catch (e) {
    showError("チケット一覧の取得に失敗しました: " + e.message);
  } finally {
    isLoading = false;
  }
}

/**
 * loadedTickets をソート＋フィルタして ticketList を全件再描画する。
 * API は呼ばない（キャッシュのみ使用）。
 */
function renderTicketList() {
  ticketList.innerHTML = "";
  const tickets = sortedTickets().filter(ticketMatchesFilter);
  if (tickets.length === 0) {
    const li = document.createElement("li");
    li.className = "placeholder";
    li.textContent = "チケットが見つかりません";
    ticketList.appendChild(li);
    return;
  }
  tickets.forEach(renderTicketItem);
  // 選択中のチケットのハイライトを復元する
  if (currentTicketId) {
    ticketList.querySelectorAll("li").forEach(li => {
      li.classList.toggle("active", li.dataset.id === currentTicketId);
    });
  }
}

function renderTicketItem(ticket) {
  const li = document.createElement("li");
  li.dataset.id = ticket.ticket_id;

  // ── 1行目: ID ＋ バッジ ──
  const row1 = document.createElement("div");
  row1.className = "t-row1";

  const idEl = document.createElement("span");
  idEl.className = "t-id";
  idEl.textContent = ticket.ticket_id;
  row1.appendChild(idEl);

  const badge = deadlineBadge(ticket.deadline_status);
  if (badge) {
    const badgeEl = document.createElement("span");
    badgeEl.className = badge.className;
    badgeEl.textContent = badge.text;
    row1.appendChild(badgeEl);
  }

  // ── 2行目: タイトル ──
  const titleEl = document.createElement("div");
  titleEl.className = "t-title";
  titleEl.textContent = ticket.title;

  // ── 3行目: ステータス ──
  const statusEl = document.createElement("div");
  statusEl.className = "t-status";
  statusEl.textContent = ticket.status;

  // ── 4行目: 経過時間 ──
  const elapsedEl = document.createElement("div");
  elapsedEl.className = "t-elapsed";
  elapsedEl.textContent = elapsedLabel(ticket);

  // ── 5行目: 期限 ──
  const dueEl = document.createElement("div");
  dueEl.className = "t-due";
  if (ticket.due_at) {
    dueEl.textContent = "期限 " + formatJST(ticket.due_at);
  }

  // ── 6行目: 残り / 超過 / 返信済み ──
  const remainEl = document.createElement("div");
  remainEl.className = "t-remain";
  remainEl.textContent = remainingLabel(ticket);

  li.appendChild(row1);
  li.appendChild(titleEl);
  li.appendChild(statusEl);
  li.appendChild(elapsedEl);
  li.appendChild(dueEl);
  li.appendChild(remainEl);

  li.addEventListener("click", () => selectTicket(ticket));
  ticketList.appendChild(li);
}

// ── Ticket detail ──────────────────────────────────────────────────────────
function selectTicket(ticket) {
  currentTicketId = ticket.ticket_id;
  clearError();
  inquiryForm.classList.add("hidden");

  // Highlight selected
  ticketList.querySelectorAll("li").forEach(li => {
    li.classList.toggle("active", li.dataset.id === ticket.ticket_id);
  });

  // Populate detail
  detailId.textContent = ticket.ticket_id;
  detailStatus.textContent = ticket.status;
  detailTitle.textContent = ticket.title;
  detailMeta.textContent = [
    "お客様: " + (ticket.customer_name || "—"),
    "商品: " + (ticket.product_name || "—"),
    "カテゴリ: " + (ticket.category || "未判定"),
    "緊急度: " + (ticket.priority || "未判定"),
  ].join(" | ");
  detailDesc.textContent = ticket.description;

  // 一次返信下書きボタンのスタイルを切り替える
  if (btnHandoffDraft) {
    if (ticket.handling_type === "専門部署へ引き継ぎ") {
      btnHandoffDraft.className = "btn-primary";
    } else {
      btnHandoffDraft.className = "btn-secondary";
    }
  }

  // 初回返信セクションを更新する
  renderFirstResponseSection(ticket);

  // Reset RAG sections
  searchResults.classList.add("hidden");
  draftSection.classList.add("hidden");
  if (handoffSection) handoffSection.classList.add("hidden");
  searchList.innerHTML = "";
  citationList.innerHTML = "";
  draftText.value = "";
  draftMeta.textContent = "";
  if (handoffDraftText) handoffDraftText.value = "";

  noSelection.classList.add("hidden");
  ticketDetail.classList.remove("hidden");
}

// ── First response ─────────────────────────────────────────────────────────
/**
 * チケット詳細の「初回返信を記録」セクションを描画 / 更新する。
 * @param {Object} ticket
 */
function renderFirstResponseSection(ticket) {
  // 既存のセクションがあれば差し替え、なければ action-row の直前に挿入する
  let section = document.getElementById("firstResponseSection");
  if (!section) {
    section = document.createElement("div");
    section.id = "firstResponseSection";
    section.className = "first-response-section";
    // action-row の直前に挿入する
    const actionRow = ticketDetail.querySelector(".action-row");
    ticketDetail.insertBefore(section, actionRow);
  }
  // 中身をクリアして再構築（textContent のみ使用）
  section.textContent = "";

  if (ticket.deadline_status === "responded") {
    // 返信済み表示
    const msg = document.createElement("span");
    msg.className = "frt-done";
    if (ticket.first_response_at) {
      const d = new Date(ticket.first_response_at);
      const jstOffset = 9 * 60;
      const jstDate = new Date(d.getTime() + jstOffset * 60000);
      const mo = String(jstDate.getUTCMonth() + 1).padStart(2, "0");
      const dy = String(jstDate.getUTCDate()).padStart(2, "0");
      const hh = String(jstDate.getUTCHours()).padStart(2, "0");
      const mm = String(jstDate.getUTCMinutes()).padStart(2, "0");
      msg.textContent = `返信済み ${mo}/${dy} ${hh}:${mm}`;
    } else {
      msg.textContent = "返信済み";
    }
    section.appendChild(msg);
    return;
  }

  // 未記録: select ＋ ボタン
  const label = document.createElement("label");
  label.textContent = "返信種類: ";
  label.htmlFor = "frtTypeSelect";

  const sel = document.createElement("select");
  sel.id = "frtTypeSelect";
  sel.className = "frt-select";
  [["primary", "一次返信"], ["answer", "回答"]].forEach(([val, text]) => {
    const opt = document.createElement("option");
    opt.value = val;
    opt.textContent = text;
    sel.appendChild(opt);
  });

  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = "btn-secondary frt-btn";
  btn.textContent = "初回返信を記録";
  btn.addEventListener("click", async () => {
    const responseType = sel.value;
    const ok = confirm(`「${sel.options[sel.selectedIndex].textContent}」として初回返信を記録しますか？`);
    if (!ok) return;
    btn.disabled = true;
    try {
      const result = await apiFetch(`/tickets/${ticket.ticket_id}/first-response`, {
        method: "POST",
        body: JSON.stringify({ response_type: responseType }),
      });
      // キャッシュのチケットを更新する
      const idx = loadedTickets.findIndex(t => t.ticket_id === ticket.ticket_id);
      if (idx !== -1) {
        loadedTickets[idx] = { ...loadedTickets[idx], ...result,
          deadline_status: "responded" };
        // 一覧のバッジも更新する
        renderTicketList();
        // 詳細セクションも更新する
        renderFirstResponseSection(loadedTickets[idx]);
      }
    } catch (e) {
      showError("初回返信の記録に失敗しました: " + e.message);
      btn.disabled = false;
    }
  });

  section.appendChild(label);
  section.appendChild(sel);
  section.appendChild(btn);
}

// ── Knowledge search ───────────────────────────────────────────────────────
btnSearch.addEventListener("click", async () => {
  if (!currentTicketId) return;
  clearError();
  showLoading();
  searchResults.classList.add("hidden");

  try {
    const ticket = await apiFetch("/tickets/" + currentTicketId);
    const query = [ticket.inquiry_type, ticket.product_name, ticket.description]
      .filter(Boolean)
      .join(" ");
    const data = await apiFetch("/search", {
      method: "POST",
      body: JSON.stringify({ query: query.slice(0, 4000), top_k: 5 }),
    });

    searchList.innerHTML = "";
    if (data.items.length === 0) {
      const li = document.createElement("li");
      li.textContent = "関連文書が見つかりませんでした";
      searchList.appendChild(li);
    } else {
      data.items.forEach(renderSourceItem.bind(null, searchList));
    }
    searchResults.classList.remove("hidden");
  } catch (e) {
    showError("検索に失敗しました: " + e.message);
  } finally {
    hideLoading();
  }
});

function renderSourceItem(container, item, index) {
  const li = document.createElement("li");

  if (item.citation_id) {
    const badge = document.createElement("span");
    badge.className = "citation-id";
    badge.textContent = item.citation_id;
    li.appendChild(badge);
  }

  const titleEl = document.createElement("div");
  titleEl.className = "s-title";
  titleEl.textContent = (index != null ? `[${index + 1}] ` : "") + (item.title || "");

  const snippetEl = document.createElement("div");
  snippetEl.className = "s-snippet";
  snippetEl.textContent = item.snippet || "";

  const metaEl = document.createElement("div");
  metaEl.className = "s-meta";
  const score = item.score != null ? ` | score: ${item.score.toFixed(3)}` : "";
  metaEl.textContent = (item.source || "") + score;

  li.appendChild(titleEl);
  li.appendChild(snippetEl);
  li.appendChild(metaEl);
  container.appendChild(li);
}

// ── Draft answer ───────────────────────────────────────────────────────────
btnDraft.addEventListener("click", async () => {
  if (!currentTicketId) return;
  clearError();
  showLoading();
  draftSection.classList.add("hidden");

  try {
    const data = await apiFetch("/answers/draft", {
      method: "POST",
      body: JSON.stringify({ ticket_id: currentTicketId, top_k: 5 }),
    });

    draftText.value = data.draft_answer || "";

    citationList.innerHTML = "";
    if (data.citations && data.citations.length > 0) {
      data.citations.forEach(c => renderSourceItem(citationList, c, null));
    } else {
      const li = document.createElement("li");
      li.textContent = "参照元なし";
      citationList.appendChild(li);
    }

    renderSuggestion(data.classification_suggestion);

    const meta = data.metadata || {};
    draftMeta.textContent =
      `Provider: ${meta.provider || "—"} | Model: ${meta.model || "—"} | Request ID: ${meta.request_id || "—"}`;

    draftSection.classList.remove("hidden");
  } catch (e) {
    showError("回答案の生成に失敗しました: " + e.message);
  } finally {
    hideLoading();
  }
});

function renderSuggestion(suggestion) {
  let box = document.getElementById("suggestionBox");
  if (!box) {
    box = document.createElement("div");
    box.id = "suggestionBox";
    box.className = "suggestion-box";
    draftText.parentNode.insertBefore(box, draftText);
  }
  if (!suggestion) {
    box.classList.add("hidden");
    return;
  }
  const label = { category: "カテゴリ", priority: "緊急度", handling_type: "対応区分",
                  assigned_team: "担当", faq_id: "FAQ番号" };
  const parts = Object.keys(label)
    .filter(k => suggestion[k])
    .map(k => `${label[k]}: ${suggestion[k]}`);
  box.textContent = "分類案（確定値ではありません。担当者が確認してください） " + parts.join(" / ");
  box.classList.remove("hidden");
}

// ── Handoff draft ──────────────────────────────────────────────────────────
function bindHandoffControls() {
  if (
    !btnHandoffDraft ||
    !handoffSection ||
    !handoffDraftText ||
    !btnCopyHandoff ||
    !btnGoFirstResponse
  ) return;

  btnHandoffDraft.addEventListener("click", async () => {
    if (!currentTicketId) return;
    clearError();
    showLoading();
    handoffSection.classList.add("hidden");

    try {
      const data = await apiFetch("/tickets/" + currentTicketId + "/handoff-draft");
      handoffDraftText.value = data.draft_text || "";
      handoffSection.classList.remove("hidden");
    } catch (e) {
      showError("一次返信の下書き生成に失敗しました: " + e.message);
    } finally {
      hideLoading();
    }
  });

  btnCopyHandoff.addEventListener("click", () => {
    const text = handoffDraftText.value;
    if (!text) return;
    navigator.clipboard.writeText(text).catch(() => {
      showError("クリップボードへのコピーに失敗しました");
    });
  });

  btnGoFirstResponse.addEventListener("click", () => {
    const section = document.getElementById("firstResponseSection");
    if (!section) return;
    const sel = section.querySelector("#frtTypeSelect");
    if (sel) {
      // 「一次返信」オプションを選択する
      for (let i = 0; i < sel.options.length; i++) {
        if (sel.options[i].value === "primary") {
          sel.selectedIndex = i;
          break;
        }
      }
    }
    section.scrollIntoView({ behavior: "smooth", block: "center" });
    section.focus();
  });
}

// ── Inquiry form ───────────────────────────────────────────────────────────

const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;
const ORDER_RE = /^[A-Z0-9-]{1,40}$/;

async function loadInquiryTypes() {
  inquiryTypes.textContent = "";
  try {
    const data = await apiFetch("/masters/inquiry-types");
    data.items.forEach(item => {
      const label = document.createElement("label");
      const radio = document.createElement("input");
      radio.type = "radio";
      radio.name = "inquiryType";
      radio.value = item.inquiry_type_name;
      label.appendChild(radio);
      label.appendChild(document.createTextNode(item.inquiry_type_name));
      inquiryTypes.appendChild(label);
    });
  } catch (e) {
    showError("問い合わせ種類の取得に失敗しました: " + e.message);
  }
}

function checkField(field) {
  let ok = true;
  const type = field.dataset.type;
  if (type === "radio") {
    ok = !!field.querySelector("input:checked");
  } else {
    const el = field.querySelector("input,textarea");
    const v = el.value.trim();
    if (type === "order") ok = v === "" || ORDER_RE.test(v);
    else {
      ok = v.length > 0;
      if (ok && type === "email") ok = EMAIL_RE.test(v);
    }
  }
  field.classList.toggle("invalid", !ok);
  return ok;
}

function openInquiryForm() {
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
}

btnNewInquiry.addEventListener("click", openInquiryForm);

formInquiry.addEventListener("submit", async e => {
  e.preventDefault();
  clearError();
  const fields = [...formInquiry.querySelectorAll(".field[data-req], .field[data-type=order]")];
  const results = fields.map(checkField);
  if (results.includes(false)) {
    fields[results.indexOf(false)].scrollIntoView({ behavior: "smooth", block: "center" });
    return;
  }

  const photo = document.getElementById("fPhoto");
  const payload = {
    customer_name: document.getElementById("fName").value.trim(),
    customer_email: document.getElementById("fEmail").value.trim(),
    order_number: document.getElementById("fOrder").value.trim() || null,
    product_name: document.getElementById("fProduct").value.trim() || null,
    inquiry_type: formInquiry.querySelector("input[name=inquiryType]:checked").value,
    description: document.getElementById("fBody").value.trim(),
    has_attachment: photo.files.length > 0,
  };

  btnSubmitInq.disabled = true;
  try {
    const ticket = await apiFetch("/tickets", { method: "POST", body: JSON.stringify(payload) });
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

// ── Reply ──────────────────────────────────────────────────────────────────
function bindReplyControl() {
  if (!btnReply || !replyDone) return;

  btnReply.addEventListener("click", async () => {
    if (!currentTicketId) return;
    const body = draftText.value.trim();
    if (!body) {
      showError("送信する回答文が空です");
      return;
    }

    if (!confirm("この回答文を顧客へメールで送信します。よろしいですか？")) return;

    clearError();
    btnReply.disabled = true;
    replyDone.classList.add("hidden");

    try {
      await apiFetch("/tickets/" + currentTicketId + "/reply", {
        method: "POST",
        body: JSON.stringify({ body }),
      });
      replyDone.classList.remove("hidden");
    } catch (e) {
      showError("メール送信に失敗しました: " + e.message);
    } finally {
      btnReply.disabled = false;
    }
  });
}

// ── Filter ─────────────────────────────────────────────────────────────────
function bindFilterControls() {
  if (btnFilter && filterInput) {
    btnFilter.addEventListener("click", () => {
      filterKeyword = filterInput.value.trim();
      applyFilters();
    });
    filterInput.addEventListener("keydown", e => {
      if (e.key === "Enter") btnFilter.click();
    });
    // キーワード入力中はリアルタイムにフィルタ
    filterInput.addEventListener("input", () => {
      filterKeyword = filterInput.value.trim();
      applyFilters();
    });
  }

  // ステータスチェックボックス変更時に即時フィルタ
  statusCheckboxes.forEach(cb => {
    cb.addEventListener("change", applyFilters);
  });
}

btnLoadMore.addEventListener("click", () => loadTickets(false));

// ── Sort ───────────────────────────────────────────────────────────────────
function bindSortControl() {
  if (!sortSelect) return;

  sortSelect.addEventListener("change", () => {
    sortOrder = sortSelect.value;
    renderTicketList();
  });
}

// ── Auto-refresh (1 分ごとに時間表示を再描画) ──────────────────────────────
setInterval(() => {
  if (loadedTickets.length > 0) {
    renderTicketList();
  }
}, 60000);

// ── Init ───────────────────────────────────────────────────────────────────
function initialize() {
  bindHandoffControls();
  bindReplyControl();
  bindFilterControls();
  bindSortControl();
  loadProvider();
  loadTickets(true);
  loadInquiryTypes();
}

document.addEventListener("DOMContentLoaded", initialize, { once: true });
