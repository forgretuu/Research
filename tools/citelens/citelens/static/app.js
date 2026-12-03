"use strict";
const $ = (s) => document.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const api = async (path, opts = {}) => {
  const r = await fetch(path, opts);
  if (!r.ok) throw new Error((await r.text()) || r.status);
  return r.json();
};
const post = (path, body) => api(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });

const STATUS = { queued: ["待機中", "muted"], fetching: ["取得中…", "warn"], parsing: ["解析中…", "warn"], done: ["完了", "ok"], error: ["失敗", "err"] };
let lastSharedSig = "";
const openKeys = new Set();
let mergeSrc = null;

// ------------------------------------------------------------ input
const drop = $("#drop"), file = $("#file");
drop.onclick = () => file.click();
drop.ondragover = (e) => { e.preventDefault(); drop.classList.add("over"); };
drop.ondragleave = () => drop.classList.remove("over");
drop.ondrop = (e) => { e.preventDefault(); drop.classList.remove("over"); upload(e.dataTransfer.files); };
file.onchange = () => { upload(file.files); file.value = ""; };

async function upload(files) {
  const pdfs = [...files].filter((f) => f.type === "application/pdf" || f.name.toLowerCase().endsWith(".pdf"));
  if (!pdfs.length) return alert("PDFを選んでください");
  const fd = new FormData();
  pdfs.forEach((f) => fd.append("files", f));
  try { await api("/api/papers/upload", { method: "POST", body: fd }); } catch (e) { alert(e.message); }
  refresh();
}
$("#urlform").onsubmit = async (e) => {
  e.preventDefault();
  const urls = $("#urls").value.trim();
  if (!urls) return;
  await post("/api/papers/url", { urls });
  $("#urls").value = "";
  refresh();
};
$("#urls").onkeydown = (e) => { if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) $("#urlform").requestSubmit(); };

// ------------------------------------------------------------ papers
async function loadPapers() {
  const papers = await api("/api/papers");
  $("#paper-count").textContent = papers.length ? `(${papers.length})` : "";
  const tb = $("#papers tbody");
  if (!papers.length) { tb.innerHTML = `<tr><td colspan="6" class="empty">まだ論文がありません。PDFかURLを追加してください。</td></tr>`; return papers; }
  tb.innerHTML = papers.map((p) => {
    const [label, cls] = STATUS[p.status] || [p.status, ""];
    const isUrl = /^https?:|^\d{4}\.\d|^10\./.test(p.source || "");
    return `<tr>
      <td>${p.id}</td>
      <td>${p.status === "done" ? `<a href="/api/papers/${p.id}/pdf" target="_blank">${esc(p.title || p.source)}</a>` : esc(p.title || "")}
          ${isUrl || !p.title ? `<div class="src">${esc(p.source)}</div>` : ""}</td>
      <td class="${cls}" title="${esc(p.error || "")}">${label}${p.error ? `<div class="small">${esc(p.error)}</div>` : ""}</td>
      <td>${p.n_refs || ""}</td><td>${p.n_cites || ""}</td>
      <td style="white-space:nowrap">${p.status === "error" ? `<button class="link" data-retry="${p.id}">再試行</button>` : ""}
          <button class="link" data-del="${p.id}" title="削除">削除</button></td></tr>`;
  }).join("");
  return papers;
}
$("#papers").onclick = async (e) => {
  const del = e.target.dataset.del, retry = e.target.dataset.retry;
  if (del && confirm("この論文と解析結果を削除しますか？")) { await api(`/api/papers/${del}`, { method: "DELETE" }); lastSharedSig = ""; refresh(); }
  if (retry) { await post(`/api/papers/${retry}/retry`, {}); refresh(); }
};

// ------------------------------------------------------------ shared refs
function highlight(c) {
  const s = c.sentence || "";
  return esc(s.slice(0, c.mark_start)) + "<mark>" + esc(s.slice(c.mark_start, c.mark_end)) + "</mark>" + esc(s.slice(c.mark_end));
}
function renderGroup(g) {
  const meta = [g.authors, g.year, g.venue, g.doi && `doi:${g.doi}`, g.arxiv && `arXiv:${g.arxiv}`].filter(Boolean).map(esc).join(" · ");
  const purposes = {};
  g.papers.forEach((p) => p.cites.forEach((c) => c.purpose && (purposes[c.purpose] = (purposes[c.purpose] || 0) + 1)));
  const chips = g.locators.map((l) => `<span class="chip loc" title="参考文献内の参照箇所">📍${esc(l)}</span>`).join("") +
    Object.entries(purposes).map(([k, n]) => `<span class="chip purpose">${esc(k)}${n > 1 ? ` ×${n}` : ""}</span>`).join("");
  const body = g.papers.map((p) => `
    <div class="pp">
      <h4>${esc(p.paper_title)} <span class="muted small">${p.cites.length}箇所</span>
        <span class="spacer"></span>
        <button class="link small" data-merge="${p.ref_ids[0]}" data-label="${esc(p.raw || g.title)}">別文献と統合</button>
        <button class="link small" data-split="${p.ref_ids.join(",")}">この論文の分を分離</button></h4>
      ${p.raw ? `<p class="raw">${esc(p.raw)}</p>` : ""}
      ${p.cites.length ? p.cites.map((c) => `
        <div class="cite">${highlight(c)}
          <div class="tags">
            ${c.section ? `<span>節: ${esc(c.section)}</span>` : ""}
            ${c.page ? `<span>${c.page}ページ</span>` : ""}
            ${c.locator ? `<span class="warn">📍 参照箇所: ${esc(c.locator)}</span>` : ""}
            ${c.purpose ? `<span class="chip purpose" title="${esc(c.purpose_reason)}">${esc(c.purpose)}</span> <span>${esc(c.purpose_reason)}</span>` : ""}
          </div></div>`).join("") : `<p class="muted small">本文中の引用箇所は検出されませんでした（参考文献リストのみ）</p>`}
    </div>`).join("");
  return `<details class="group" data-key="${g.key}" ${openKeys.has(String(g.key)) ? "open" : ""}>
    <summary><span class="count">${g.n_papers}本</span>
      <span><span class="gtitle">${esc(g.title)}</span><br><span class="gmeta">${meta}</span> <span class="chips">${chips}</span></span>
    </summary><div class="gbody">${body}</div></details>`;
}
let groups = [];
function renderShared() {
  const q = $("#filter").value.trim().toLowerCase();
  const shown = groups.filter((g) => !q || `${g.title} ${g.authors} ${g.year}`.toLowerCase().includes(q));
  $("#shared-count").textContent = `(${shown.length})`;
  $("#shared").innerHTML = shown.length ? shown.map(renderGroup).join("")
    : `<div class="empty">${groups.length ? "該当なし" : "解析済みの論文が2本以上になると、共通して引用されている文献がここに出ます。"}</div>`;
}
async function loadShared(force = false) {
  const minp = $("#minp").value || 2;
  const data = await api(`/api/shared?min_papers=${minp}`);
  const sig = JSON.stringify(data);
  if (!force && sig === lastSharedSig) return;
  lastSharedSig = sig;
  groups = data.groups;
  renderShared();
}
$("#shared").addEventListener("toggle", (e) => {
  const k = e.target.dataset?.key; if (!k) return;
  e.target.open ? openKeys.add(k) : openKeys.delete(k);
}, true);
$("#minp").onchange = () => { lastSharedSig = ""; loadShared(); updateLinks(); };
$("#filter").oninput = renderShared;
function updateLinks() {
  const m = $("#minp").value || 2;
  $("#dl-csv").href = `/api/export.csv?min_papers=${m}`;
  $("#dl-md").href = `/api/export.md?min_papers=${m}`;
}

// ------------------------------------------------------------ merge / split
$("#shared").onclick = async (e) => {
  const t = e.target;
  if (t.dataset.split) {
    if (!confirm("この論文の参考文献を、このグループから外しますか？")) return;
    await post("/api/split", { ref_ids: t.dataset.split.split(",").map(Number) });
    lastSharedSig = ""; loadShared();
  }
  if (t.dataset.merge) {
    mergeSrc = Number(t.dataset.merge);
    $("#merge-src").textContent = t.dataset.label;
    $("#merge-q").value = ""; $("#merge-results").innerHTML = "";
    $("#merge-dlg").showModal(); $("#merge-q").focus();
  }
};
let mergeTimer;
$("#merge-q").oninput = () => {
  clearTimeout(mergeTimer);
  mergeTimer = setTimeout(async () => {
    const q = $("#merge-q").value.trim();
    if (q.length < 2) return;
    const rows = await api(`/api/refs/search?q=${encodeURIComponent(q)}`);
    $("#merge-results").innerHTML = rows.filter((r) => r.id !== mergeSrc).map((r) =>
      `<li data-id="${r.id}"><b>${esc(r.title || "(タイトル不明)")}</b> <span class="muted small">${esc(r.authors || "")} ${r.year || ""}<br>引用元: ${esc(r.paper_title)}</span></li>`).join("") || "<li class='muted'>なし</li>";
  }, 250);
};
$("#merge-results").onclick = async (e) => {
  const li = e.target.closest("li[data-id]"); if (!li) return;
  await post("/api/merge", { a: mergeSrc, b: Number(li.dataset.id) });
  $("#merge-dlg").close(); lastSharedSig = ""; loadShared();
};

// ------------------------------------------------------------ status / settings
async function loadStatus() {
  const s = await api("/api/status");
  $("#health").innerHTML =
    `<span class="dot ${s.grobid ? "ok" : "err"}">論文解析（GROBID）${s.grobid ? "稼働中" : "停止中"}</span>` +
    `<span class="dot ${s.ollama_models.length ? "ok" : "muted"}">ローカルLLM（ollama）${s.ollama_models.length ? "稼働中" : "停止中"}</span>`;
  const sel = $("#model");
  const opts = s.ollama_models.length ? s.ollama_models : [s.ollama_model];
  if (sel.options.length !== opts.length) sel.innerHTML = opts.map((m) => `<option>${esc(m)}</option>`).join("");
  if (document.activeElement !== sel) sel.value = s.ollama_model;
  $("#clf-on").checked = s.classify_enabled;
  $("#clf-state").className = "small muted";
  $("#clf-state").textContent = !s.classify_enabled ? "" : !s.ollama_models.length ? "ローカルLLMが起動していません（ターミナルで ollama serve）"
    : s.pending_classify ? `未分類 ${s.pending_classify} 件（共通文献の分から順に処理）` : "分類済み";
}
$("#clf-on").onchange = (e) => post("/api/settings", { classify_enabled: e.target.checked }).then(loadStatus);
$("#model").onchange = (e) => post("/api/settings", { ollama_model: e.target.value }).then(loadStatus);

async function refresh() {
  try { await Promise.all([loadPapers(), loadShared(), loadStatus()]); } catch (e) { console.error(e); }
}
updateLinks();
refresh();
setInterval(refresh, 3000);
