// Marjio web arayuzu — index.html'den bolunen modul.
// Klasik script: ust seviye let/const/fonksiyonlar dosyalar
// arasinda global kapsamda paylasilir; yukleme sirasi onemli.

let _journalEntries = [];
let _journalLimit = 25;   // M6: ilk görünüm 25 kayıt (+100'er açılır)
function _journalRow(e) {
  const diff = e.data?.diff;
  const body = diff
    ? `<details style="margin-top:4px"><summary style="cursor:pointer;color:var(--accent);font-size:11.5px">diff göster</summary>
         <pre class="diff-view">${escapeHtml(diff)}</pre></details>` : "";
  return `<div data-kind="${e.kind}" data-ts="${e.ts}"
    data-sum="${escapeHtml((e.summary || "").toLowerCase())}">[${new Date(e.ts * 1000).toLocaleString("tr-TR")}] <b>${e.kind}</b> — ${e.summary}${body}</div>`;
}
function _journalRange() {
  const dv = id => {
    const v = ($(id)?.value || "").trim();
    if (!v) return null;
    const d = new Date(v + "T00:00:00");
    return isNaN(d) ? null : d.getTime() / 1000;
  };
  const from = dv("#j-from");
  let to = dv("#j-to");
  if (to != null) to += 86399;   // gün sonu dahil
  return {from, to};
}
function _journalFilter() {
  const k = ($("#j-kind")?.value || "");
  const q = ($("#j-q")?.value || "").toLowerCase();
  const {from, to} = _journalRange();
  $$("#journal > div").forEach(d => {
    const ts = +d.dataset.ts || 0;
    const okK = !k || d.dataset.kind === k;
    const okQ = !q || d.dataset.sum.includes(q);
    const okFrom = from == null || ts >= from;
    const okTo = to == null || ts <= to;
    d.style.display = okK && okQ && okFrom && okTo ? "" : "none";
  });
}

function _journalResyncRange() {
  // Tarih aralığı yüklenen pencerenin dışına düşüyorsa daha fazla kayıt çek
  const {from} = _journalRange();
  const oldest = _journalEntries.length
    ? Math.min(..._journalEntries.map(e => e.ts || 0)) : Infinity;
  if (from != null && from < oldest && _journalLimit < 5000) {
    _journalLimit = Math.min(5000, Math.max(1000, _journalLimit * 5));
    renderGunluk();
    return true;
  }
  return false;
}

async function renderGunluk() {
  if (activeSec !== "gunluk") return;   // geç kalan render paneli ezmesin
  const p = $("#panel");
  const g = panelStart();
  p.innerHTML = '<div class="panel-section">Yükleniyor…</div>';
  try {
    const [j, st] = await Promise.all([
      api(`/api/journal?limit=${_journalLimit}`),
      api("/api/journal/stats?hours=168").catch(() => null)]);
    if (!panelAlive(g)) return;
    _journalEntries = j.entries || [];
    const kinds = [...new Set(_journalEntries.map(e => e.kind))].sort();
    const rows = _journalEntries.slice().reverse().map(_journalRow).join("")
      || '<small style="color:var(--text-dim)">Kayıt yok</small>';
    const moreBtn = _journalEntries.length >= _journalLimit
      ? `<button id="j-more" style="margin-top:8px;width:100%;font-size:12px">
           Daha fazla göster (+100)</button>` : "";
    // R6 — haftalık hata istatistiği (varsa)
    const stLine = st ? (() => {
      const pct = (st.error_rate * 100).toFixed(1);
      const top = (st.top_errors || []).slice(0, 3)
        .map(t => `${t.count}× ${t.summary.slice(0, 60)}`).join("\n");
      return `<div class="kv" style="font-size:11px" title="${escapeHtml(top)}">
        <span>Son ${Math.round(st.hours / 24)} gün</span>
        <b>${st.entries} kayıt · ${st.errors} hata (%${pct}) · ${st.policy_denials} politika reddi</b></div>`;
    })() : "";
    p.innerHTML = `<div class="panel-section"><h3>İşlem Günlüğü</h3>${stLine}
      <div style="display:flex;gap:6px;margin-bottom:6px">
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
      <div style="display:flex;gap:6px;align-items:center;margin-bottom:8px">
        <label style="font-size:11px;color:var(--text-dim);flex:none"
          for="j-from">Başlangıç</label>
        <input id="j-from" type="date" style="flex:1;min-width:0;font-size:11.5px">
        <label style="font-size:11px;color:var(--text-dim);flex:none"
          for="j-to">Bitiş</label>
        <input id="j-to" type="date" style="flex:1;min-width:0;font-size:11.5px">
      </div>
      <div id="journal">${rows}</div>${moreBtn}</div>`;
    $("#j-kind").onchange = _journalFilter;
    $("#j-q").oninput = _journalFilter;
    const onDate = () => { if (!_journalResyncRange()) _journalFilter(); };
    $("#j-from").onchange = onDate;
    $("#j-to").onchange = onDate;
    const jm = $("#j-more");
    if (jm) jm.onclick = () => { _journalLimit += 100; renderGunluk(); };
  } catch (e) { if (panelAlive(g)) p.innerHTML = "Günlük alınamadı: " + e; }
}
