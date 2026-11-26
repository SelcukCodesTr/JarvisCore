// JarvisCore web arayuzu — index.html'den bolunen modul.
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
let lastBench = JSON.parse(localStorage.getItem("jc_last_bench") || "null");
const MCAT = {code: "kod", deep: "derin", vision: "görsel",
              light: "hafif", default: "varsayılan"};
async function renderModeller() {
  const p = $("#panel");
  const g = panelStart();
  p.innerHTML = '<div class="panel-section">Yükleniyor…</div>';
  try {
    const [d, rt, md] = await Promise.all([
      api("/api/models/manager"), api("/api/routing"), api("/api/models")]);
    if (!panelAlive(g)) return;
    const gb = mb => mb >= 1024 ? (mb / 1024).toFixed(1) + " GB" : mb + " MB";
    let html = `<div class="panel-section"><h3>Model Yöneticisi</h3>
      <div class="kv"><span>Boş VRAM</span><b>${d.vram_free_mb != null ? gb(d.vram_free_mb) : "?"}</b></div>
      <div class="kv"><span>Boş RAM</span><b>${d.ram_free_mb != null ? gb(d.ram_free_mb) : "?"}</b></div>
      <div class="kv"><span>Bağlam</span><b>${d.ctx_size} token</b></div>
      <div style="display:flex;gap:6px;margin-top:6px">
        <button id="mm-unload-all" style="font-size:11px">⏹ Belleği boşalt</button>
      </div>
      <small style="color:var(--text-dim)">Plan, Ayarlar → Modeller →
      "Akıllı katman dağıtımı" açıkken yüklemede uygulanır.</small></div>`;
    // yükleme planı özeti — ne sığar, ne sırayla yüklenir
    const items = d.items || [];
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
    if (lastBench?.length) {
      html += `<div class="panel-section" style="border-left:3px solid #e0a050">
        <h3 style="margin:0">⚖ Son Kıyaslama</h3>
        ${lastBench.map(x => `<div class="kv"><span>${escapeHtml(x.name || x.id)}</span><b>${
          x.ok ? `⚡ ${x.tok_s} tok/s · yükleme ${x.load_s}s` : "❌ " + escapeHtml(x.error || "?")
        }</b></div>`).join("")}
      </div>`;
    }
    for (const m of items) {
      const [label, color] = VERDICT[m.verdict] || VERDICT.bilinmiyor;
      const flags = [
        m.active ? "⭐ aktif" : "", m.loaded ? "⚡ bellekte" : "",
        m.enabled ? "" : "devre dışı", m.moe ? "MoE" : "",
        m.layers ? m.layers + " katman" : ""].filter(Boolean).join(" · ");
      html += `<div class="panel-section" style="border-left:3px solid ${color}">
        <h3 style="margin:0">${escapeHtml(m.name || m.id)}
          <small style="color:${color};font-weight:normal"> ${label}</small></h3>
        <div class="kv"><span>Yerleşim</span><b>${escapeHtml(m.reason || "—")}</b></div>
        ${m.model_mb ? `<div class="kv"><span>Ağırlık / KV</span><b>${gb(m.model_mb)} / ${gb(m.kv_mb || 0)}</b></div>` : ""}
        ${m.ngl != null && m.ngl >= 0 ? `<div class="kv"><span>Öneri</span><b>-ngl ${m.ngl === -1 ? "tümü" : m.ngl}${m.cpu_moe ? " + --cpu-moe" : ""}</b></div>` : ""}
        ${rt.models?.[m.id] ? (() => {
          const d = rt.models[m.id];
          const hp = Math.round((d.health ?? 0.5) * 100);
          const hc = hp >= 80 ? "var(--ok,#4caf50)" : hp >= 50 ? "#e0a050" : "#e06c75";
          const profs = Object.entries(d.profiles || {})
            .map(([c, v]) => `${MCAT[c] || c} %${Math.round(v * 100)}`)
            .join(" · ");
          return `<div class="kv"><span title="Son probe denemelerinde başarı oranı + gecikme puanı (0-100)">Son yanıt başarısı</span><b style="color:${hc}" title="Yanıt verdiği son denemelerin oranı ve gecikme; model erişilebilirliği">${hp}%</b></div>
            ${d.latency_ms != null ? `<div class="kv"><span>Ortalama yanıt süresi</span><b>${Math.round(d.latency_ms)} ms</b></div>` : ""}
            ${profs ? `<div class="kv"><span>BFCL profil</span><b><small>${profs}</small></b></div>` : ""}`;
        })() : ""}
        ${flags ? `<div class="kv"><span>Durum</span><b>${flags}</b></div>` : ""}
        ${m.backend === "gguf" ? `<button class="mm-load" data-id="${m.id}" style="margin-top:6px;font-size:11.5px">⚡ Belleğe yükle</button>` : ""}
        ${m.backend === "gguf" && m.loaded ? `<button class="mm-unload" data-id="${m.id}" style="margin-top:4px;margin-left:4px;font-size:11.5px" title="Bu modeli bellekten boşalt">⏹ Boşalt</button>` : ""}
        ${m.backend === "gguf" && !m.active ? `<button class="mm-bench" data-id="${m.id}" style="margin-top:4px;margin-left:4px;font-size:11.5px" title="Aktif modelle karşılaştır (sırayla yükler, tok/s ölçer)">⚖ Aktifle kıyasla</button>` : ""}
      </div>`;
    }
    // Diskte olup envantere eklenmemiş GGUF'lar — yeni inen modeller
    // burada görünür; tek tıkla envantere eklenir.
    const invPaths = new Set((md.inventory || md.models || md.items || [])
      .map(m => m.path));
    const scanned = (md.scanned || []).filter(s => !invPaths.has(s.path));
    if (scanned.length) {
      html += `<div class="panel-section" style="border-left:3px solid var(--text-dim)">
        <h3 style="margin:0">🔍 Diskte bulunan modeller</h3>
        <small style="color:var(--text-dim)">Envantere eklenmemiş —
        ekleyince yükleme planı ve yönlendirmede görünür.</small>
        ${scanned.map(s => `<div class="kv"><span>${escapeHtml(s.name)}</span><b>${
          Math.round((s.size_bytes || 0) / 1048576)} MB
          <button class="mm-add" data-name="${escapeHtml(s.name)}"
            data-path="${escapeHtml(s.path)}"
            style="font-size:10.5px;margin-left:6px">+ Ekle</button></b></div>`).join("")}
      </div>`;
    }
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
      html += `<div class="kv"><span>${CAT[c] || c}</span><b>
        <select class="rt-sel" data-cat="${c}" style="font-size:11px">
          <option value="">otomatik</option>
          ${gguf.map(m => `<option value="${m.id}"${m.id === cur ? " selected" : ""}>${escapeHtml(m.name)}</option>`).join("")}
        </select></b></div>`;
    }
    html += `</div>`;
    p.innerHTML = html;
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
      b.disabled = true; b.textContent = "yükleniyor…";
      try {
        const r = await api("/api/models/start", {method: "POST",
          headers: {"Content-Type": "application/json"},
          body: JSON.stringify({model_id: b.dataset.id})});
        toast(r.ok ? "⚡ Model yüklendi" : "Hata: " + (r.detail || "?"));
      } catch (e) { toast("Hata: " + e); }
      renderModeller();
    });
    p.querySelectorAll(".mm-add").forEach(b => b.onclick = async () => {
      b.disabled = true; b.textContent = "ekleniyor…";
      try {
        await api("/api/models/add", {method: "POST",
          headers: {"Content-Type": "application/json"},
          body: JSON.stringify({name: b.dataset.name, path: b.dataset.path,
                                backend: "gguf"})});
        toast("➕ Envantere eklendi: " + b.dataset.name);
      } catch (e) { toast("Hata: " + e); b.disabled = false; b.textContent = "+ Ekle"; return; }
      renderModeller();
    });
    p.querySelectorAll(".mm-bench").forEach(b => b.onclick = async () => {
      const active = (d.items || []).find(m => m.active);
      if (!active) { toast("Önce bir model aktif olmalı"); return; }
      if (!await uiConfirm(`"${active.name}" ve "${b.dataset.id}" karşılaştırılsın mı?\n(Sırayla belleğe alınır — birkaç dakika sürebilir)`)) return;
      b.disabled = true; b.textContent = "⚖ kıyaslanıyor…";
      try {
        const r = await api("/api/bench", {method: "POST",
          headers: {"Content-Type": "application/json"},
          body: JSON.stringify({model_ids: [active.id, b.dataset.id]})});
        toast("⚖ Kıyaslama bitti");
        lastBench = r.results || [];
        try { localStorage.setItem("jc_last_bench", JSON.stringify(lastBench)); } catch (_) {}
      } catch (e) { toast("Hata: " + e); }
      renderModeller();
    });
  } catch (e) { if (panelAlive(g)) p.innerHTML = "Model yöneticisi alınamadı: " + e; }
}

// ---------- medya paneli ----------
