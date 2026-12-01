// Marjio web arayuzu — index.html'den bolunen modul.
// Klasik script: ust seviye let/const/fonksiyonlar dosyalar
// arasinda global kapsamda paylasilir; yukleme sirasi onemli.

const VERDICT = {
  tam_gpu:  ["✅ Tam GPU", "var(--ok, #4caf50)"],
  cpu_moe:  ["🔀 MoE→CPU uzman", "#e0a050"],
  kismi_gpu:["◐ Kısmi GPU", "#6ea8fe"],
  cpu:      ["💻 CPU", "#e06c75"],
  bilinmiyor:["❓ Bilinmiyor", "var(--text-dim)"],
  dis:      ["—", "var(--text-dim)"],
};
// Son kıyaslama — {ts, results}; eski düz-dizi formatı da okunur.
let _benchRaw = null;
try { _benchRaw = JSON.parse(localStorage.getItem("jc_last_bench") || "null"); }
catch (_) {}
let lastBench = {ts: 0, results: []};
if (Array.isArray(_benchRaw)) lastBench.results = _benchRaw;
else if (_benchRaw && _benchRaw.results) lastBench = _benchRaw;
function _benchAge(ts) {
  if (!ts) return "";
  const s = Math.max(0, (Date.now() - ts) / 1000);
  if (s < 120) return "az önce";
  if (s < 7200) return Math.round(s / 60) + " dk önce";
  if (s < 172800) return Math.round(s / 3600) + " sa önce";
  return Math.round(s / 86400) + " gün önce";
}
// Özel klasör taraması sonucu — renderModeller her yenilemede paneli
// baştan kurar; tarama listesini burada tut ki "+ Ekle" sonrası
// kullanıcının yolu tekrar yazıp yeniden taramasına gerek kalmasın.
let mmScanCache = {path: "", list: []};
const MCAT = {code: "kod", deep: "derin", vision: "görsel",
              light: "hafif", default: "varsayılan"};
function mmScanRows(list, cap = 40) {
  const shown = list.slice(0, cap);
  const rest = list.length - shown.length;
  return shown.map(mmScannedRow).join("") +
    (rest > 0 ? `<small style="color:var(--text-dim);display:block;margin-top:4px">…ve ${rest} dosya daha — daraltmak için özel klasör taraması kullan.</small>` : "");
}
function mmScannedRow(s) {
  const size = `${Math.round((s.size_bytes || 0) / 1048576)} MB`;
  const sug = [s.suggested_profile, ...(s.suggested_tasks || [])]
    .filter(Boolean).join(" · ");
  let badge = "", btn = "";
  if (s.in_inventory) {
    badge = `<small style="color:var(--text-dim)">📋 envanterde${
      s.inventory_id ? " (" + escapeHtml(s.inventory_id) + ")" : ""}</small>`;
  } else if (s.state === "incomplete") {
    badge = `<small style="color:#e0a050">⚠ eksik indirme</small>`;
  } else {
    btn = `<button class="mm-add" data-name="${escapeHtml(s.name)}"
      data-path="${escapeHtml(s.path)}" data-tasks="${escapeHtml((s.suggested_tasks || []).join(","))}"
      data-profile="${escapeHtml(s.suggested_profile || "")}" data-size="${s.size_bytes || 0}"
      style="font-size:10.5px;margin-left:6px">+ Ekle</button>`;
  }
  return `<div class="kv"><span>${escapeHtml(s.name)}${sug ? `
    <br><small style="color:var(--text-dim)">öneri: ${escapeHtml(sug)}</small>` : ""}${
    s.reason ? `<br><small style="color:var(--text-dim)">${escapeHtml(s.reason)}</small>` : ""}</span>
    <b>${size} ${badge} ${btn}</b></div>`;
}
async function mmAddModel(b) {
  b.disabled = true; b.textContent = "ekleniyor…";
  try {
    await api("/api/models/add", {method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({name: b.dataset.name, path: b.dataset.path,
        backend: "gguf",
        tasks: (b.dataset.tasks || "chat").split(",").filter(Boolean),
        profile: b.dataset.profile || "",
        size_bytes: parseInt(b.dataset.size || "0", 10) || null})});
    toast("➕ Envantere eklendi: " + b.dataset.name);
    // Tarama listesindeki satırı 'envanterde' işaretle — render sonrası
    // aynı sonuçlar korunur, tekrar tarama gerekmez.
    const hit = mmScanCache.list.find(s => s.path === b.dataset.path);
    if (hit) { hit.in_inventory = true; hit.inventory_id = b.dataset.name; }
  } catch (e) { toast("Hata: " + e); b.disabled = false; b.textContent = "+ Ekle"; return; }
  renderModeller();
}
async function renderModeller() {
  // Geç kalan aksiyonlar (model yükleme/bench bitişi) başka bölüme
  // geçmişken bu render'ın paneli ezmesini engelle — openSection
  // activeSec'i render'dan önce "modeller" yapar.
  if (activeSec !== "modeller") return;
  const p = $("#panel");
  const g = panelStart();
  p.innerHTML = '<div class="panel-section">Yükleniyor…</div>';
  try {
    const [d, rt, md, srvBench, ht, st] = await Promise.all([
      api("/api/models/manager"), api("/api/routing"),
      api("/api/models"), api("/api/bench/last").catch(() => null),
      api("/api/models/health-trend?days=7").catch(() => null),
      api("/api/settings").catch(() => null)]);
    if (!panelAlive(g)) return;
    // Gece kıyaslaması sunucuya yazar, localStorage'a değil —
    // hangisi daha yeniyse onu göster.
    if (srvBench && (srvBench.ts || 0) > (lastBench.ts || 0)) {
      lastBench = {ts: srvBench.ts || 0,
                   results: srvBench.results || []};
    }
    const gb = mb => mb >= 1024 ? (mb / 1024).toFixed(1) + " GB" : mb + " MB";
    // VRAM doluluk çubuğu — toplam VRAM donanım raporundan
    const totVramMb = Math.round(((md.hardware?.gpu?.vram_gb) || 0) * 1024);
    const freeVram = d.vram_free_mb;
    let vramBar = "";
    if (totVramMb > 0 && freeVram != null) {
      const usedPct = Math.max(0, Math.min(100,
        Math.round(100 * (totVramMb - freeVram) / totVramMb)));
      const col = usedPct > 90 ? "#e06c75" : usedPct > 70 ? "#e0a050"
        : "var(--ok,#4caf50)";
      vramBar = `<div class="kv"><span>VRAM doluluk</span><b>
        <span id="vram-bar" data-total-mb="${totVramMb}"
          style="display:inline-block;width:110px;height:8px;
          background:var(--border);border-radius:4px;vertical-align:middle">
          <span id="vram-fill" style="display:block;height:100%;width:${usedPct}%;
            background:${col};border-radius:4px"></span></span>
        <span id="vram-txt">%${usedPct} dolu · ${gb(freeVram)} boş</span></b></div>`;
    }
    let html = `<div class="panel-section"><h3>Model Yöneticisi</h3>
      <div class="kv"><span>Boş VRAM</span><b id="vram-free-txt">${d.vram_free_mb != null ? gb(d.vram_free_mb) : "?"}</b></div>
      ${vramBar}
      <div class="kv"><span>Boş RAM</span><b>${d.ram_free_mb != null ? gb(d.ram_free_mb) : "?"}</b></div>
      <div class="kv"><span>Bağlam</span><b>${d.ctx_size} token</b></div>
      <div style="display:flex;gap:6px;margin-top:6px">
        <button id="mm-unload-all" style="font-size:11px">⏹ Belleği boşalt</button>
      </div>
      <small style="color:var(--text-dim)">Plan, Ayarlar → Modeller →
      "Akıllı katman dağıtımı" açıkken yüklemede uygulanır.</small></div>`;
    // yükleme planı özeti — ne sığar, ne sırayla yüklenir
    const items = d.items || [];
    const byId = Object.fromEntries(items.map(m => [m.id, m]));
    const fit = v => items.filter(m => m.verdict === v && m.enabled);
    const planRows = [
      ["✅ Sığan", fit("tam_gpu").length, "tam GPU'ya yüklenir"],
      ["🔀 MoE", fit("cpu_moe").length, "uzmanlar CPU'da, dikkat GPU'da"],
      ["◐ Kısmi", fit("kismi_gpu").length, "bazı katmanlar RAM'e taşar"],
      ["💻 CPU", fit("cpu").length, "yalnızca RAM — yavaş"],
    ];
    html += `<div class="panel-section" style="border-left:3px solid var(--accent)">
      <h3 style="margin:0">📋 Yükleme Planı</h3>
      <small style="color:var(--text-dim)">Bellek yettiğinde sıra:
      tam GPU → MoE → kısmi → CPU. Preflight sığmayanı yüklemeden reddeder.</small>
      ${planRows.map(([l, n, d]) =>
        `<div class="kv"><span>${l}</span><b>${n} model</b>
         <small style="color:var(--text-dim)">${d}</small></div>`).join("")}
    </div>`;
    // Önerilen model — ölçülmüş kıyaslama hızına göre en iyi
    // "sığan" aday (aktif olan hariç; tok/s yoksa verdict sırası)
    const _VR = {tam_gpu: 0, cpu_moe: 1, kismi_gpu: 2};
    const cand = items.filter(m => m.enabled && !m.active &&
      _VR[m.verdict] != null && !(m.state && m.state !== "ready"));
    cand.sort((a, b) => (b.bench_tok_s || 0) - (a.bench_tok_s || 0) ||
      (_VR[a.verdict] - _VR[b.verdict]) ||
      String(a.name || a.id).localeCompare(String(b.name || b.id)));
    if (cand.length) {
      const best = cand[0];
      const [bl2, bc2] = VERDICT[best.verdict] || [];
      html += `<div class="panel-section" style="border-left:3px solid var(--ok,#4caf50)">
        <h3 style="margin:0">⚡ Önerilen: ${escapeHtml(best.name || best.id)}
          ${best.bench_tok_s ? `<small style="color:var(--text-dim);font-weight:normal"> — ${best.bench_tok_s} tok/s</small>` : ""}</h3>
        <small style="color:${bc2 || "var(--text-dim)"}">${bl2 || ""}</small>
        ${best.reason ? `<br><small style="color:var(--text-dim)">${escapeHtml(best.reason)}</small>` : ""}
        <button class="mm-active" data-id="${escapeHtml(best.id)}" data-name="${escapeHtml(best.name || best.id)}" style="font-size:11px;margin-left:6px" title="Bu modeli aktif sohbet modeli yap">⭐ Aktif yap</button>
      </div>`;
    }
    if (lastBench.results.length) {
      const age = _benchAge(lastBench.ts);
      html += `<div class="panel-section" style="border-left:3px solid #e0a050">
        <h3 style="margin:0">⚖ Son Kıyaslama${age
          ? ` <small style="color:var(--text-dim);font-weight:normal">— ${age}</small>` : ""}</h3>
        ${lastBench.results.map(x => `<div class="kv"><span>${escapeHtml(x.name || x.id)}</span><b>${
          x.ok ? `⚡ ${x.tok_s ?? "?"} tok/s · yükleme ${x.load_s}s` : "❌ " + escapeHtml(x.error || "?")
        }</b></div>`).join("")}
      </div>`;
    }
    // Model sağlık trendi — son 7 günün başarı/gecikme özeti
    const htItems = (ht && ht.items) || [];
    if (htItems.length) {
      html += `<div class="panel-section" style="border-left:3px solid #6ea8fe">
        <h3 style="margin:0">📈 Model sağlığı <small style="color:var(--text-dim);font-weight:normal">— son 7 gün</small></h3>
        ${htItems.slice(0, 8).map(t => {
          const ok = t.ok_rate == null ? null : Math.round(t.ok_rate * 100);
          const hc = ok == null ? "var(--text-dim)"
            : ok >= 90 ? "var(--ok,#4caf50)" : ok >= 70 ? "#e0a050" : "#e06c75";
          return `<div class="kv"><span>${escapeHtml(t.name || t.model)}</span><b style="color:${hc}">${ok == null ? "ölçülmedi" : ok + "%"}${t.avg_lat_ms ? ` · ${Math.round(t.avg_lat_ms)} ms` : ""} <small style="color:var(--text-dim)">(${t.n} deneme)</small></b></div>`;
        }).join("")}
      </div>`;
    }
    html += `<div class="panel-section" style="display:flex;gap:6px;align-items:center">
      <input id="mm-filter" placeholder="🔎 Envanterde filtrele — isim/id…"
        style="flex:1;min-width:160px;font-size:11.5px">
      <small id="mm-filter-n" style="color:var(--text-dim)"></small>
    </div>`;
    const _idleCur = (((st || {}).values || {}).models || {})
      .idle_unload_seconds ?? 600;
    const _idleOpts = [[0, "Asla — hep yüklü"], [300, "5 dk"], [600, "10 dk"],
                       [1800, "30 dk"], [3600, "1 saat"]];
    html += `<div class="panel-section" style="border-left:3px solid var(--text-dim)">
      <h3 style="margin:0">🧠 Bellek</h3>
      <div class="kv"><span title="Yüklü model bu süre konuşma/üretim görmeyince bellekten atılır; 0 = asla atma. Cline gibi harici istemciler de sayılır.">Otomatik boşaltma</span><b>
        <select id="mm-idle" style="font-size:11px">
          ${_idleCur !== 0 && !_idleOpts.some(o => o[0] === _idleCur)
            ? `<option value="${_idleCur}" selected>${_idleCur} sn (özel)</option>` : ""}
          ${_idleOpts.map(([v, l]) =>
            `<option value="${v}"${v === _idleCur ? " selected" : ""}>${l}</option>`).join("")}
        </select></b></div>
      <small style="color:var(--text-dim)">Boşta kalan model RAM/VRAM'i serbest bırakır;
        harici istemci (Cline) kullanıyorsan "Asla" önerilir.</small>
    </div>`;
    for (const m of items) {
      const [label, color] = VERDICT[m.verdict] || VERDICT.bilinmiyor;
      const dead = m.state && m.state !== "ready";
      const flags = [
        m.active ? "⭐ aktif" : "", m.loaded ? "⚡ bellekte" : "",
        dead ? `⛔ pasif (${m.state})` : (m.enabled ? "" : "devre dışı"),
        m.moe ? "MoE" : "",
        m.bench_tok_s ? `⚡${m.bench_tok_s} tok/s` : "",
        m.layers ? m.layers + " katman" : ""].filter(Boolean).join(" · ");
      html += `<div class="panel-section mm-card" data-s="${escapeHtml(((m.name || "") + " " + (m.id || "") + " " + (m.alias || "") + " " + (m.profile || "") + " " + (m.backend || "")).toLowerCase())}" style="border-left:3px solid ${dead ? "var(--err,#e06c75)" : color}">
        <h3 style="margin:0">${escapeHtml(m.name || m.id)}
          ${m.alias ? `<small style="color:var(--accent,#6ea8fe);font-weight:normal"> 🏷 ${escapeHtml(m.alias)}</small>` : ""}
          <small style="color:${dead ? "var(--err,#e06c75)" : color};font-weight:normal"> ${dead ? "⛔ pasif" : label}</small></h3>
        <div class="kv"><span title="Takma ad — '/model <ad>' veya sohbette '<ad>' yazınca bu model seçilir; birebir eşleşme diğer adayları ezer">Takma ad</span><b>
          <input class="mm-alias" data-id="${escapeHtml(m.id)}" value="${escapeHtml(m.alias || "")}" placeholder="ör. hızlı, kodcu"
            style="font-size:11px;width:140px" ${dead ? "disabled" : ""}></b></div>
        ${dead ? `<div class="kv"><span>Neden pasif</span><b>${escapeHtml(m.missing_reason || m.reason || "—")}</b></div>` : ""}
        <div class="kv"><span title="${m.model_mb ? `~${gb(m.model_mb)} ağırlık + ${gb(m.kv_mb || 0)} KV + ${m.layers || "?"} katman — boş VRAM ${d.vram_free_mb != null ? gb(d.vram_free_mb) : "?"}` : "Plan hesaplanamadı"}">Yerleşim</span><b>${escapeHtml(m.reason || "—")}</b></div>
        ${m.model_mb ? `<div class="kv"><span title="Ağırlık + KV cache + ~2GB çalışma payı; VRAM bütçesi boş VRAM'in %85'i">Tahmini ihtiyaç</span><b>~${gb(m.model_mb + (m.kv_mb || 0))}${m.vram_budget_mb ? ` · VRAM bütçe ${gb(m.vram_budget_mb)}` : ""}</b></div>` : ""}
        ${!dead && m.verdict === "cpu" ? `<div class="kv"><span>⚠</span><b style="color:#e06c75">RAM'de çalışır — sohbet için yavaş</b></div>` : ""}
        ${!dead && m.verdict === "kismi_gpu" ? `<div class="kv"><span>💡</span><b style="color:#e0a050">Kısmi GPU — düşük ctx önerilir</b></div>` : ""}
        ${m.model_mb ? `<div class="kv"><span>Ağırlık / KV</span><b>${gb(m.model_mb)} / ${gb(m.kv_mb || 0)}</b></div>` : ""}
        ${m.ngl != null && m.ngl >= 0 ? `<div class="kv"><span>Öneri</span><b>-ngl ${m.ngl === -1 ? "tümü" : m.ngl}${m.cpu_moe ? " + --cpu-moe" : ""}</b></div>` : ""}
        ${rt.models?.[m.id] ? (() => {
          const d = rt.models[m.id];
          const hp = d.health == null ? null : Math.round(d.health * 100);
          const hc = hp == null ? "var(--text-dim)"
            : hp >= 80 ? "var(--ok,#4caf50)" : hp >= 50 ? "#e0a050" : "#e06c75";
          const profs = Object.entries(d.profiles || {})
            .map(([c, v]) => `${MCAT[c] || c} %${Math.round(v * 100)}`)
            .join(" · ");
          return `<div class="kv"><span title="Son yanıtlarda başarı oranı + gecikme puanı (0-100)">Son yanıt başarısı</span><b style="color:${hc}" title="Yanıt verdiği son denemelerin oranı ve gecikme; model erişilebilirliği">${hp == null ? "ölçülmedi" : hp + "%"}</b></div>
            ${d.latency_ms != null ? `<div class="kv"><span>Ortalama yanıt süresi</span><b>${Math.round(d.latency_ms)} ms</b></div>` : ""}
            ${profs ? `<div class="kv"><span>BFCL profil</span><b><small>${profs}</small></b></div>` : ""}`;
        })() : ""}
        ${flags ? `<div class="kv"><span>Durum</span><b>${flags}</b></div>` : ""}
        <div style="display:flex;gap:4px;margin-top:6px;flex-wrap:wrap;align-items:center">
          ${!dead && !m.active ? `<button class="mm-active" data-id="${escapeHtml(m.id)}" data-name="${escapeHtml(m.name || m.id)}" style="font-size:11px" title="Bu modeli aktif sohbet modeli yap">⭐ Aktif yap</button>` : ""}
          ${!dead && m.backend === "gguf" ? `<button class="mm-load" data-id="${escapeHtml(m.id)}" style="font-size:11px" title="Modele belleğe yükle">⚡ Yükle</button>` : ""}
          ${!dead && m.backend === "gguf" && m.loaded ? `<button class="mm-unload" data-id="${escapeHtml(m.id)}" style="font-size:11px" title="Bu modeli bellekten boşalt">⏹ Boşalt</button>` : ""}
          ${!dead && m.backend === "gguf" && !m.active ? `<button class="mm-bench" data-id="${escapeHtml(m.id)}" style="font-size:11px" title="Aktif modelle karşılaştır (sırayla yükler, tok/s ölçer)">⚖ Kıyasla</button>` : ""}
          ${!dead ? `<button class="mm-toggle" data-id="${escapeHtml(m.id)}" data-on="${m.enabled ? 0 : 1}" style="font-size:11px" title="${m.enabled ? "Envanterde devre dışı bırak" : "Envanterde etkinleştir"}">${m.enabled ? "⏸ Kapat" : "▶ Aç"}</button>` : ""}
          ${!dead ? `<select class="mm-prof" data-id="${escapeHtml(m.id)}" style="font-size:10.5px" title="Performans profili">
            ${["hizli", "dengeli", "derin", "izole"].map(pr =>
              `<option value="${pr}"${pr === (m.profile || "dengeli") ? " selected" : ""}>${pr}</option>`).join("")}
          </select>` : ""}
          <button class="mm-del" data-id="${escapeHtml(m.id)}" data-name="${escapeHtml(m.name || m.id)}" style="font-size:11px;color:var(--err,#e06c75)" title="Envanter kaydını sil (dosyaya dokunmaz)">🗑</button>
        </div>
      </div>`;
    }
    // Akıllı tarama: backend her adayı envanterle karşılaştırıp
    // reason + öneri (profil/görev) + fit uyarısıyla döner.
    const scanned = md.scanned || [];
    const newScan = scanned.filter(s => !s.in_inventory);
    html += `<div class="panel-section" style="border-left:3px solid var(--text-dim)">
      <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">
        <h3 style="margin:0">🔍 Diskte bulunan modeller</h3>
        <button id="mm-rescan" style="font-size:11px" title="Kökleri yeniden tara (önbelleği atlar)">↻ Yeniden tara</button>
      </div>
      <div style="display:flex;gap:6px;margin-top:6px;align-items:center">
        <input id="mm-scan-path" placeholder="Özel klasör — örn. D:\Modeller"
          style="flex:1;min-width:160px;font-size:11.5px">
        <button id="mm-scan-go" style="font-size:11px">Tara</button>
      </div>
      <div id="mm-scan-out"></div>
      ${scanned.length ? `<small style="color:var(--text-dim);display:block;margin-top:6px">${newScan.length} yeni · ${scanned.length - newScan.length} envanterde — her satırda öneri ve uyarılar görünür.</small>
        ${mmScanRows(scanned)}`
      : `<small style="color:var(--text-dim);display:block;margin-top:6px">Tarama köklerinde GGUF yok.</small>`}
    </div>`;
    // rol-bazlı yönlendirme tablosu
    const CAT = {code: "💻 Kod", deep: "🧠 Derin", vision: "👁 Görsel",
                 light: "⚡ Hafif", default: "🎯 Varsayılan"};
    const gguf = (md.inventory || md.models || md.items || [])
      .filter(m => m.backend === "gguf" && m.enabled);
    html += `<div class="panel-section"><h3>Yönlendirme</h3>
      <small style="color:var(--text-dim)">auto_route açıkken niyete göre
      model seçer; burada sabitlerseniz kural ezer.</small>`;
    for (const c of (rt.categories || [])) {
      const cur = (rt.routes || {})[c] || "";
      // Route listede görünmeyen bir modele işaret ediyorsa select
      // "otomatik" gösterip yalan söylemesin — uyarı opsiyonu ekle.
      const stale = cur && !gguf.some(m => m.id === cur);
      html += `<div class="kv"><span>${CAT[c] || c}</span><b>
        <select class="rt-sel" data-cat="${c}" style="font-size:11px">
          <option value="">otomatik</option>
          ${stale ? `<option value="${escapeHtml(cur)}" selected>⚠ ${escapeHtml(cur)} — listede yok</option>` : ""}
          ${gguf.map(m => `<option value="${escapeHtml(m.id)}"${m.id === cur ? " selected" : ""}>${escapeHtml(m.name)}</option>`).join("")}
        </select></b></div>`;
    }
    html += `</div>`;
    p.innerHTML = html;
    const idleSel = $("#mm-idle");
    if (idleSel) idleSel.onchange = async () => {
      try {
        const r = await api("/api/settings/models", {method: "PUT",
          headers: {"Content-Type": "application/json"},
          body: JSON.stringify({idle_unload_seconds: parseInt(idleSel.value)})});
        if (r.ok) toast("🧠 Otomatik boşaltma: " + idleSel.selectedOptions[0].text);
        else toast("Hata: " + apiErr(r));
      } catch (e) { toast("Hata: " + e); }
    };
    const mmf = $("#mm-filter");
    if (mmf) mmf.oninput = () => {
      const q = mmf.value.trim().toLowerCase();
      let shown = 0;
      p.querySelectorAll(".mm-card").forEach(c => {
        const ok = !q || (c.dataset.s || "").includes(q);
        c.style.display = ok ? "" : "none";
        if (ok) shown++;
      });
      const nn = $("#mm-filter-n");
      if (nn) nn.textContent = q ? `${shown}/${items.length}` : "";
    };
    p.querySelectorAll(".rt-sel").forEach(sel => sel.onchange = async () => {
      try {
        await api("/api/routing", {method: "POST",
          headers: {"Content-Type": "application/json"},
          body: JSON.stringify({category: sel.dataset.cat,
                                model_id: sel.value})});
        toast("Yönlendirme güncellendi");
      } catch (e) { toast("Hata: " + e); }
    });
    const unloadAll = $("#mm-unload-all");
    if (unloadAll) unloadAll.onclick = async () => {
      if (!await uiConfirm("Bellekteki model(ler) boşaltılsın mı? RAM/VRAM serbest kalır; sonraki istek yeniden yükler.", {danger: true})) return;
      unloadAll.disabled = true; unloadAll.textContent = "boşaltılıyor…";
      try {
        const r = await api("/api/models/stop", {method: "POST"});
        toast(r.stopped ? "⏹ Bellek boşaltıldı" : "Zaten boştu");
      } catch (e) { toast("Hata: " + e); }
      renderModeller();
    };
    p.querySelectorAll(".mm-unload").forEach(b => b.onclick = async () => {
      b.disabled = true; b.textContent = "boşaltılıyor…";
      try {
        const r = await api(`/api/models/${b.dataset.id}/unload`, {method: "POST"});
        toast(r.stopped ? "⏹ Model boşaltıldı" : "Boşaltılamadı");
      } catch (e) { toast("Hata: " + e); }
      renderModeller();
    });
    p.querySelectorAll(".mm-load").forEach(b => b.onclick = async () => {
      const it = byId[b.dataset.id];
      if (it && /sığmaz|sığmıyor/i.test(it.reason || "")) {
        if (!await uiConfirm(`"${it.name || it.id}" belleğe sığmayabilir (${it.reason}). Yine de yüklensin mi?`, {danger: true})) return;
      }
      b.disabled = true; b.textContent = "yükleniyor…";
      try {
        const r = await api("/api/models/start", {method: "POST",
          headers: {"Content-Type": "application/json"},
          body: JSON.stringify({model_id: b.dataset.id})});
        toast(r.ok ? "⚡ Model yüklendi" : "Hata: " + (r.detail || "?"));
      } catch (e) { toast("Hata: " + e); }
      renderModeller();
    });
    p.querySelectorAll(".mm-add").forEach(b => b.onclick = () => mmAddModel(b));
    const rs = $("#mm-rescan");
    if (rs) rs.onclick = async () => {
      rs.disabled = true; rs.textContent = "taranıyor…";
      try { await api("/api/models?refresh=1"); } catch (_) {}
      renderModeller();
    };
    const scanGo = $("#mm-scan-go");
    if (scanGo) scanGo.onclick = async () => {
      const inp = $("#mm-scan-path");
      const path = (inp && inp.value || "").trim();
      const out = $("#mm-scan-out");
      if (!path) { toast("Klasör yolu girin"); return; }
      out.innerHTML = '<small style="color:var(--text-dim)">Taranıyor…</small>';
      scanGo.disabled = true;
      try {
        const r = await api("/api/models/scan?path=" + encodeURIComponent(path));
        const list = r.scanned || [];
        mmScanCache = {path, list};
        out.innerHTML = list.length
          ? mmScanRows(list)
          : '<small style="color:var(--text-dim)">Bu klasörde GGUF bulunamadı.</small>';
        out.querySelectorAll(".mm-add").forEach(b => b.onclick = () => mmAddModel(b));
      } catch (e) {
        out.innerHTML = '<small style="color:var(--err, #e06c75)">Tarama hatası: ' +
          escapeHtml(String(e)) + "</small>";
      }
      scanGo.disabled = false;
    };
    // Tarama sonucu panel yeniden kurulsa bile korunur — kullanıcı
    // "+ Ekle" sonrası aynı listeden devam eder.
    const scanInp = $("#mm-scan-path");
    if (scanInp && mmScanCache.path) scanInp.value = mmScanCache.path;
    const scanOut = $("#mm-scan-out");
    if (scanOut && mmScanCache.list.length) {
      scanOut.innerHTML = mmScanRows(mmScanCache.list);
      scanOut.querySelectorAll(".mm-add")
        .forEach(b => b.onclick = () => mmAddModel(b));
    }
    p.querySelectorAll(".mm-alias").forEach(inp => inp.onchange = async () => {
      try {
        await api(`/api/models/${inp.dataset.id}/alias?alias=` +
          encodeURIComponent(inp.value), {method: "POST"});
        toast(inp.value.trim() ? `🏷 Takma ad: ${inp.value.trim()}` : "Takma ad temizlendi");
      } catch (e) { toast("Hata: " + e); renderModeller(); }
    });
    p.querySelectorAll(".mm-active").forEach(b => b.onclick = async () => {
      b.disabled = true;
      try {
        const r = await api("/api/models/active", {method: "POST",
          headers: {"Content-Type": "application/json"},
          body: JSON.stringify({model_id: b.dataset.id})});
        toast("⭐ Aktif model: " + (r.active || b.dataset.name));
      } catch (e) { toast("Hata: " + e); }
      renderModeller();
    });
    p.querySelectorAll(".mm-toggle").forEach(b => b.onclick = async () => {
      b.disabled = true;
      try {
        const on = b.dataset.on === "1";
        await api(`/api/models/${b.dataset.id}/enable?enabled=${on}`,
          {method: "POST"});
        toast(on ? "▶ Model etkinleştirildi" : "⏸ Model devre dışı");
      } catch (e) { toast("Hata: " + e); }
      renderModeller();
    });
    p.querySelectorAll(".mm-prof").forEach(sel => sel.onchange = async () => {
      try {
        await api(`/api/models/${sel.dataset.id}/profile?profile=${sel.value}`,
          {method: "POST"});
        toast(`Profil → ${sel.value}`);
      } catch (e) { toast("Hata: " + e); renderModeller(); }
    });
    p.querySelectorAll(".mm-del").forEach(b => b.onclick = async () => {
      if (!await uiConfirm(`"${b.dataset.name}" envanterden silinsin mi?\n(Kayıt gider; model dosyasına dokunulmaz)`, {danger: true})) return;
      b.disabled = true;
      try {
        await api(`/api/models/${b.dataset.id}`, {method: "DELETE"});
        toast("🗑 Envanter kaydı silindi");
      } catch (e) { toast("Hata: " + e); }
      renderModeller();
    });
    p.querySelectorAll(".mm-bench").forEach(b => b.onclick = async () => {
      const active = (d.items || []).find(m => m.active);
      if (!active) { toast("Önce bir model aktif olmalı"); return; }
      if (!await uiConfirm(`"${active.name}" ve "${b.dataset.id}" karşılaştırılsın mı?\n(Birkaç dakika sürebilir — bitince sonuç panelde belirir)`)) return;
      b.disabled = true; b.textContent = "⚖ başlatılıyor…";
      try {
        // Async job — senkron POST dakikalarca blokluyordu; UI
        // /api/bench/{jid} ile ilerlemeyi izler, panel değişse bile
        // sonuç localStorage'a düşer.
        const r = await api("/api/bench/start", {method: "POST",
          headers: {"Content-Type": "application/json"},
          body: JSON.stringify({model_ids: [active.id, b.dataset.id]})});
        const jid = r.job_id;
        if (!jid) throw new Error("kıyaslama başlatılamadı");
        const t0 = Date.now();
        let lastDetail = "";
        const tick = setInterval(() => {
          const el = Math.floor((Date.now() - t0) / 1000);
          const bb = p.querySelector(
            `.mm-bench[data-id="${b.dataset.id}"]`);
          if (bb) bb.textContent = lastDetail
            ? "⚖ " + lastDetail.slice(0, 34)
            : `⚖ ${Math.floor(el / 60)}:${String(el % 60).padStart(2, "0")}`;
        }, 1000);
        let res = null;
        for (let i = 0; i < 900; i++) {          // ~45dk tavan
          await new Promise(r2 => setTimeout(r2, 3000));
          const st = await api(`/api/bench/${jid}`).catch(() => null);
          if (st && st.detail) lastDetail = st.detail;
          if (st && st.status && st.status !== "running") {
            res = st; break;
          }
        }
        clearInterval(tick);
        if (!res) {
          toast("Kıyaslama zaman aşımına uğradı — işler panelinde sürebilir");
        } else if (res.status === "done" && res.results) {
          toast("⚖ Kıyaslama bitti");
          lastBench = {ts: Date.now(), results: res.results};
          try {
            localStorage.setItem("jc_last_bench",
                                 JSON.stringify(lastBench));
          } catch (_) {}
        } else {
          toast("Kıyaslama başarısız: " + (res.detail || "?"));
        }
      } catch (e) { toast("Hata: " + e); }
      if (activeSec === "modeller") renderModeller();
    });
  } catch (e) { if (panelAlive(g)) p.innerHTML = "Model yöneticisi alınamadı: " + e; }
}

// ---------- medya paneli ----------
