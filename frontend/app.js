/**
 * Helpdesk Support – vanilla JS frontend
 * API base URL can be overridden by window.API_BASE_URL (useful for dev with Vite proxy).
 * All DOM writes use textContent / createElement to prevent XSS.
 */

const API_BASE = (window.API_BASE_URL || "http://127.0.0.1:8000") + "/api/v1";
const STATUS_TABS = ["未対応", "対応中", "完了", "すべて"];
const PRIORITY_CLASS = { "高": "prio-high", "中": "prio-mid", "低": "prio-low" };

// ── State ──────────────────────────────────────────────────────────────────
let tickets = [];          // 全チケット（クライアント側で絞り込む）
let statusTab = "未対応";
let currentTicket = null;
let drafts = {};           // { customer: string, forward: string|null }
let draftTab = "customer";

const $ = id => document.getElementById(id);
const statusTabs = $("statusTabs"), ticketList = $("ticketList");
const sortKey = $("sortKey"), sortDir = $("sortDir");
let sortDesc = true;  // 降順: 受付日時なら新しい順、緊急度なら高い順
sortKey.addEventListener("change", () => renderList());
sortDir.addEventListener("click", () => {
  sortDesc = !sortDesc;
  sortDir.textContent = sortDesc ? "降順 ↓" : "昇順 ↑";
  renderList();
});
const PRIORITY_RANK = { "高": 0, "中": 1, "低": 2 };
const noSelection = $("noSelection"), ticketDetail = $("ticketDetail");
const draftSection = $("draftSection"), loadingBox = $("loadingBox");
const btnDraft = $("btnDraft"), errorBox = $("errorBox");
const draftText = $("draftText"), draftTabs = $("draftTabs");
const inquiryForm = $("inquiryForm"), formInquiry = $("formInquiry");

// ── Utilities ──────────────────────────────────────────────────────────────
function showError(msg) { errorBox.textContent = "エラー: " + msg; errorBox.classList.remove("hidden"); }
function clearError() { errorBox.classList.add("hidden"); }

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

function el(tag, className, text) {
  const e = document.createElement(tag);
  if (className) e.className = className;
  if (text != null) e.textContent = text;
  return e;
}

function setPriority(elem, priority) {
  const p = priority || "未判定";
  elem.textContent = p;
  elem.className = "prio " + (PRIORITY_CLASS[p] || "prio-none");
}

function scrollToEl(target) {
  const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  target.scrollIntoView({ behavior: reduce ? "auto" : "smooth", block: "start" });
}

function timeAgo(iso) {
  const min = Math.max(0, Math.floor((Date.now() - new Date(iso).getTime()) / 60000));
  if (min < 60) return `${min}分前`;
  if (min < 60 * 24) return `${Math.floor(min / 60)}時間前`;
  return `${Math.floor(min / 1440)}日前`;
}

function formatReceived(iso) {
  const d = new Date(iso);
  const pad = n => String(n).padStart(2, "0");
  return `${d.getMonth() + 1}/${d.getDate()} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

// ── Provider ───────────────────────────────────────────────────────────────
const PROVIDER_LABEL = { mock: "Mock", watsonx: "watsonx.ai", openai_compatible: "OpenAI互換", local: "ローカル" };

async function loadProvider() {
  const badge = $("providerBadge");
  try {
    const p = await apiFetch("/health/providers");
    const llm = PROVIDER_LABEL[p.llm.provider] || p.llm.provider;
    const emb = PROVIDER_LABEL[p.embedding.provider] || p.embedding.provider;
    badge.textContent = llm === emb ? `接続先: ${llm}` : `LLM: ${llm} / 埋め込み: ${emb}`;
    badge.title = `LLM: ${p.llm.model || "—"}\n埋め込み: ${p.embedding.model || "—"}`;
    // mock が含まれる場合は、実環境ではないことが分かるようにする
    badge.classList.toggle("is-mock", p.llm.provider === "mock" || p.embedding.provider === "mock");
  } catch (_) {
    badge.textContent = "接続先を取得できません";
  }
}

// ── Ticket list ────────────────────────────────────────────────────────────
async function loadTickets() {
  // shortcut: 全件を取得してクライアント側で絞り込む。数千件を超えるならサーバー側の絞り込みに戻す
  const all = [];
  let cursor = null;
  try {
    do {
      const params = new URLSearchParams({ limit: "100" });
      if (cursor) params.set("cursor", cursor);
      const data = await apiFetch("/tickets?" + params.toString());
      all.push(...data.items);
      cursor = data.next_cursor;
    } while (cursor);
    tickets = all;
    renderTabs();
    renderList();
  } catch (e) {
    showError("問い合わせ一覧の取得に失敗しました: " + e.message);
  }
}

function renderTabs() {
  statusTabs.textContent = "";
  STATUS_TABS.forEach(name => {
    const count = name === "すべて" ? tickets.length : tickets.filter(t => t.status === name).length;
    const b = el("button", null, name);
    b.type = "button";
    b.setAttribute("role", "tab");
    b.setAttribute("aria-selected", String(name === statusTab));
    b.appendChild(el("span", "count", String(count)));
    b.addEventListener("click", () => { statusTab = name; renderTabs(); renderList(); });
    statusTabs.appendChild(b);
  });
}

function renderList() {
  ticketList.textContent = "";
  const visible = tickets.filter(t => statusTab === "すべて" || t.status === statusTab);
  const time = t => new Date(t.created_at).getTime();
  const dir = sortDesc ? -1 : 1;
  if (sortKey.value === "priority") {
    // 降順=高→中→低、昇順=低→中→高。未判定はどちらでも最後。同じ緊急度は古いものから（待たせている順）
    const level = t => PRIORITY_RANK[t.priority];
    visible.sort((a, b) => (level(a) === undefined) - (level(b) === undefined)
      || dir * (level(b) - level(a)) || time(a) - time(b));
  } else {
    visible.sort((a, b) => dir * (time(a) - time(b)));
  }
  if (visible.length === 0) {
    ticketList.appendChild(el("li", "placeholder", "この状態の問い合わせはありません"));
    return;
  }
  visible.forEach(t => {
    const li = el("li");
    const b = el("button", "ticket-item" + (currentTicket?.ticket_id === t.ticket_id ? " active" : ""));
    b.type = "button";
    b.dataset.id = t.ticket_id;

    const row = el("div", "row");
    const prio = el("span");
    setPriority(prio, t.priority);
    row.append(prio, el("span", "t-id", t.ticket_id),
      el("span", "t-ago", t.status === "完了" ? "完了" : timeAgo(t.created_at)));

    const sub = el("div", "t-sub");
    sub.appendChild(el("span", null, t.status));
    if (t.has_attachment) sub.appendChild(el("span", null, "写真あり"));
    if (t.notes) sub.appendChild(el("span", null, "備考あり"));

    b.append(row, el("div", "t-title", t.title), sub);
    b.addEventListener("click", () => selectTicket(t));
    li.appendChild(b);
    ticketList.appendChild(li);
  });
}

// ── Ticket detail ──────────────────────────────────────────────────────────
function renderHeader(t) {
  $("detailId").textContent = t.ticket_id;
  renderStatusSwitch(t);
  setPriority($("detailPriority"), t.priority);
  $("detailPriority").textContent = "緊急度 " + (t.priority || "未判定");
  $("detailReceived").textContent = `受付 ${formatReceived(t.created_at)}（${timeAgo(t.created_at)}）`;
}

// ステータスの切り替え（アプリ内だけで変わる。スプシには書き戻さない）
function renderStatusSwitch(t) {
  const box = $("statusSwitch");
  box.textContent = "";
  STATUS_TABS.filter(s => s !== "すべて").forEach(name => {
    const b = el("button", null, name);
    b.type = "button";
    b.setAttribute("role", "radio");
    b.setAttribute("aria-checked", String(t.status === name));
    b.addEventListener("click", () => changeStatus(name));
    box.appendChild(b);
  });
}

async function changeStatus(name) {
  const t = currentTicket;
  if (!t || t.status === name) return;
  clearError();
  try {
    const updated = await apiFetch("/tickets/" + t.ticket_id, {
      method: "PATCH",
      body: JSON.stringify({ version: t.version, status: name }),
    });
    tickets = tickets.map(x => (x.ticket_id === updated.ticket_id ? updated : x));
    if (currentTicket?.ticket_id === updated.ticket_id) {
      currentTicket = updated;
      renderHeader(updated);
    }
    renderTabs();
    renderList();
    $("statusResult").textContent = "反映中";
    $("statusResult").textContent = await pushToSheet(updated.ticket_id);
  } catch (e) {
    // 409 は別の画面などで先に更新された場合。最新を読み直してもらう
    showError("ステータスを変更できませんでした: " + e.message);
  }
}

// ── スプシへの書き戻し（担当者が確定した分類・ステータスだけ） ─────────────────
const FIELD_LABEL = { category: "カテゴリ", priority: "緊急度", handling_type: "対応区分",
                      assigned_team: "担当", faq_id: "FAQ番号", status: "ステータス" };

async function pushToSheet(ticketId) {
  try {
    const r = await apiFetch(`/tickets/${ticketId}/sheet`, { method: "POST" });
    if (r.result === "disabled") return "";
    if (r.result === "not_found") return "スプシにこの受付番号が無いため、アプリにだけ反映しました";
    if (r.rejected.length) {
      return "スプシに反映できなかった項目: " + r.rejected.map(k => FIELD_LABEL[k] || k).join("、")
        + "（スプシの選択肢にない値です）";
    }
    return "スプシにも反映しました";
  } catch (e) {
    return "アプリには反映しました。スプシへの反映に失敗しました: " + e.message;
  }
}

function selectTicket(ticket) {
  currentTicket = ticket;
  $("statusResult").textContent = "";
  clearError();
  inquiryForm.classList.add("hidden");
  $("reportPanel").classList.add("hidden");
  ticketList.querySelectorAll(".ticket-item").forEach(b => b.classList.toggle("active", b.dataset.id === ticket.ticket_id));

  renderHeader(ticket);
  fillClassFields(ticket);
  currentSuggestion = null;
  $("detailTitle").textContent = ticket.title;
  // 氏名は表示のみ（textContent）。検索・回答案生成へは渡さない
  $("detailCustomer").textContent = ticket.customer_name || "—";
  $("detailProduct").textContent = ticket.product_name || "—";
  $("detailDesc").textContent = ticket.description;
  // 注文番号は担当者が注文管理システムで調べるために表示する（LLM・検索には渡さない）
  $("detailOrder").textContent = ticket.order_number || "なし";
  $("detailEmail").textContent = ticket.customer_email || "なし";
  // 元メール（Gmail）へのリンク。サーバー側で mail.google.com の https だけに絞っている
  const mailLink = $("detailMailLink");
  mailLink.classList.toggle("hidden", !ticket.original_mail_url);
  if (ticket.original_mail_url) mailLink.href = ticket.original_mail_url;
  // 備考（スプシの備考欄）。表示のみで、検索・回答案生成へは渡さない
  // 写真があるのにリンクが無い（Excel から取り込んだチケットなど）ときだけ知らせる
  $("photoNote").classList.toggle("hidden",
    !(ticket.has_attachment && !(ticket.attachment_file_ids || []).length));

  renderPhotos(ticket.attachment_file_ids || []);
  loadRelated(ticket);
  loadSimilar(ticket);

  draftSection.classList.add("hidden");
  loadingBox.classList.add("hidden");
  btnDraft.classList.remove("hidden");
  btnDraft.disabled = false;
  noSelection.classList.add("hidden");
  ticketDetail.classList.remove("hidden");
}

// ── Photos（Google ドライブの添付写真。ブラウザのGoogleログインの権限で表示する） ──
const DRIVE_ID_RE = /^[A-Za-z0-9_-]{10,100}$/;

function renderPhotos(ids) {
  const box = $("detailPhotos");
  box.textContent = "";
  const valid = ids.filter(id => DRIVE_ID_RE.test(id));
  box.classList.toggle("hidden", valid.length === 0);
  valid.forEach((id, i) => {
    const a = el("a", "photo");
    a.href = `https://drive.google.com/file/d/${id}/view`;
    a.target = "_blank";
    a.rel = "noopener noreferrer";
    const img = el("img");
    img.src = `https://drive.google.com/thumbnail?id=${id}&sz=w480`;
    img.alt = `添付写真 ${i + 1}`;
    img.loading = "lazy";
    img.referrerPolicy = "no-referrer";
    // 見る権限がない（別アカウントなど）ときは、ドライブで開くリンクだけにする
    img.addEventListener("error", () => a.replaceChildren(el("span", "photo-fallback", `写真 ${i + 1} をドライブで開く`)));
    a.appendChild(img);
    box.appendChild(a);
  });
}

// ── Related documents（FAQ・分類基準。開いた時点で表示する） ──────────────────
// 検索結果の本文は「タイトル 質問: … 回答: … 窓口対応: …」の形なので、担当者に要る部分だけにする
function summarizeDoc(c) {
  let s = (c.snippet || "").trim();
  if (c.title && s.startsWith(c.title)) s = s.slice(c.title.length).trim();
  const faq = s.match(/回答:\s*(.*?)(?:\s*窓口対応:\s*(.*))?$/);
  if (faq) return { body: faq[1], tag: faq[2] ? `窓口対応: ${faq[2]}` : "" };
  const route = s.match(/対応先:\s*(\S+)/);
  return { body: s, tag: route ? `対応先: ${route[1]}` : "" };
}

function renderSourceList(list, items) {
  list.textContent = "";
  items.forEach(c => {
    const { body, tag } = summarizeDoc(c);
    const li = el("li");
    const head = el("div", "s-head");
    const source = (c.source || "").split("#")[0].replace(/\.xlsx$/, "");
    const score = c.score != null ? `  類似度 ${c.score.toFixed(2)}` : "";
    const faqId = (c.document_id || "").startsWith("faq:") ? c.document_id.slice(4) : "";
    head.append(el("span", "s-title", (faqId ? faqId + "  " : "") + (c.title || "")), el("span", "s-source", source + score));
    li.append(head, el("div", "s-snippet", body));
    const foot = el("div", "s-foot");
    if (tag) foot.appendChild(el("span", "chip", tag));
    if (faqId) foot.appendChild(useFaqButton(faqId));
    if (foot.childNodes.length) li.appendChild(foot);
    list.appendChild(li);
  });
}

// 回答の根拠にする資料（過去の問い合わせは「似た過去の問い合わせ」に分けて出す）
const ANSWER_DOC_TYPES = ["faq", "classification_rule", "priority_rule"];

function ticketQuery(ticket) {
  // 個人情報は送らない。お客様が選ぶ種類はあてにならないので、商品名と本文だけで探す
  return [ticket.product_name, ticket.description].filter(Boolean).join(" ").slice(0, 4000);
}

async function loadRelated(ticket) {
  const list = $("relatedList"), status = $("relatedStatus");
  list.textContent = "";
  status.textContent = "探しています";
  status.classList.remove("hidden");
  const query = ticketQuery(ticket);
  try {
    const data = await apiFetch("/search", { method: "POST", body: JSON.stringify({ query, top_k: 3, document_types: ANSWER_DOC_TYPES }) });
    if (currentTicket?.ticket_id !== ticket.ticket_id) return;  // 別のチケットへ移った
    renderSourceList(list, data.items);
    status.textContent = data.items.length ? "" : "関連する FAQ・分類基準は見つかりませんでした";
    status.classList.toggle("hidden", data.items.length > 0);
  } catch (e) {
    if (currentTicket?.ticket_id !== ticket.ticket_id) return;
    status.textContent = "関連文書を取得できませんでした: " + e.message;
  }
}

// ── Similar inquiries（回答案とは別の機能。開いた時点で表示する） ─────────────
// 過去の問い合わせ（past_case）の本文は「問い合わせ: … カテゴリ: … 対応区分: … FAQ番号: … 備考: …」の形
function parsePastCase(c) {
  const pick = key => (c.snippet.match(new RegExp(key + ":\\s*([^\\n]*)")) || [])[1]?.trim() || "";
  return {
    ticket_id: c.document_id.replace(/^past_case:/, ""),
    date: (c.source.match(/_(\d{4})_(\d{2})\.xlsx/) || []).slice(1).join("/"),
    description: pick("問い合わせ") || c.title,
    category: pick("カテゴリ"), handling_type: pick("対応区分"), faq_id: pick("FAQ番号"),
    notes: pick("備考"), score: c.score,
  };
}

async function loadSimilar(ticket) {
  renderSimilar({ note: "", items: [] });
  try {
    // 重複除去のため多めに取得し、自分自身・同一内容を除外してから上位5件に絞る
    const data = await apiFetch("/search", { method: "POST",
      body: JSON.stringify({ query: ticketQuery(ticket), top_k: 20, document_types: ["past_case"] }) });
    if (currentTicket?.ticket_id !== ticket.ticket_id) return;
    const seen = new Set();
    const items = data.items
      .map(parsePastCase)
      .filter(m => {
        // 自分自身を除外
        if (m.ticket_id === ticket.ticket_id) return false;
        // 同じ問い合わせで扱い（カテゴリ・対応区分・FAQ番号）も同じものだけを重複とみなす。扱いが違う例は残す
        const key = [m.description.trim(), m.category, m.handling_type, m.faq_id].join("|");
        if (seen.has(key)) return false;
        seen.add(key);
        return true;
      })
      .slice(0, 5);
    renderSimilar({ note: "", items });
  } catch (e) {
    if (currentTicket?.ticket_id !== ticket.ticket_id) return;
    renderSimilar({ note: "似た過去の問い合わせを取得できませんでした: " + e.message, items: [] });
  }
}

function renderSimilar(result) {
  const list = $("similarList"), note = $("similarNote");
  list.textContent = "";
  note.textContent = result.note || "";
  note.classList.toggle("hidden", !result.note);
  $("similarEmpty").classList.toggle("hidden", result.items.length > 0);
  result.items.forEach(m => {
    const li = el("li");
    const row = el("div", "row");
    row.append(el("span", "meta-text", `${m.ticket_id}  ${m.date || ""}`),
      el("span", "meta-text", m.score != null ? `類似度 ${m.score.toFixed(2)}` : ""));
    li.append(row, el("div", null, m.description),
      el("div", "meta-text", [m.category, m.handling_type, m.assigned_team, m.faq_id].filter(Boolean).join(" ／ ")));
    if (m.notes) li.appendChild(el("div", "meta-text", "備考: " + m.notes));
    list.appendChild(li);
  });
}

// ── Draft answer ───────────────────────────────────────────────────────────
btnDraft.addEventListener("click", async () => {
  if (!currentTicket) return;
  const ticket = currentTicket;
  clearError();
  btnDraft.disabled = true;
  btnDraft.classList.add("hidden");
  draftSection.classList.add("hidden");
  loadingBox.classList.remove("hidden");
  scrollToEl(loadingBox);

  try {
    const data = await apiFetch("/answers/draft", {
      method: "POST",
      body: JSON.stringify({ ticket_id: ticket.ticket_id, top_k: 5 }),
    });
    if (currentTicket !== ticket) return;  // 生成中に別のチケットへ移った
    renderDraft(ticket, data);
    loadingBox.classList.add("hidden");
    draftSection.classList.remove("hidden");
    scrollToEl(draftSection);
  } catch (e) {
    loadingBox.classList.add("hidden");
    btnDraft.classList.remove("hidden");
    showError("回答案の生成に失敗しました: " + e.message);
  } finally {
    btnDraft.disabled = false;
  }
});

function handlingText(s) {
  if (!s) return "判断できませんでした";
  if (s.handling_type === "専門部署へ引き継ぎ" && s.assigned_team) return `${s.assigned_team}へ回す`;
  if (s.handling_type === "FAQで回答") return "窓口で回答する";
  return s.assigned_team || s.handling_type || "判断できませんでした";
}

function renderDraft(ticket, data) {
  // AIの判断
  const s = data.classification_suggestion || null;
  $("aiHandling").textContent = handlingText(s);
  setPriority($("aiPriority"), s?.priority);
  $("aiReason").textContent = s?.priority_reason || "";
  currentSuggestion = s;
  $("aiCategory").textContent =
    [s?.category, s?.handling_type, s?.assigned_team, s?.faq_id].filter(Boolean).join(" ／ ") || "提案なし";
  // AIが提案したFAQの中身もその場で見られるようにする
  renderFaqBox($("aiFaq"), s?.faq_id || "", "AIが提案したFAQ：");
  $("btnApplySuggestion").disabled = !s;
  $("applyResult").textContent = "";

  // 送る前に確認すること
  const checks = (Array.isArray(data.missing_information) ? data.missing_information : [])
    .filter(x => typeof x === "string" && x.trim());
  const list = $("checkList");
  list.textContent = "";
  checks.forEach((text, i) => {
    const li = el("li");
    const label = el("label");
    const box = el("input");
    box.type = "checkbox";
    box.id = `check-${i}`;
    box.addEventListener("change", updateCheckCount);
    label.append(box, el("span", null, text));
    li.appendChild(label);
    list.appendChild(li);
  });
  $("checkBox").classList.toggle("hidden", checks.length === 0);
  updateCheckCount();

  // 下書き（お客様への回答 ／ 担当部署への転送文）
  const greeting = ticket.customer_name ? `${ticket.customer_name} 様\n\n` : "お客様\n\n";
  drafts = {
    customer: `件名：Re: ${ticket.product_name ? `${ticket.product_name}についてのお問い合わせ` : "お問い合わせの件"}\n\n${greeting}${data.draft_answer || ""}\n\n---\n問い合わせ窓口担当\n`,
    forward: data.forward_draft ? buildForward(ticket, s, data.forward_draft) : null,
  };
  draftTab = "customer";
  renderDraftTabs(s);

  // 参照した資料
  const cites = data.citations || [];
  $("refsSummary").textContent = `参照した資料（${cites.length}件）`;
  renderSourceList($("citationList"), cites);

  const meta = data.metadata || {};
  $("draftMeta").textContent = `Model: ${meta.model || "—"} ／ Request ID: ${meta.request_id || "—"}`;
}

// 転送文: 本文だけ LLM が書き、件名・受付番号・注文番号などはチケットのデータから機械的に付ける
// （注文番号などは LLM に渡していないので、ここで画面側が足す）
function buildForward(ticket, s, body) {
  const team = s?.assigned_team || "担当部署";
  const prio = s?.priority ? `（緊急度 ${s.priority}）` : "";
  const head = (ticket.title || "").split(": ").pop();
  return [
    `件名：【転送】${ticket.ticket_id} ${head}${prio}`,
    "",
    `${team}さま`,
    "",
    "お疲れさまです。窓口です。以下の問い合わせの対応をお願いします。",
    "",
    body.trim(),
    "",
    `受付番号: ${ticket.ticket_id} ／ 受付: ${formatReceived(ticket.created_at)}`,
    `商品: ${ticket.product_name || "—"} ／ 注文番号: ${ticket.order_number || "なし"}`,
    `写真: ${ticket.has_attachment ? "あり（管理シートの添付画像を参照）" : "なし"}`,
    "",
    "窓口",
    "",
  ].join("\n");
}

function updateCheckCount() {
  const boxes = [...$("checkList").querySelectorAll("input")];
  $("checkCount").textContent = `${boxes.filter(b => b.checked).length} / ${boxes.length} 完了`;
}

function renderDraftTabs(s) {
  draftTabs.textContent = "";
  const tabs = [{ key: "customer", label: drafts.forward ? "お客様への一次回答" : "お客様への回答" }];
  if (drafts.forward) tabs.push({ key: "forward", label: `${s?.assigned_team || "担当部署"}への転送文` });
  tabs.forEach(tab => {
    const b = el("button", null, tab.label);
    b.type = "button";
    b.setAttribute("role", "tab");
    b.setAttribute("aria-selected", String(tab.key === draftTab));
    b.addEventListener("click", () => {
      drafts[draftTab] = draftText.value;  // 編集した内容を残す
      draftTab = tab.key;
      renderDraftTabs(s);
    });
    draftTabs.appendChild(b);
  });
  draftText.value = drafts[draftTab] || "";
  $("draftNote").textContent = draftTab === "forward"
    ? "社内向けの転送文です。担当部署へそのまま転送できます"
    : "お客様へ送る文面です。自動では送信されません。内容を確認してから使ってください";
  $("btnCopy").textContent = "コピー";
}

$("btnCopy").addEventListener("click", async () => {
  try {
    await navigator.clipboard.writeText(draftText.value);
    $("btnCopy").textContent = "コピーしました";
  } catch (_) {
    draftText.select();
    $("btnCopy").textContent = "選択しました（Cmd+C でコピー）";
  }
});

// ── Classification ──────────────────────────────────────────────────────────
// 分類を直して保存するのは「分類」の枠だけ。AIの提案は「この分類を使う」でその枠に入れ、人が確認して保存する
const fields = () => [...document.querySelectorAll("#classFields [data-field]")];
let currentSuggestion = null;

// 「分類」の枠を、チケットに今入っている値にする
function fillClassFields(ticket) {
  fields().forEach(f => { f.value = ticket[f.dataset.field] || ""; });
  setNotesOpen(!!ticket.notes);
  updateSaveButton();
  showFaqPreview();
  $("classResult").textContent = "";
}

// 今の値から変わった項目だけ。空欄は送らない（値を消すことはできない）
function changedFields(ticket) {
  const out = {};
  fields().forEach(f => {
    if (f.dataset.field === "notes") {
      const v = f.value.trim();
      if (v !== (ticket.notes || "")) out.notes = v;  // 空にしたら「消す」
      return;
    }
    if (f.value && f.value !== (ticket[f.dataset.field] || "")) out[f.dataset.field] = f.value;
  });
  return out;
}

function updateSaveButton() {
  $("btnSaveClass").disabled = !currentTicket || Object.keys(changedFields(currentTicket)).length === 0;
}

// 選択肢はマスタ（スプシのプルダウンと同じ値）から作る。FAQ番号は質問も添えて選びやすくする
// ── 備考（担当者のメモ。空なら閉じておき、書いてあれば最初から見せる） ──────
function setNotesOpen(open) {
  $("notesWrap").classList.toggle("hidden", !open);
  $("btnNotesOpen").classList.toggle("hidden", open);
}
$("btnNotesOpen").addEventListener("click", () => { setNotesOpen(true); $("classNotes").focus(); });

// ── FAQ（番号を選ぶときに、回答の中身を見て確かめられるようにする） ──────────
let faqItems = [];
const faqSelect = () => document.querySelector('#classFields [data-field="faq_id"]');

// 「この番号を使う」：分類の枠のFAQ番号に入れるだけ（保存は「分類を保存」で）
function useFaqButton(faqId) {
  const b = el("button", "btn-link", "この番号を使う");
  b.type = "button";
  b.addEventListener("click", () => {
    if (!currentTicket) return;
    faqSelect().value = faqId;
    updateSaveButton();
    showFaqPreview();
    $("classResult").textContent = `${faqId} を入れました。確認して「分類を保存」を押してください`;
    scrollToEl($("classTitle").closest("section"));
  });
  return b;
}

function renderFaqBox(box, faqId, label = "") {
  const f = faqItems.find(x => x.faq_id === faqId);
  box.classList.toggle("hidden", !f);
  if (!f) return;
  box.replaceChildren(
    el("div", "fp-head", `${label}${f.faq_id}  ${f.faq_question}`),
    el("div", "fp-answer", f.faq_answer),
    el("div", "meta-text", [f.category, f.completion_policy ? "窓口対応: " + f.completion_policy : ""].filter(Boolean).join(" ／ ")));
}
const showFaqPreview = () => renderFaqBox($("faqPreview"), faqSelect().value);

function renderFaqList() {
  const cat = $("faqCategory").value, q = $("faqSearch").value.trim();
  const hits = faqItems.filter(f => (!cat || f.category === cat) &&
    (!q || [f.faq_id, f.faq_question, f.faq_answer].some(t => (t || "").includes(q))));
  $("faqCount").textContent = `${hits.length} / ${faqItems.length}件`;
  $("faqList").replaceChildren(...hits.map(f => {
    const li = el("li");
    li.append(el("div", "fp-head", `${f.faq_id}  ${f.faq_question}`), el("div", "fp-answer", f.faq_answer));
    const foot = el("div", "s-foot");
    foot.appendChild(el("span", "chip", [f.category, f.completion_policy ? "窓口対応: " + f.completion_policy : ""].filter(Boolean).join(" ／ ")));
    foot.appendChild(useFaqButton(f.faq_id));
    li.appendChild(foot);
    return li;
  }));
  if (!hits.length) $("faqList").appendChild(el("li", "placeholder", "当てはまるFAQはありません"));
}

// 一覧の中の「閉じる」と Esc で閉じる（見出しのボタンでも開け閉めできる）
function setFaqPanel(open) {
  $("faqPanel").classList.toggle("hidden", !open);
  $("btnFaqList").setAttribute("aria-expanded", String(open));
  if (open) { renderFaqList(); $("faqSearch").focus(); }
}
$("btnFaqList").addEventListener("click", () => setFaqPanel($("faqPanel").classList.contains("hidden")));
$("btnFaqClose").addEventListener("click", () => { setFaqPanel(false); $("btnFaqList").focus(); });
$("faqPanel").addEventListener("keydown", e => { if (e.key === "Escape") { setFaqPanel(false); $("btnFaqList").focus(); } });
$("faqCategory").addEventListener("change", renderFaqList);
$("faqSearch").addEventListener("input", renderFaqList);

async function loadEditChoices() {
  for (const sel of document.querySelectorAll("#classFields select")) {
    sel.replaceChildren(new Option("未設定", ""));
    try {
      const data = await apiFetch("/masters/" + sel.dataset.master);
      if (sel.dataset.master === "faqs") {
        faqItems = data.items;
        const cats = [...new Set(faqItems.map(f => f.category).filter(Boolean))];
        $("faqCategory").replaceChildren(new Option("すべてのカテゴリ", ""), ...cats.map(c => new Option(c, c)));
      }
      data.items.forEach(item => {
        const value = item[sel.dataset.key];
        const text = sel.dataset.text ? `${value} ${item[sel.dataset.text]}` : value;
        sel.appendChild(new Option(text, value));
      });
    } catch (e) {
      showError("分類の選択肢の取得に失敗しました: " + e.message);
    }
  }
  if (currentTicket) fillClassFields(currentTicket);
  fields().forEach(f => f.addEventListener("input", () => {
    updateSaveButton();
    showFaqPreview();
    const clearing = currentTicket?.notes && !$("classNotes").value.trim();
    $("classResult").textContent = clearing ? "保存すると備考を消します" : "";
  }));
}

$("btnSaveClass").addEventListener("click", async () => {
  const t = currentTicket, result = $("classResult");
  if (!t) return;
  const changes = changedFields(t);
  if (Object.keys(changes).length === 0) return;
  result.textContent = "保存中";
  try {
    const updated = await apiFetch("/tickets/" + t.ticket_id,
      { method: "PATCH", body: JSON.stringify({ version: t.version, ...changes }) });
    tickets = tickets.map(x => (x.ticket_id === updated.ticket_id ? updated : x));
    currentTicket = updated;
    renderHeader(updated);
    renderList();
    fillClassFields(updated);
    result.textContent = "スプシに反映中";
    result.textContent = await pushToSheet(updated.ticket_id);
  } catch (e) {
    result.textContent = "保存できませんでした: " + e.message;
  }
});

// AIの提案を「分類」の枠に入れる（まだ保存しない）。提案が空の項目は今の値のまま
$("btnApplySuggestion").addEventListener("click", () => {
  const s = currentSuggestion;
  if (!s || !currentTicket) return;
  fields().forEach(f => {
    const v = s[f.dataset.field];
    if (v && [...(f.options || [])].some(o => o.value === v)) f.value = v;
  });
  updateSaveButton();
  showFaqPreview();
  const same = Object.keys(changedFields(currentTicket)).length === 0;
  $("classResult").textContent = same
    ? "AIの提案は今の分類と同じです。保存する必要はありません"
    : "AIの提案を入れました。確認して「分類を保存」を押してください";
  $("applyResult").textContent = same ? "今の分類と同じです" : "上の「分類」に入れました。まだ保存していません";
  scrollToEl($("classTitle").closest("section"));
});

// ── Inquiry form ───────────────────────────────────────────────────────────
const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;
const ORDER_RE = /^[A-Z0-9-]{1,40}$/;

async function loadInquiryTypes() {
  const box = $("inquiryTypes");
  box.textContent = "";
  try {
    const data = await apiFetch("/masters/inquiry-types");
    data.items.forEach(item => {
      const label = el("label");
      const radio = el("input");
      radio.type = "radio";
      radio.name = "inquiryType";
      radio.value = item.inquiry_type_name;
      label.append(radio, document.createTextNode(item.inquiry_type_name));
      box.appendChild(label);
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
    const v = field.querySelector("input,textarea").value.trim();
    if (type === "order") ok = v === "" || ORDER_RE.test(v);
    else {
      ok = v.length > 0;
      if (ok && type === "email") ok = EMAIL_RE.test(v);
    }
  }
  field.classList.toggle("invalid", !ok);
  return ok;
}

$("btnNewInquiry").addEventListener("click", () => {
  clearError();
  currentTicket = null;
  ticketList.querySelectorAll(".ticket-item").forEach(b => b.classList.remove("active"));
  noSelection.classList.add("hidden");
  ticketDetail.classList.add("hidden");
  $("reportPanel").classList.add("hidden");
  formInquiry.reset();
  formInquiry.classList.remove("hidden");
  $("inquiryDone").classList.add("hidden");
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
  // 受付番号・作成日時・ステータスはBackendが決定する。Browserからは送らない
  const payload = {
    customer_name: $("fName").value.trim(),
    customer_email: $("fEmail").value.trim(),
    order_number: $("fOrder").value.trim() || null,
    product_name: $("fProduct").value.trim() || null,
    inquiry_type: formInquiry.querySelector("input[name=inquiryType]:checked").value,
    description: $("fBody").value.trim(),
    has_attachment: $("fPhoto").files.length > 0,
  };
  const btn = $("btnSubmitInquiry");
  btn.disabled = true;
  try {
    const ticket = await apiFetch("/tickets", { method: "POST", body: JSON.stringify(payload) });
    $("doneTicketId").textContent = ticket.ticket_id;
    formInquiry.classList.add("hidden");
    $("inquiryDone").classList.remove("hidden");
    loadTickets();
  } catch (err) {
    showError("送信に失敗しました: " + err.message);
  } finally {
    btn.disabled = false;
  }
});

// ── Report ─────────────────────────────────────────────────────────────────
(function initReportControls() {
  const now = new Date();
  const yearSel = $("reportYear"), monthSel = $("reportMonth");
  for (let y = now.getFullYear(); y >= now.getFullYear() - 3; y--) {
    const o = el("option"); o.value = String(y); o.textContent = `${y}年`; yearSel.appendChild(o);
  }
  for (let m = 1; m <= 12; m++) {
    const o = el("option"); o.value = String(m); o.textContent = `${m}月`; monthSel.appendChild(o);
  }
  monthSel.value = String(now.getMonth() + 1);
})();

function renderReportList(ulId, items) {
  const ul = $(ulId);
  ul.textContent = "";
  if (!items.length) {
    ul.appendChild(el("li", "r-empty", "データなし"));
    return;
  }
  const max = items[0].count;
  items.forEach(item => {
    const li = el("li");
    const pct = max > 0 ? Math.round((item.count / max) * 100) : 0;
    const barWrap = el("div", "r-bar-wrap");
    const bar = el("div", "r-bar");
    bar.style.width = pct + "%";
    barWrap.appendChild(bar);
    li.append(el("span", "r-label", item.label), barWrap, el("span", "r-count", String(item.count)));
    ul.appendChild(li);
  });
}

$("btnLoadReport").addEventListener("click", async () => {
  const year = Number($("reportYear").value);
  const month = Number($("reportMonth").value);
  const status = $("reportStatus"), content = $("reportContent");
  status.textContent = "集計中…";
  content.classList.add("hidden");
  try {
    const data = await apiFetch(`/reports/summary?year=${year}&month=${month}`);
    $("reportTotal").textContent = `${year}年${month}月 合計 ${data.total} 件`;
    renderReportList("reportCategory", data.by_category);
    renderReportList("reportProduct", data.by_product);
    renderReportList("reportTeam", data.by_assigned_team);
    status.textContent = "";
    content.classList.remove("hidden");
  } catch (e) {
    status.textContent = "集計に失敗しました: " + e.message;
  }
});

$("btnReport").addEventListener("click", () => {
  clearError();
  currentTicket = null;
  ticketList.querySelectorAll(".ticket-item").forEach(b => b.classList.remove("active"));
  noSelection.classList.add("hidden");
  ticketDetail.classList.add("hidden");
  inquiryForm.classList.add("hidden");
  $("reportContent").classList.add("hidden");
  $("reportStatus").textContent = "";
  $("reportPanel").classList.remove("hidden");
});

// ── Init ───────────────────────────────────────────────────────────────────
loadProvider();
loadTickets();
loadInquiryTypes();
loadEditChoices();
