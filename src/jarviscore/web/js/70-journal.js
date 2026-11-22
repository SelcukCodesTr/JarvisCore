// JarvisCore web arayuzu — index.html'den bolunen modul.
// Klasik script: ust seviye let/const/fonksiyonlar dosyalar
// arasinda global kapsamda paylasilir; yukleme sirasi onemli.

let _journalEntries = [];
let _journalLimit = 150;
function _journalRow(e) {
  const diff = e.data?.diff;
  const body = diff
    ? `<details style="margin-top:4px"><summary style="cursor:pointer;color:var(--accent);font-size:11.5px">diff göster</summary>
         <pre class="diff-view">${escapeHtml(diff)}</pre></details>` : "";
  return `<div data-kind="${e.kind}" data-sum="${escapeHtml((e.summary||"").toLowerCase())}">[${new Date(e.ts*1000).toLocaleString("tr-TR")}] <b>${e.kind}</b> — ${e.summary}${body}</div>`;
}
function _journalFilter() {
  const k = ($("#j-kind")?.value || "");
  const q = ($("#j-q")?.value || "").toLowerCase();
  $$("#journal > div").forEach(d => {
    const okK = !k || d.dataset.kind === k;
    const okQ = !q || d.dataset.sum.includes(q);
    d.style.display = okK && okQ ? "" : "none";
  });
}
async function renderGunluk() {
  const p = $("#panel");
  p.innerHTML = '<div class="panel-section">Yükleniyor…</div>';
  try {
    const j = await api(`/api/journal?limit=${_journalLimit}`);
    _journalEntries = j.entries || [];
    const kinds = [...new Set(_journalEntries.map(e => e.kind))].sort();
    const rows = _journalEntries.slice().reverse().map(_journalRow).join("")
      || '<small style="color:var(--text-dim)">Kayıt yok</small>';
    const moreBtn = _journalEntries.length >= _journalLimit
      ? `<button id="j-more" style="margin-top:8px;width:100%;font-size:12px">
           Daha fazla göster (+300)</button>` : "";
    p.innerHTML = `<div class="panel-section"><h3>İşlem Günlüğü</h3>
      <div style="display:flex;gap:6px;margin-bottom:8px">
        <select id="j-kind" style="flex:1;min-width:0;padding:5px;border-radius:6px;
          border:1px solid var(--border);background:var(--bg);color:var(--text);
          font-size:12px">
          <option value="">tüm türler (${_journalEntries.length})</option>
          ${kinds.map(k => `<option value="${k}">${k} (${_journalEntries.filter(e=>e.kind===k).length})</option>`).join("")}
        </select>
        <input id="j-q" placeholder="ara…" style="flex:1;min-width:0;padding:5px 8px;
          border-radius:6px;border:1px solid var(--border);
          background:var(--bg);color:var(--text);font-size:12px">
      </div>
      <div id="journal">${rows}</div>${moreBtn}</div>`;
    $("#j-kind").onchange = _journalFilter;
    $("#j-q").oninput = _journalFilter;
    const jm = $("#j-more");
    if (jm) jm.onclick = () => { _journalLimit += 300; renderGunluk(); };
  } catch (e) { p.innerHTML = "Günlük alınamadı: " + e; }
}

