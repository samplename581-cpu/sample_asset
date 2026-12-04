const API_BASE = (window.API_BASE_URL || "") + "/api/v1";
const REFRESH_MS = 60000;
const WRAP_HEADERS = new Set(["問い合わせ内容（要約）", "備考", "対応メモ"]);

const sheetWrap = document.getElementById("sheetWrap");
const sheetFilter = document.getElementById("sheetFilter");
const btnReload = document.getElementById("btnReload");
const rowCount = document.getElementById("rowCount");
const readAt = document.getElementById("readAt");
const newCount = document.getElementById("newCount");
const sheetPath = document.getElementById("sheetPath");
const pendingNotice = document.getElementById("pendingNotice");
const errorBox = document.getElementById("errorBox");

let headers = [];
let rows = [];
let knownIds = null;
const newIds = new Set();

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text != null) node.textContent = text;
  return node;
}

function idIndex() { return headers.indexOf("受付番号"); }

function render() {
  const kw = sheetFilter.value.trim().toLowerCase();
  const shown = rows
    .map((cells, i) => ({ cells, line: i + 1 }))
    .filter(r => !kw || r.cells.join(" ").toLowerCase().includes(kw));

  const top = sheetWrap.scrollTop;
  const left = sheetWrap.scrollLeft;
  sheetWrap.textContent = "";
  if (!headers.length) {
    sheetWrap.appendChild(el("div", "sheet-empty", "管理シートがまだありません。問い合わせを受け付けると作られます。"));
    return;
  }
  const table = el("table", "sheet");
  const head = el("tr");
  head.appendChild(el("th", "rownum", "#"));
  headers.forEach(h => head.appendChild(el("th", null, h)));
  table.appendChild(el("thead")).appendChild(head);
  const body = el("tbody");
  const idx = idIndex();
  shown.forEach(({ cells, line }) => {
    const tr = el("tr", newIds.has(cells[idx]) ? "is-new" : null);
    tr.appendChild(el("td", "rownum", String(line)));
    cells.forEach((v, i) => tr.appendChild(el("td", WRAP_HEADERS.has(headers[i]) ? "wrap" : null, v)));
    body.appendChild(tr);
  });
  table.appendChild(body);
  sheetWrap.appendChild(table);
  if (!shown.length) sheetWrap.appendChild(el("div", "sheet-empty", "該当する行はありません"));
  sheetWrap.scrollTop = top;
  sheetWrap.scrollLeft = left;
}

async function load() {
  btnReload.disabled = true;
  try {
    const res = await fetch(API_BASE + "/sheet/rows");
    if (!res.ok) {
      const body = await res.json().catch(() => ({}));
      throw new Error(body.detail || `HTTP ${res.status}`);
    }
    const data = await res.json();
    const atBottom = sheetWrap.scrollHeight - sheetWrap.scrollTop - sheetWrap.clientHeight < 40;
    headers = data.headers;
    rows = data.rows;
    const firstLoad = knownIds === null;
    const idx = idIndex();
    const ids = rows.map(r => r[idx]);
    if (knownIds) ids.forEach(id => { if (!knownIds.has(id)) newIds.add(id); });
    knownIds = new Set(ids);

    rowCount.textContent = String(rows.length);
    readAt.textContent = data.read_at;
    sheetPath.textContent = data.output_path;
    sheetPath.title = "この画面は、このファイルの中身を読み込んで表示しています";
    newCount.textContent = newIds.size ? `新しく追加された行 ${newIds.size}件（青色）` : "";
    newCount.classList.toggle("hidden", newIds.size === 0);
    pendingNotice.textContent = data.pending_ids.length
      ? `Excel でファイルが開かれているため、${data.pending_ids.length}件（${data.pending_ids.slice(0, 5).join("、")}${data.pending_ids.length > 5 ? " ほか" : ""}）がまだ書き込まれていません。Excel を閉じると自動で反映されます。`
      : "";
    pendingNotice.classList.toggle("hidden", data.pending_ids.length === 0);
    errorBox.classList.add("hidden");
    render();
    if (firstLoad || (atBottom && newIds.size)) sheetWrap.scrollTop = sheetWrap.scrollHeight;
  } catch (e) {
    errorBox.textContent = "管理シートを読み込めませんでした: " + e.message;
    errorBox.classList.remove("hidden");
  } finally {
    btnReload.disabled = false;
  }
}

sheetFilter.addEventListener("input", render);
btnReload.addEventListener("click", load);
setInterval(load, REFRESH_MS);
load();
