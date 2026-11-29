// Marjio web arayuzu — index.html'den bolunen modul.
// Klasik script: ust seviye let/const/fonksiyonlar dosyalar
// arasinda global kapsamda paylasilir; yukleme sirasi onemli.

let _journalEntries = [];    // yüklenen pencere — eskiden yeniye
let _journalExhausted = false;  // before_ts'den eski kayıt kalmadı
let _journalRendered = false;   // #journal DOM'u en az bir kez çizildi
const _J_PAGE = 100;            // sayfa başına kayıt
const _J_MAX_LOADED = 5000;     // güvenlik tavanı (eski davranışla aynı)

// tür → [ikon, renk]
const _J_KIND_META = {
  policy_decision: ["🔒", "#e8a13c"], security: ["🛡", "#e05c5c"],
  file_change: ["📝", "#6aa8ff"], approval: ["✅", "#57c785"],
  model: ["🧠", "#b78cff"], chat: ["💬", "#8b98a9"],
  system: ["⚙", "#8b98a9"], health: ["🩺", "#57c785"],
  error_pattern: ["⚠", "#e8a13c"], feedback: ["👍", "#57c785"],
  media: ["🎬", "#e05c9a"], agent: ["🤖", "#57c785"],
  tool: ["🔧", "#6aa8ff"], notify: ["🔔", "#e8a13c"],
  whatsapp: ["💚", "#25d366"], reminder: ["⏰", "#e8a13c"],
  procedure: ["🧬", "#b78cff"], memory: ["🧠", "#8b98a9"],
};
// hata sinyali — backend _journal_err_re/_journal_benign_re ile aynı
const _J_ERR_RE = /hata|error|fail|exception|traceback|not defined|çöktü|timeout|başarısız|failed/i;
const _J_BENIGN_RE = /adayı reddedildi|\[EK[Iİ]P|\[TAKIM|\[SWARM/i;
const _jIsErr = s => _J_ERR_RE.test(s || "") && !_J_BENIGN_RE.test(s || "");

let _journalIdx = {};   // entry_id → entry (satır detayı için)

function _journalSearchBlob(e) {
  // summary + data (diff hariç — devasa olabilir) küçük harfle
  const d = Object.assign({}, e.data || {});
  delete d.diff;
  let dj = "";
  try { dj = JSON.stringify(d); } catch (_) {}
  return ((e.summary || "") + " " + dj).toLowerCase().slice(0, 40000);
}

function _journalRow(e) {
  const diff = e.data?.diff;
  const body = diff
    ? `<details style="margin-top:4px"><summary style="cursor:pointer;color:var(--accent);font-size:11.5px">diff göster</summary>
         <pre class="diff-view">${escapeHtml(diff)}</pre></details>` : "";
  const meta = _J_KIND_META[e.kind] || ["•", "var(--text-dim)"];
  const kind = escapeHtml(e.kind || "?");
  const eid = escapeHtml(e.entry_id || "");
  const pid = e.data?.project_id ? escapeHtml(String(e.data.project_id)) : "";
  const actor = e.actor && e.actor !== "marjio"
    ? `<span class="j-actor" style="font-size:10px;color:var(--text-dim);border:1px solid var(--border);border-radius:6px;padding:0 4px">${escapeHtml(e.actor)}</span>` : "";
  const pbadge = pid
    ? `<span class="j-pid" title="proje: ${pid}" style="font-size:10px">📁</span>` : "";
  _journalIdx[e.entry_id || (e.ts + "|" + kind + "|" + (e.summary || ""))] = e;
  return `<div class="j-row" data-kind="${kind}" data-ts="${e.ts || 0}"
    data-eid="${eid}" data-pid="${pid}" data-err="${_jIsErr(e.summary) ? 1 : 0}"
    data-sum="${escapeHtml(_journalSearchBlob(e))}"
    style="cursor:pointer" title="ayrıntı için tıkla">
    [${new Date((e.ts || 0) * 1000).toLocaleString("tr-TR")}] <b style="color:${meta[1]}">${meta[0]} ${kind}</b>${actor}${pbadge} — ${escapeHtml(e.summary || "")}${body}</div>`;
}

function _journalToggleDetail(row) {
  const eid = row.dataset.eid;
  const next = row.nextElementSibling;
  if (next && next.classList.contains("j-detail")) {
    next.remove();
    return;
  }
  const e = _journalIdx[eid];
  if (!e) return;
  let js;
  try { js = JSON.stringify(e, null, 1); } catch (_) { js = "{}"; }
  if (js.length > 30000) js = js.slice(0, 30000) + "\n… (kısaltıldı)";
  const pre = document.createElement("pre");
  pre.className = "j-detail";
  pre.style.cssText = "font-size:10.5px;color:var(--text-dim);background:var(--bg);" +
    "border:1px solid var(--border);border-radius:6px;padding:6px 8px;" +
    "margin:2px 0 8px 14px;white-space:pre-wrap;word-break:break-all;max-height:300px;overflow:auto";
  pre.textContent = js;
  row.after(pre);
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
  const proj = ($("#j-proj")?.value || "");
  const errOnly = !!$("#j-err")?.checked;
  const {from, to} = _journalRange();
  $$("#journal > .j-row").forEach(d => {
    const ts = +d.dataset.ts || 0;
    const okK = !k || d.dataset.kind === k;
    const okQ = !q || d.dataset.sum.includes(q);
    const okP = !proj || d.dataset.pid === proj;
    const okE = !errOnly || d.dataset.err === "1";
    const okFrom = from == null || ts >= from;
    const okTo = to == null || ts <= to;
    d.style.display = okK && okQ && okP && okE && okFrom && okTo ? "" : "none";
    // detay satırı da eşini gizler/gösterir
    const det = d.nextElementSibling;
    if (det && det.classList.contains("j-detail"))
      det.style.display = d.style.display === "none" ? "none" : "";
  });
}

// Filtrelenmiş kayıtları döndürür (export için)
function _journalFiltered() {
  const k = ($("#j-kind")?.value || "");
  const q = ($("#j-q")?.value || "").toLowerCase();
  const proj = ($("#j-proj")?.value || "");
  const errOnly = !!$("#j-err")?.checked;
  const {from, to} = _journalRange();
  return _journalEntries.filter(e => {
    const ts = e.ts || 0;
    if (k && e.kind !== k) return false;
    if (q && !_journalSearchBlob(e).includes(q)) return false;
    if (proj && (e.data?.project_id || "") !== proj) return false;
    if (errOnly && !_jIsErr(e.summary)) return false;
    if (from != null && ts < from) return false;
    if (to != null && ts > to) return false;
    return true;
  });
}

function _journalExport() {
  const rows = _journalFiltered();
  const blob = new Blob([JSON.stringify({
    exported_at: new Date().toISOString(),
    note: "Yalnızca yüklenen kayıtlar — daha eskisi için 'daha eski' ile sayfalanır",
    count: rows.length, entries: rows}, null, 1)],
    {type: "application/json"});
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = `marjio-journal-${new Date().toISOString().slice(0, 10)}.json`;
  a.click();
  URL.revokeObjectURL(a.href);
  toast(`📥 ${rows.length} kayıt dışa aktarıldı`);
}

// tür dropdown + "daha eski" butonu + proje filtresi tazeleme
function _journalChrome() {
  const sel = $("#j-kind");
  if (sel) {
    const cur = sel.value;
    const kinds = [...new Set(_journalEntries.map(e => e.kind))].sort();
    sel.innerHTML =
      `<option value="">tüm türler (${_journalEntries.length} yüklü)</option>` +
      kinds.map(k => `<option value="${escapeHtml(k)}">${escapeHtml(k)} (${_journalEntries.filter(e => e.kind === k).length})</option>`).join("");
    sel.value = cur;
    sel.title = "Sayılar yüklenen kayıtları kapsar";
  }
  const psel = $("#j-proj");
  if (psel) {
    const cur = psel.value;
    const pids = [...new Set(_journalEntries
      .map(e => e.data?.project_id).filter(Boolean))].sort();
    psel.innerHTML = `<option value="">tüm projeler</option>` +
      pids.map(p => `<option value="${escapeHtml(p)}">${escapeHtml(p)}</option>`).join("");
    psel.style.display = pids.length ? "" : "none";
    psel.value = cur;
  }
  const host = $("#journal");
  let jm = $("#j-more");
  if (!_journalExhausted && host && _journalEntries.length) {
    if (!jm) {
      jm = document.createElement("button");
      jm.id = "j-more";
      jm.style.cssText = "margin-top:8px;width:100%;font-size:12px";
      jm.onclick = () => loadMoreJournal();
      host.after(jm);
    }
    jm.textContent = `Daha eski kayıtları yükle (+${_J_PAGE})`;
  } else if (jm) jm.remove();
}

// İmleçli sayfalama — before_ts'den eski sayfayı çekip SONA ekler
// (görüntü en-yeni-üstte; eski kayıtlar alta doğru birikir).
async function loadMoreJournal() {
  if (_journalExhausted || !_journalEntries.length) return;
  const jm = $("#j-more");
  if (jm) jm.disabled = true;
  const oldest = Math.min(..._journalEntries.map(e => e.ts || 0));
  try {
    const j = await api(`/api/journal?limit=${_J_PAGE}&before_ts=${oldest}`);
    const add = j.entries || [];
    const seen = new Set(_journalEntries.map(e => e.entry_id));
    const fresh = add.filter(e => !seen.has(e.entry_id));
    _journalEntries = _journalEntries.concat(fresh);
    if (_journalEntries.length > _J_MAX_LOADED)
      _journalEntries = _journalEntries.slice(-_J_MAX_LOADED);
    if (add.length < _J_PAGE) _journalExhausted = true;
    const host = $("#journal");
    if (host && fresh.length) {
      // add eskiden yeniye gelir → görüntüde en yeni üstte kalmalı
      host.insertAdjacentHTML("beforeend",
        fresh.slice().reverse().map(_journalRow).join(""));
    }
    if (_journalEntries.length > _J_MAX_LOADED) {
      // tavan aşımı — DOM/entries tutarlılığı için tam yeniden çiz
      _journalEntries = _journalEntries.slice(-_J_MAX_LOADED);
      _journalIdx = {};
      _journalRendered = false;
      renderGunluk();
    }
  } catch (e) {
    toast("Günlük yüklenemedi: " + e);
  } finally {
    _journalChrome();
    _journalFilter();
    if (jm) jm.disabled = false;
  }
}

// Tarih aralığı yüklenen pencerenin dışındaysa eski sayfaları çek
async function _journalResyncRange() {
  const {from} = _journalRange();
  if (from == null) return false;
  let guard = 0;
  while (!_journalExhausted && guard++ < 25) {
    const oldest = _journalEntries.length
      ? Math.min(..._journalEntries.map(e => e.ts || 0)) : Infinity;
    if (!(from < oldest)) return true;
    await loadMoreJournal();
    if (!_journalEntries.length) return false;
  }
  return false;
}

function _journalStatsHtml(st) {
  if (!st) return "";
  const pct = (st.error_rate * 100).toFixed(1);
  const top = (st.top_errors || []).slice(0, 3)
    .map(t => `${t.count}× ${t.summary.slice(0, 60)}`).join("\n");
  return `<div class="kv" id="j-stats" style="font-size:11px" title="${escapeHtml(top)}">
    <span>Son ${Math.round(st.hours / 24)} gün</span>
    <b>${st.entries} kayıt · ${st.errors} hata (%${pct}) · ${st.policy_denials} politika reddi</b></div>`;
}

// Son 24 saatin saatlik tür dağılımı — mini bar grafik
function _journalGraphHtml(hrs) {
  if (!hrs || !hrs.buckets || !hrs.buckets.length) return "";
  const max = Math.max(1, ...hrs.buckets.map(b => b.sec + b.pol + b.act));
  // buckets[0] = içinde bulunulan saat → soldan eskiye doğru diz
  const bars = hrs.buckets.slice().reverse().map((b, i) => {
    const ago = hrs.buckets.length - 1 - i;
    const h = Math.max(2, Math.round(36 * (b.sec + b.pol + b.act) / max));
    const hs = Math.round(h * (b.sec / Math.max(1, b.sec + b.pol + b.act)));
    const hp = Math.round(h * (b.pol / Math.max(1, b.sec + b.pol + b.act)));
    const ha = h - hs - hp;
    const col = ago === 0 ? "var(--accent)" : "var(--border)";
    return `<div title="${ago}s önce: ${b.act} işlem · ${b.pol} politika · ${b.sec} güvenlik" ` +
      `style="flex:1;display:flex;flex-direction:column;justify-content:flex-end;height:36px">` +
      `<div style="height:${hs}px;background:#e05c5c"></div>` +
      `<div style="height:${hp}px;background:#e8a13c"></div>` +
      `<div style="height:${Math.max(ago === 0 ? 2 : 0, ha)}px;background:${col}"></div></div>`;
  }).join("");
  return `<div style="display:flex;gap:1px;align-items:flex-end;margin:6px 0 2px" title="Kırmızı: güvenlik · Sarı: politika · Gri: diğer — soldan sağa 24 saat">${bars}</div>`;
}

async function renderGunluk() {
  if (activeSec !== "gunluk") return;   // geç kalan render paneli ezmesin
  const p = $("#panel");
  const g = panelStart();
  const first = !_journalRendered;
  if (first) p.innerHTML = '<div class="panel-section">Yükleniyor…</div>';
  try {
    const [j, st, hrs] = await Promise.all([
      api(`/api/journal?limit=${_J_PAGE}`),
      api("/api/journal/stats?hours=168").catch(() => null),
      api("/api/journal/hours?hours=24").catch(() => null)]);
    if (!panelAlive(g)) return;
    const fresh = j.entries || [];
    let add = [];
    if (first) {
      const wasEmpty = !_journalEntries.length;
      _journalEntries = fresh;
      // exhausted yalnızca gerçekten boş başlangıçta ilk sayfadan
      // anlaşılır — rebuild'de korunur
      if (wasEmpty) _journalExhausted = fresh.length < _J_PAGE;
      _journalIdx = {};
    } else {
      // artımlı canlı tazeleme — yalnızca yeni kayıtlar üste eklenir,
      // tüm liste yeniden çizilmez (DOM + istatistik maliyeti düşer)
      const seen = new Set(_journalEntries.map(e => e.entry_id));
      add = fresh.filter(e => !seen.has(e.entry_id));
      if (!add.length && $("#journal")) {
        // yeni kayıt yok — yalnızca istatistik satırını tazele
        const stEl = $("#j-stats");
        if (stEl) stEl.outerHTML = _journalStatsHtml(st);
        const grEl = $("#j-graph");
        if (grEl) grEl.outerHTML = _journalGraphHtml(hrs);
        return;
      }
      _journalEntries = _journalEntries.concat(add);
      if (_journalEntries.length > _J_MAX_LOADED) {
        _journalEntries = _journalEntries.slice(-_J_MAX_LOADED);
        _journalIdx = {};
        _journalRendered = false;
        renderGunluk();
        return;
      }
    }
    _journalRendered = true;
    if (!first && $("#journal") && add.length) {
      const host = $("#journal");
      host.insertAdjacentHTML("afterbegin",
        add.slice().reverse().map(_journalRow).join(""));
      const stEl = $("#j-stats");
      if (stEl) stEl.outerHTML = _journalStatsHtml(st);
      const grEl = $("#j-graph");
      if (grEl) grEl.outerHTML = _journalGraphHtml(hrs);
      _journalChrome();
      _journalFilter();
      return;
    }
    // ilk çizim — tam render
    const kinds = [...new Set(_journalEntries.map(e => e.kind))].sort();
    const rows = _journalEntries.slice().reverse().map(_journalRow).join("")
      || '<small style="color:var(--text-dim)">Kayıt yok</small>';
    const pids = [...new Set(_journalEntries
      .map(e => e.data?.project_id).filter(Boolean))].sort();
    p.innerHTML = `<div class="panel-section"><h3>İşlem Günlüğü</h3>
      ${_journalStatsHtml(st)}
      <div id="j-graph">${_journalGraphHtml(hrs)}</div>
      <div style="display:flex;gap:6px;margin-bottom:6px">
        <select id="j-kind" style="flex:1;min-width:0;padding:5px;border-radius:6px;
          border:1px solid var(--border);background:var(--bg);color:var(--text);
          font-size:12px">
          <option value="">tüm türler (${_journalEntries.length} yüklü)</option>
          ${kinds.map(k => `<option value="${escapeHtml(k)}">${escapeHtml(k)} (${_journalEntries.filter(e=>e.kind===k).length})</option>`).join("")}
        </select>
        <select id="j-proj" style="max-width:110px;padding:5px;border-radius:6px;
          border:1px solid var(--border);background:var(--bg);color:var(--text);
          font-size:12px;${pids.length ? "" : "display:none"}">
          <option value="">tüm projeler</option>
          ${pids.map(x => `<option value="${escapeHtml(x)}">${escapeHtml(x)}</option>`).join("")}
        </select>
      </div>
      <div style="display:flex;gap:6px;align-items:center;margin-bottom:6px">
        <input id="j-q" placeholder="ara…" style="flex:1;min-width:0;padding:5px 8px;
          border-radius:6px;border:1px solid var(--border);
          background:var(--bg);color:var(--text);font-size:12px">
        <label style="font-size:11px;color:var(--text-dim);white-space:nowrap;cursor:pointer">
          <input type="checkbox" id="j-err"> hatalar</label>
        <button id="j-export" title="Yüklenen kayıtları JSON olarak indir"
          style="font-size:11px;padding:4px 8px">⬇</button>
      </div>
      <div style="display:flex;gap:6px;align-items:center;margin-bottom:8px">
        <label style="font-size:11px;color:var(--text-dim);flex:none"
          for="j-from">Başlangıç</label>
        <input id="j-from" type="date" style="flex:1;min-width:0;font-size:11.5px">
        <label style="font-size:11px;color:var(--text-dim);flex:none"
          for="j-to">Bitiş</label>
        <input id="j-to" type="date" style="flex:1;min-width:0;font-size:11.5px">
      </div>
      <div id="journal">${rows}</div></div>`;
    $("#j-kind").onchange = _journalFilter;
    $("#j-q").oninput = _journalFilter;
    $("#j-proj").onchange = _journalFilter;
    $("#j-err").onchange = _journalFilter;
    $("#j-export").onclick = _journalExport;
    $("#journal").addEventListener("click", ev => {
      // satır detayı — diff <details> içi tıklamaları hariç tut
      if (ev.target.closest("details,summary,button,a")) return;
      const row = ev.target.closest(".j-row");
      if (row) _journalToggleDetail(row);
    });
    const onDate = () => {
      _journalResyncRange().then(ok => { if (!ok) _journalFilter(); });
    };
    $("#j-from").onchange = onDate;
    $("#j-to").onchange = onDate;
    _journalChrome();
  } catch (e) {
    if (panelAlive(g)) p.innerHTML = "Günlük alınamadı: " + e;
  }
}
