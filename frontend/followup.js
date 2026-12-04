const API = (window.API_BASE_URL || "") + "/api/v1/public/followup";
const params = new URLSearchParams(location.search);
const ticketId = params.get("t") || "";
const token = params.get("k") || "";

const $ = (id) => document.getElementById(id);
const LINK_ERROR = "このページのURLが正しくないか、有効期限が切れています。お手数ですが、メールに記載のURLをもう一度お確かめください。";

function showError(msg) {
  $("error").textContent = msg;
  $("error").classList.remove("hidden");
}

function formatJST(iso) {
  return new Intl.DateTimeFormat("ja-JP", {
    timeZone: "Asia/Tokyo", year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hour12: false,
  }).format(new Date(iso));
}

async function init() {
  try {
    if (!ticketId || !token) throw new Error(LINK_ERROR);
    const res = await fetch(API + "?" + new URLSearchParams({ t: ticketId, k: token }).toString());
    if (!res.ok) throw new Error(LINK_ERROR);
    const info = await res.json();
    $("refId").textContent = info.ticket_id;
    $("refDate").textContent = formatJST(info.received_at);
    $("refType").textContent = info.inquiry_type || "—";
    $("formCard").classList.remove("hidden");
    $("body").focus();
  } catch (e) {
    showError(e.message);
  } finally {
    $("loading").classList.add("hidden");
  }
}

$("body").addEventListener("input", () => {
  $("countText").textContent = `${$("body").value.length} / 5000`;
});

$("form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const body = $("body").value.trim();
  if (!body) return;
  $("error").classList.add("hidden");
  $("submit").disabled = true;
  try {
    const res = await fetch(API, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ticket_id: ticketId, token, body }),
    });
    if (res.status === 404) throw new Error(LINK_ERROR);
    if (!res.ok) throw new Error("送信できませんでした。時間をおいてもう一度お試しください。");
    const data = await res.json();
    $("done").textContent = `${formatJST(data.received_at)} に受け付けました。担当者から改めてご連絡いたします。続けて送ることもできます。`;
    $("done").classList.remove("hidden");
    $("body").value = "";
    $("countText").textContent = "0 / 5000";
  } catch (e) {
    showError(e.message);
  } finally {
    $("submit").disabled = false;
  }
});

init();
