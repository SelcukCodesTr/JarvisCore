// Marjio web arayuzu — index.html'den bolunen modul.
// Klasik script: ust seviye let/const/fonksiyonlar dosyalar
// arasinda global kapsamda paylasilir; yukleme sirasi onemli.

async function renderDurum() {
  if (activeSec !== "durum") return;   // geç kalan render paneli ezmesin
  const p = $("#panel");
  const g = panelStart();
  p.innerHTML = '<div class="panel-section">Yükleniyor…</div>';
  try {
    const s = await api("/api/status");
    if (!panelAlive(g)) return;
    const m = s.media || {};
    const r = s.resources || {};
    const ramFree = r.ram_free_mb != null
      ? (r.ram_free_mb / 1024).toFixed(1) : null;
    const fl = r.foreign_llama || [];
    const flMem = fl.reduce((a, x) => a + (x.MemMB || x.mem_mb || 0), 0);
    const gLive = r.gpu || {};
    p.innerHTML = `
      <div class="panel-section"><h3>Sağlık Skoru</h3>
        <div style="display:flex;align-items:center;gap:10px">
          <span id="dur-score-num" style="font-size:26px;font-weight:700">…</span>
          <div style="flex:1;min-width:0">
            <div style="height:8px;background:var(--bg-elev,#333);border-radius:4px;overflow:hidden">
              <div id="dur-score-fill" style="height:100%;width:0%;transition:width .4s"></div>
            </div>
            <div id="dur-score-why" style="font-size:11px;color:var(--text-dim);margin-top:4px"></div>
            <div id="dur-anomaly" style="font-size:11px;margin-top:3px"></div>
          </div>
        </div>
      </div>
      <div class="panel-section"><h3>Canlı Durum
        <button id="dur-refresh" title="Yenile"
          style="float:right;background:none;border:none;cursor:pointer;
          font-size:13px;color:var(--text-dim)">↻</button>
        <small id="dur-updated" style="float:right;color:var(--text-dim);
          font-weight:normal;margin-right:6px"></small></h3>
        <div class="kv"><span>Model sunucusu</span><b>${s.llm.reachable ? "çalışıyor" : "kapalı"}</b></div>
        <div class="kv"><span>Bellekteki model</span><b>${(s.llm.loaded_model || "boş").split(/[\\/]/).pop()}</b></div>
        <div class="kv"><span>Aktif model</span><b>${s.active_model || "yok"}</b></div>
        <div class="kv"><span>RAM</span><b>${s.hardware.ram_gb} GB toplam` +
        (ramFree != null ? ` · <b>${ramFree} GB boş</b>` : "") + `</b></div>
        <div class="kv"><span>GPU</span><b>${s.hardware.gpu?.name
          ? s.hardware.gpu.name + " (" + s.hardware.gpu.vram_gb + " GB VRAM)"
          : "tespit edilemedi"}</b></div>
        ${s.media?.vram_free_mb != null ? `<div class="kv"><span>Boş VRAM</span>
          <b>${(s.media.vram_free_mb/1024).toFixed(1)} GB</b></div>` : ""}
        ${s.media?.vram_free_mb != null && s.media.vram_free_mb < 9216
          ? '<div class="readonly-note">⚠ Boş VRAM düşük — ağır işler (video/büyük model) CPU offload ile yavaşlar.</div>' : ""}
        <div class="kv"><span>Mod</span><b>${s.mode}</b></div>
        ${r.embed?.status || r.embed?.reachable != null ? `<div class="kv"><span>Embedder</span>
          <b>${r.embed.status || (r.embed.reachable ? "hazır" : "kapalı")}</b></div>` : ""}
        ${gLive.util != null ? `<div class="kv"><span>GPU canlı</span>
          <b>%${gLive.util} · ${gLive.temp_c ?? "?"}°C${gLive.busy ? " · meşgul" : ""}</b></div>` : ""}
        ${fl.length ? `<div class="readonly-note">⚠ ${fl.length} yabancı llama süreci ` +
          `(~${Math.round(flMem)} MB RAM) — bizim başlatmadığımız, VRAM/RAM yiyebilir.</div>` : ""}
        <div class="kv"><span>CPU</span><b>${s.hardware.cpu || "?"}</b></div>
      </div>
      <div class="panel-section"><h3>⚡ Canlı İşlemler</h3>
        <div id="dur-live" style="font-size:12px">
          yükleniyor…</div>
      </div>
      <div class="panel-section"><h3>🤖 Otonomi &amp; sağlık</h3>
        <div id="dur-auto" style="font-size:12px">
          yükleniyor…</div>
        <div style="color:var(--text-dim);font-size:11px;margin:10px 0 2px">
          Sağlık detayı — model &amp; hatırlatıcı</div>
        <div id="dur-health" style="font-size:12px">
          yükleniyor…</div>
      </div>
      <div class="panel-section"><h3>⚙ Koşul Kuralları</h3>
        <div id="dur-cond" style="font-size:12px">
          yükleniyor…</div>
        <div style="font-size:10.5px;color:var(--text-dim);margin-top:4px">
          eşikler Ayarlar → Koşullar'da · ☐ kuralı duraklatır</div>
      </div>
      <div class="panel-section"><h3>📊 Grafikler</h3>
        <div style="font-size:11px;color:var(--text-dim)">Kayıt türü — son 200</div>
        <div id="dur-intents" style="font-size:12px"></div>
        <div style="font-size:11px;color:var(--text-dim);margin-top:8px">
          Olaylar — son 24 saat</div>
        <canvas id="dur-24h" width="300" height="64" style="width:100%"
          title="Saatlik günlük kayıt sayısı"></canvas>
        <small id="dur-24h-n" style="color:var(--text-dim)"></small>
        <div style="font-size:11px;color:var(--text-dim);margin-top:8px">
          GPU yükü — son örnekler</div>
        <canvas id="dur-gpu" width="300" height="72" style="width:100%"
          title="nvidia-smi util% geçmişi (30sn örnek)"></canvas>
        <small id="dur-gpu-n" style="color:var(--text-dim)"></small>
        <div style="font-size:11px;color:var(--text-dim);margin-top:8px">
          Sağlıksız turlar — son 24 saat</div>
        <canvas id="dur-health" width="300" height="56" style="width:100%"
          title="Saatlik sağlıksız (warn/bad) tur sayısı — koyu=çok kötü"></canvas>
        <small id="dur-health-n" style="color:var(--text-dim)"></small>
      </div>`;
    _durumStamp();
    const rb = $("#dur-refresh");
    if (rb) rb.onclick = () => renderDurum();
    draw24h();
    drawGpuHist();
    drawHealthTrend();
    loadDurHealth();
    loadDurIntents();
    loadDurLive();
    loadDurAuto();
    loadDurScore();
    loadDurConditions();
  } catch (e) { p.innerHTML = "Durum alınamadı: " + e; }
}

// Canlı durum — panel zaten açıkken SSE/olay tazelemesi için hafif yol:
// tam rebuild (7 istek + panel innerHTML) yerine yalnızca canlı
// parçalar (grafikler + sağlık) yenilenir.
let _dur24hAt = 0;
async function refreshDurumLive() {
  if (!$("#dur-gpu") && !$("#dur-24h")) { renderDurum(); return; }
  _durumStamp();
  // saatlik grafik journal'ın tamamını tarar — tool/agent akışında
  // 30sn'de bir tazelemek yeterli
  if (Date.now() - _dur24hAt > 30000) {
    _dur24hAt = Date.now(); draw24h(); loadDurScore();
    drawHealthTrend();
  }
  drawGpuHist();
  loadDurHealth();
  loadDurLive();
}

function _durumStamp() {
  const el = $("#dur-updated");
  if (el) el.textContent =
    new Date().toLocaleTimeString("tr-TR", {hour: "2-digit", minute: "2-digit"});
}

// J6 — model latency/sağlık + hatırlatıcı sağlığı
async function loadDurHealth() {
  const el = $("#dur-health");
  if (!el) return;
  const out = [];
  try {
    const r = await api("/api/routing");
    const models = r.models || {};
    const rows = Object.entries(models)
      .sort((a, b) => (b[1].health || 0) - (a[1].health || 0)).slice(0, 5);
    if (rows.length) {
      out.push('<div style="color:var(--text-dim);margin:4px 0 2px">Modeller</div>');
      for (const [mid, d] of rows) {
        const lat = d.latency_ms != null ? ` · ${Math.round(d.latency_ms)}ms` : "";
        const h = d.health != null ? Math.round(d.health * 100) + "%" : "—";
        out.push(`<div class="kv"><span>${escapeHtml(mid.split(/[\\/]/).pop())}</span>
          <b>sağlık ${h}${lat}</b></div>`);
      }
    }
  } catch (_) {}
  try {
    const r = await api("/api/reminders");
    const rs = r.reminders || [];
    const en = rs.filter(x => x.enabled !== false);
    const upcoming = en.map(x => x.next_fire).filter(Boolean).sort()[0];
    const fired = en.filter(x => x.last_fired).length;
    out.push('<div style="color:var(--text-dim);margin:6px 0 2px">Hatırlatıcılar</div>');
    out.push(`<div class="kv"><span>Aktif</span><b>${en.length} / ${rs.length}</b></div>`);
    out.push(`<div class="kv"><span>Sonraki tetik</span><b>${
      upcoming ? new Date(upcoming).toLocaleString("tr-TR",
        {day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit"})
      : "yok"}</b></div>`);
    out.push(`<div class="kv"><span>Hiç ateşlenmemiş</span><b>${en.length - fired}</b></div>`);
  } catch (_) {}
  el.innerHTML = out.join("") || '<span style="color:var(--text-dim)">veri yok</span>';
}

// ⚡ Canlı işlemler — aktivite akışı + koşan ajan run'ları + arka plan
// işleri. Ucuz uçlar; refreshDurumLive'a da dahil (panel gerçekten
// "canlı" hissetsin).
async function loadDurLive() {
  const el = $("#dur-live");
  if (!el) return;
  const out = [];
  try {
    const [act, runs, jobs] = await Promise.all([
      api("/api/activity").catch(() => null),
      api("/api/agentruns?status=running&limit=5").catch(() => null),
      api("/api/jobs").catch(() => null)]);
    for (const it of ((act && act.items) || []))
      out.push(`<div class="kv"><span>⚙</span>
        <b style="font-weight:400">${escapeHtml(it.text)}</b></div>`);
    const ago = ts => {
      const s = Math.max(0, Math.round(Date.now() / 1000 - (ts || 0)));
      return s < 60 ? s + "sn" : s < 3600 ? Math.round(s / 60) + "dk"
        : Math.round(s / 3600) + "sa";
    };
    for (const r of ((runs && runs.runs) || []))
      out.push(`<div class="kv"><span>🤖 ajan</span>
        <b style="font-weight:400">${escapeHtml((r.message || "").slice(0, 70))}
        <small style="color:var(--text-dim)"> · ${ago(r.created_at)}</small></b></div>`);
    for (const j of (((jobs && jobs.jobs) || [])
                     .filter(j => j.status === "running")))
      out.push(`<div class="kv"><span>📦 iş</span>
        <b style="font-weight:400">${escapeHtml(j.label || j.kind || j.id)}
        <small style="color:var(--text-dim)"> · ${ago(j.ts_start)}</small></b></div>`);
    if (!out.length)
      out.push('<span style="color:var(--text-dim)">Şu an çalışan iş yok — her şey boşta.</span>');
  } catch (_) {}
  el.innerHTML = out.join("");
}

// 🤖 Otonomi — aktif otopilotlar (ayarlar'dan) + son otonom kararlar.
// /api/autonomy-log tüm journal'ı tarar → yalnızca tam render'da
// çağrılır, refreshDurumLive'a dahil değil.
async function loadDurAuto() {
  const el = $("#dur-auto");
  if (!el) return;
  const st = appSettings || {};
  const ms = st.models || {}, md = st.media || {};
  let gpuSt = null;
  try { gpuSt = await api("/api/gpu"); } catch (_) {}
  const brakeLive = gpuSt
    ? (gpuSt.busy
       ? ` · şu an meşgul (%${gpuSt.util_pct ?? "?"})`
       : ` · şu an boşta (%${gpuSt.util_pct ?? "?"})`)
    : "";
  const out = [
    `<div class="kv"><span>Kullanılmayan modeli boşalt</span>
     <b>${ms.idle_unload_seconds > 0
       ? "~" + Math.round(ms.idle_unload_seconds / 60) + " dk boşta kalınca"
       : "kapalı"}</b></div>`,
    `<div class="kv"><span>Ağır işleri GPU'ya göre ertele</span>
     <b>GPU çok yoğunsa veya başka bir program ekran kartı
       belleğini çok kullanıyorsa video/büyük model işini bekletir` +
     `${brakeLive}</b></div>`,
    `<div class="kv"><span>İşi uygun modele yönlendir</span>
     <b>${ms.auto_route ? "açık" : "kapalı"}</b></div>`,
    `<div class="kv"><span>Zor işte güçlü modele geç</span>
     <b>${ms.auto_escalate !== false ? "açık" : "kapalı"}</b></div>`,
    `<div class="kv"><span>Sık onayladıklarını öğren</span>
     <b>onay kalıbına göre bazı yazmaları otomatik geçirir</b></div>`,
    `<div class="kv"><span>Görsel için ComfyUI'ı kendisi aç</span>
     <b>${md.comfyui_autostart ? "açık" : "kapalı"}</b></div>`,
    `<div class="kv"><span>WhatsApp'a kendisi cevap versin</span>
     <b>${(st.whatsapp || {}).auto_reply ? "açık" : "kapalı"}</b></div>`,
    `<div style="color:var(--text-dim);margin:8px 0 2px">Son kendi-kararları</div>`];
  try {
    const r = await api("/api/autonomy-log?limit=8&hours=168");
    const rows = (r.entries || []).slice(-8).reverse();
    if (!rows.length) {
      out.push('<span style="color:var(--text-dim)">Son 7 günde kayıt yok.</span>');
    }
    const KIND = {auto_approved: "otomatik onay", health: "sağlık",
                  error_pattern: "hata örüntüsü", autonomy: "otonomi"};
    for (const e of rows)
      out.push(`<div class="kv"><span>${KIND[e.kind] || e.kind} · ${
        new Date(e.ts * 1000).toLocaleString("tr-TR",
          {day: "2-digit", month: "2-digit", hour: "2-digit",
           minute: "2-digit"})}</span>
        <b style="font-weight:400;font-size:11.5px">${escapeHtml(
          e.summary || "")}</b></div>`);
  } catch (_) {
    out.push('<span style="color:var(--text-dim)">günlük alınamadı</span>');
  }
  el.innerHTML = out.join("");
}

// ⚙ Koşul kuralları — kontrol merkezi: her kuralın güncel metrik
// değeri, tetik durumu, son ateşlenme ve ☐ duraklatma. Değişiklik
// PUT /api/settings/kosullar ile tüm listeyi geri yazar.
async function loadDurConditions() {
  const el = $("#dur-cond");
  if (!el) return;
  try {
    const r = await api("/api/conditions");
    const items = r.items || [];
    if (!items.length) {
      el.innerHTML = '<span style="color:var(--text-dim)">Kural yok — ' +
        'Ayarlar → Koşullar\'dan ekleyebilirsin.</span>';
      return;
    }
    const UNIT = {gpu_temp: "°C", vram_used_gb: " GB", ram_free_gb: " GB"};
    const unit = m => UNIT[m] || (String(m).endsWith("_pct") ? "%" : "");
    el.innerHTML = items.map(c => {
      const val = c.value == null ? "—" : c.value + unit(c.metrik);
      const st = !c.enabled
        ? '<span style="color:var(--text-dim)">⏸</span>'
        : c.hit ? '<span style="color:#e06c75">● aktif</span>'
        : '<span style="color:#9ece6a">○</span>';
      const lf = c.last_fire
        ? new Date(c.last_fire * 1000).toLocaleString("tr-TR",
            {day: "2-digit", month: "2-digit", hour: "2-digit",
             minute: "2-digit"})
        : "—";
      return `<div class="kv" style="align-items:flex-start">
        <span style="flex:1;min-width:0">
          <label style="display:flex;gap:6px;align-items:center;
            cursor:pointer">
            <input type="checkbox" class="cond-en" data-i="${c.i}"
              ${c.enabled ? "checked" : ""}>
            <b>${escapeHtml(c.metrik)} ${escapeHtml(c.op)} ` +
            `${escapeHtml(String(c.deger))}${unit(c.metrik)}</b>
          </label>
          <small style="color:var(--text-dim);display:block;
            margin-left:22px">${c.mesaj ? escapeHtml(c.mesaj) + " · " : ""}` +
          `şu an ${val} · son tetik: ${lf}</small>
        </span><b>${st}</b></div>`;
    }).join("");
    el.querySelectorAll(".cond-en").forEach(cb => cb.onchange = async () => {
      const i = +cb.dataset.i;
      const rules = (r.rules || []).map((rule, idx) =>
        idx === i ? {...rule, enabled: cb.checked} : rule);
      cb.disabled = true;
      try {
        const res = await api("/api/settings/kosullar", {
          method: "PUT", headers: {"Content-Type": "application/json"},
          body: JSON.stringify({rules})});
        const err = apiErr(res);
        if (err) { toast("Ayar kaydedilemedi: " + err); cb.disabled = false; return; }
        toast(cb.checked ? "Kural etkinleştirildi" : "Kural duraklatıldı");
        loadDurConditions();
      } catch (e) { toast("Ayar kaydedilemedi: " + e); cb.disabled = false; }
    });
  } catch (_) {
    el.innerHTML = '<span style="color:var(--text-dim)">koşullar alınamadı</span>';
  }
}

// Sağlık skoru — 6 bileşenin ağırlıklı toplamı (100 üzerinden) +
// her düşüşün "neden"i. journal/stats tüm dosyayı tarar → live
// refresh'te draw24h ile aynı 30sn throttle'a bağlı.
async function loadDurScore() {
  const num = $("#dur-score-num"), fill = $("#dur-score-fill"),
        why = $("#dur-score-why");
  if (!num) return;
  try {
    const [s, g, js, pd] = await Promise.all([
      api("/api/status").catch(() => null),
      api("/api/gpu").catch(() => null),
      api("/api/journal/stats?hours=1&baseline_hours=24").catch(() => null),
      api("/api/pending").catch(() => null)]);
    let score = 0;
    const reasons = [];
    const gb = mb => mb == null ? null : (mb / 1024).toFixed(1);
    // 1) Model erişimi — 30p, kritik
    if (s?.llm?.reachable) score += 30;
    else reasons.push("model sunucusu kapalı — sohbet çalışmaz");
    // 2) Boş VRAM — 20p
    const vf = s?.media?.vram_free_mb ?? s?.resources?.vram_free_mb;
    if (vf == null) score += 10;
    else if (vf >= 12288) score += 20;
    else if (vf >= 9216) { score += 14; reasons.push(`ekran kartında boş yer ${gb(vf)} GB — ağır işler yavaşlar`); }
    else { score += 4; reasons.push(`ekran kartında boş yer ${gb(vf)} GB — kritik`); }
    // 3) Boş RAM — 15p
    const rf = s?.resources?.ram_free_mb;
    if (rf == null) score += 8;
    else if (rf >= 8192) score += 15;
    else if (rf >= 4096) { score += 9; reasons.push(`sistem belleğinde boş yer ${gb(rf)} GB`); }
    else { score += 3; reasons.push(`sistem belleğinde boş yer ${gb(rf)} GB — kritik`); }
    // 4) GPU sağlığı — 15p (son örnek)
    const hist = ((g && g.history) || []).filter(p => p.util != null);
    const last = hist[hist.length - 1];
    if (!last) score += 10;
    else {
      const t = last.temp_c, u = last.util;
      if (t != null && t >= 85) { score += 2; reasons.push(`GPU ${t}°C — çok sıcak`); }
      else if (u >= 95) { score += 5; reasons.push(`GPU %${u} dolu — her şey yavaşlar`); }
      else if (t != null && t >= 78) { score += 10; reasons.push(`GPU ${t}°C`); }
      else score += 15;
    }
    // 5) Hata oranı (son 1sa) — 10p
    if (js && js.entries >= 5) {
      const er = js.error_rate || 0;
      if (er === 0) score += 10;
      else if (er < 0.02) { score += 8; reasons.push(`son 1sa ${js.errors} hata`); }
      else if (er < 0.05) { score += 5; reasons.push(`son 1sa ${js.errors} hata — yükseliyor`); }
      else { score += 2; reasons.push(`son 1sa ${js.errors} hata — yüksek`); }
    } else score += 10;
    // 6) Bekleyen onay — 10p
    const pc = (pd && pd.count) || 0;
    if (pc === 0) score += 10;
    else if (pc <= 2) { score += 7; reasons.push(`${pc} onay bekliyor`); }
    else if (pc <= 5) { score += 4; reasons.push(`${pc} onay birikmiş`); }
    else { score += 1; reasons.push(`${pc} onay bekliyor — kuyruk tıkalı`); }
    score = Math.max(0, Math.min(100, Math.round(score)));
    const col = score >= 80 ? "#9ece6a" : score >= 50 ? "#e0a050" : "#e06c75";
    const icon = score >= 80 ? "🟢" : score >= 50 ? "🟡" : "🔴";
    num.textContent = `${icon} ${score}`;
    num.style.color = col;
    fill.style.width = score + "%";
    fill.style.background = col;
    // Neden metinleri tıklanabilir — ilgili bölüme götürür
    const WHY_SEC = r => /model sunucusu|VRAM|ekran kartı|belleğinde boş/
      .test(r) ? "modeller"
      : /onay/.test(r) ? "bildirimler"
      : /hata/.test(r) ? "isler" : null;
    why.innerHTML = reasons.length
      ? reasons.slice(0, 4).map(r => {
          const sec = WHY_SEC(r);
          const t = escapeHtml(r);
          return sec
            ? `<span class="dur-why" data-sec="${sec}" ` +
              `style="cursor:pointer;border-bottom:1px dotted ` +
              `var(--text-dim)" title="Bölüme git">${t}</span>`
            : t;
        }).join(" · ")
      : '<span style="color:#9ece6a">her şey yolunda</span>';
    why.querySelectorAll(".dur-why").forEach(el => el.onclick = () =>
      openSection(el.dataset.sec));
    why.title = reasons.join("\n");
    // Anomali bandı — son 1sa, 24sa baseline'ına göre sapma
    const an = $("#dur-anomaly");
    if (an) {
      const bl = js && js.baseline, notes = [];
      if (bl && bl.entries_per_hour >= 5) {
        if (js.entries === 0)
          notes.push("son 1 saatte neredeyse hiç kayıt yok — sistem sessiz");
        else if (js.entries < bl.entries_per_hour * 0.15)
          notes.push(`aktivite normalin çok altında ` +
            `(${js.entries}/sa, baz ~${bl.entries_per_hour}/sa)`);
      }
      if (js && js.errors >= 3 && bl &&
          (js.error_rate || 0) >= Math.max((bl.error_rate || 0) * 3, 0.03))
        notes.push(`hata sıklığı yükseliyor (${js.errors} hata/sa)`);
      an.innerHTML = notes.length
        ? '⚠ ' + notes.map(escapeHtml).join(" · ") : "";
      an.style.color = notes.length ? "#e0a050" : "";
    }
  } catch (_) { num.textContent = "—"; }
}

// J6 — journal kind dağılımı (son N kayıt)
async function loadDurIntents() {
  const el = $("#dur-intents");
  if (!el) return;
  try {
    const j = await api("/api/journal?limit=200");
    const cnt = {};
    for (const e of (j.entries || [])) cnt[e.kind || "?"] = (cnt[e.kind || "?"] || 0) + 1;
    const rows = Object.entries(cnt).sort((a, b) => b[1] - a[1]);
    const max = rows.length ? rows[0][1] : 1;
    const LABEL = {chat: "sohbet", tool: "araç", security: "güvenlik",
      policy_decision: "politika", model: "model", agent: "ajan",
      media: "medya", reminder: "hatırlatıcı", research: "araştırma",
      verify: "doğrulama", system: "sistem"};
    el.innerHTML = rows.map(([k, n]) => `
      <div style="display:flex;align-items:center;gap:6px;margin:2px 0">
        <span style="width:76px;color:var(--text-dim)">${LABEL[k] || k}</span>
        <div style="flex:1;height:10px;background:var(--bg-elev);border-radius:3px;overflow:hidden">
          <div style="width:${Math.round(n / max * 100)}%;height:100%;
            background:var(--accent)"></div></div>
        <b style="width:24px;text-align:right">${n}</b></div>`).join("");
  } catch (_) { el.textContent = "alınamadı"; }
}

// ---------- durum grafikleri hover ipucu ----------
let _durTip = null;
function _tipShow(txt, cx, cy) {
  if (!_durTip) {
    _durTip = document.createElement("div");
    _durTip.id = "dur-tip";
    _durTip.style.cssText = "position:fixed;z-index:9999;pointer-events:none;" +
      "background:var(--bg-elev,#222);color:var(--text,#ddd);" +
      "border:1px solid var(--border,#444);border-radius:6px;" +
      "padding:4px 8px;font-size:11px;max-width:280px;" +
      "box-shadow:0 4px 14px rgba(0,0,0,.4);display:none";
    document.body.appendChild(_durTip);
  }
  _durTip.textContent = txt;
  _durTip.style.display = "block";
  const r = _durTip.getBoundingClientRect();
  _durTip.style.left = Math.min(cx + 12, innerWidth - r.width - 8) + "px";
  _durTip.style.top = Math.min(cy + 14, innerHeight - r.height - 8) + "px";
}
function _tipHide() { if (_durTip) _durTip.style.display = "none"; }
function _durHover(cv, count, fmt) {
  cv._durCount = count;
  cv._durFmt = fmt;   // her yenilemede güncel veriyle tazelenir
  if (cv._durBound) return;
  cv._durBound = true;
  cv.style.cursor = "crosshair";
  cv.addEventListener("mousemove", e => {
    const r = cv.getBoundingClientRect();
    if (!r.width) return;
    const n = cv._durCount || 1;
    const i = Math.max(0, Math.min(n - 1,
      Math.floor((e.clientX - r.left) / r.width * n)));
    const t = cv._durFmt && cv._durFmt(i);
    if (t) _tipShow(t, e.clientX, e.clientY); else _tipHide();
  });
  cv.addEventListener("mouseleave", _tipHide);
}

async function draw24h() {
  const cv = $("#dur-24h");
  if (!cv) return;
  _dur24hAt = Date.now();
  try {
    const r = await api("/api/journal/hours?hours=24");
    const col = {sec: "#e06c75", pol: "#e0a050", act: "#6ea8fe"};
    // sunucu index 0 = içinde bulunulan saat → grafik için ters çevir
    const buckets = (r.buckets || []).slice().reverse()
      .map(b => ({sec: b.sec || 0, pol: b.pol || 0, act: b.act || 0}));
    while (buckets.length < 24)
      buckets.unshift({sec: 0, pol: 0, act: 0});
    const max = Math.max(...buckets.map(b => b.sec + b.pol + b.act), 1);
    const ctx = cv.getContext("2d");
    const w = cv.width, h = cv.height, bw = w / 24;
    ctx.clearRect(0, 0, w, h);
    buckets.forEach((b, i) => {
      const tot = b.sec + b.pol + b.act;
      if (!tot) {
        ctx.fillStyle = "var(--bg-elev, #333)";
        ctx.fillRect(i * bw + 1, h - 4, bw - 2, 2);
        return;
      }
      // alttan üste: act → pol → sec
      let y = h - 2;
      for (const c of ["act", "pol", "sec"]) {
        const seg = (b[c] / max) * (h - 6);
        ctx.fillStyle = col[c];
        ctx.fillRect(i * bw + 1, y - seg, bw - 2, seg);
        y -= seg;
      }
    });
    const nowMs = Date.now();
    const fmtT = ts => {
      const d = new Date(ts);
      return String(d.getHours()).padStart(2, "0") + ":" +
             String(d.getMinutes()).padStart(2, "0");
    };
    _durHover(cv, 24, i => {
      const b = buckets[i], tot = b.sec + b.pol + b.act;
      const hAgo = 23 - i;
      return `${fmtT(nowMs - (hAgo + 1) * 3600e3)}–` +
        `${fmtT(nowMs - hAgo * 3600e3)} (~${hAgo} sa önce): ` +
        `${tot} kayıt — güvenlik ${b.sec} · politika ${b.pol} · diğer ${b.act}`;
    });
    const total = buckets.reduce((a, b) => a + b.sec + b.pol + b.act, 0);
    const secs = buckets.reduce((a, b) => a + b.sec, 0);
    const peakH = buckets.indexOf(buckets.reduce((a, b) =>
      (b.sec + b.pol + b.act) > (a.sec + a.pol + a.act) ? b : a));
    $("#dur-24h-n").innerHTML =
      ` ${total} kayıt` + (secs ? ` · <span style="color:#e06c75">${secs} güvenlik</span>` : "") +
      ` · <span style="color:#e0a050">■</span>politika <span style="color:#6ea8fe">■</span>diğer` +
      ` · tepe: ${23 - peakH}sa önce` +
      ` · <span style="opacity:.7">-24s</span>―――――――――――――――――― <span style="opacity:.7">şimdi</span>`;
  } catch (e) {
    const n = $("#dur-24h-n");
    if (n) n.textContent = "alınamadı";
  }
}

// Sağlıksız tur trendi — /api/health/trend (sunucuda 60sn cache;
// kind="health" yalnızca warn/bad turları içerir, "ok" yazılmaz).
async function drawHealthTrend() {
  const cv = $("#dur-health");
  if (!cv) return;
  try {
    const d = await api("/api/health/trend?hours=24");
    const items = (d.items || []).slice().reverse();  // eski → yeni
    const ctx = cv.getContext("2d");
    const w = cv.width, h = cv.height;
    ctx.clearRect(0, 0, w, h);
    const total = items.reduce((a, b) => a + (b.n || 0), 0);
    if (!total) {
      $("#dur-health-n").textContent =
        "son 24s sağlıksız tur yok — temiz";
      return;
    }
    const max = Math.max(...items.map(i => i.n || 0), 1);
    const bw = w / items.length;
    items.forEach((it, i) => {
      const n = it.n || 0;
      if (!n) return;
      const bh = Math.max(2, (n / max) * (h - 6));
      const badFrac = n ? (it.bad || 0) / n : 0;
      ctx.fillStyle = badFrac >= 0.5 ? "#e06c75"
        : badFrac > 0 ? "#e0a050" : "#9ece6a";
      ctx.fillRect(i * bw + 1, h - 3 - bh, Math.max(1, bw - 2), bh);
    });
    const badN = items.reduce((a, b) => a + (b.bad || 0), 0);
    $("#dur-health-n").textContent =
      `24s'de ${total} sağlıksız tur` + (badN ? ` (${badN} kötü)` : "");
  } catch (_) {
    $("#dur-health-n").textContent = "alınamadı";
  }
}

async function drawGpuHist() {
  const cv = $("#dur-gpu");
  if (!cv) return;
  try {
    const g = await api("/api/gpu");
    const hist = (g.history || []).filter(p => p.util != null);
    const ctx = cv.getContext("2d");
    const w = cv.width, h = cv.height;
    ctx.clearRect(0, 0, w, h);
    if (!hist.length) {
      $("#dur-gpu-n").textContent = "örnek yok — izleyici 30sn'de bir dolar";
      return;
    }
    const util = hist.map(p => p.util);
    const busyN = util.filter(u => u >= 85).length;
    ctx.strokeStyle = "#6ea8fe"; ctx.lineWidth = 1.5;
    ctx.beginPath();
    util.forEach((u, i) => {
      const x = (i / Math.max(util.length - 1, 1)) * (w - 4) + 2;
      const y = h - 4 - (u / 100) * (h - 10);
      i ? ctx.lineTo(x, y) : ctx.moveTo(x, y);
    });
    ctx.stroke();
    // %85 auto-pause eşiği
    const ty = h - 4 - 0.85 * (h - 10);
    ctx.strokeStyle = "rgba(224,96,117,.5)"; ctx.setLineDash([3, 3]);
    ctx.beginPath(); ctx.moveTo(0, ty); ctx.lineTo(w, ty); ctx.stroke();
    ctx.setLineDash([]);
    const last = hist[hist.length - 1];
    const avg = Math.round(util.reduce((a, b) => a + b, 0) / util.length);
    const peak = Math.max(...util);
    const temps = hist.map(p => p.temp_c).filter(t => t != null);
    const avgT = temps.length
      ? Math.round(temps.reduce((a, b) => a + b, 0) / temps.length) : null;
    _durHover(cv, Math.max(util.length, 1), i => {
      const p = hist[Math.min(i, hist.length - 1)];
      if (!p) return "";
      const ago = hist.length > 1
        ? ` · ~${Math.round((hist.length - 1 - i) * 30 / 60 * 10) / 10} dk önce` : "";
      return `GPU %${p.util} util · ${p.temp_c ?? "?"}°C${ago}` +
        (p.mem_mb != null ? ` · ${p.mem_mb} MB` : "");
    });
    $("#dur-gpu-n").innerHTML =
      ` son: %${last.util} · ${last.temp_c ?? "?"}°C · ` +
      `${g.busy ? '<span style="color:#e06c75">⏸ meşgul</span>' : "boşta"}` +
      ` · ort %${avg} / zirve %${peak}` +
      (avgT ? ` · ort ${avgT}°C` : "") +
      (g.external_gpu?.length
        ? ` · <span style="color:#e0a050">${g.external_gpu.length} dış GPU prosesi</span>` : "") +
      (busyN ? ` · <span style="color:#e0a050">${busyN} örnek eşik üstü</span>` : "");
    // ağır dış prosesler — isimleri göster (auto-pause sebebi)
    const heavy = (g.external_gpu || []).filter(a => a.mem_mb >= 500);
    if (heavy.length) {
      $("#dur-gpu-n").innerHTML += `<br><small style="color:#e0a050">ağır:
        ${heavy.slice(0, 4).map(a => escapeHtml(a.name) + " (" + a.mem_mb + "MB)").join(", ")}
        ${heavy.length > 4 ? "…" : ""}</small>`;
    }
    $("#dur-gpu-n").title = "nvidia-smi util% geçmişi — 30sn örneklem";
  } catch (e) {}
}

// ---------- model yöneticisi ----------
async function refreshStatus() {
  try {
    const s = await api("/api/status");
    $("#st-llm") && ($("#st-llm").textContent = s.llm.reachable ? "çalışıyor" : "kapalı");
    $("#dot-llm").className = "dot " + (s.llm.reachable ? "on" : "off");
    const lm = s.llm.loaded_model || "";
    $("#mode-label").textContent = s.mode;
    const ms = $("#mode-select");
    if (ms && ms.value !== s.mode && [...ms.options].some(o => o.value === s.mode))
      ms.value = s.mode;
    // durum çubuğu
    $("#sb-model").textContent = "model: " + (s.active_model || "yok");
    $("#sb-mode").textContent = "mod: " + s.mode;
    const vf = s.media?.vram_free_mb ?? s.resources?.vram_free_mb;
    $("#sb-vram").textContent = vf != null
      ? `VRAM boş: ${Math.round(vf / 1024 * 10) / 10} GB` : "";
    $("#sb-vram").style.color = vf != null && vf < 9216 ? "var(--accent-warm)" : "";
    // Model Yöneticisi açıkken VRAM doluluk çubuğunu yerinde tazele —
    // tam panel rebuild'i yerine sadece dolgu genişliği + metin
    // (15sn'de bir koşan bu fetch ekstra istek üretmez).
    const vb = $("#vram-bar");
    if (activeSec === "modeller" && vb && vf != null) {
      const ft = $("#vram-free-txt");
      if (ft) ft.textContent = vf >= 1024
        ? (vf / 1024).toFixed(1) + " GB" : vf + " MB";
      const tot = parseFloat(vb.dataset.totalMb) || 0;
      if (tot > 0) {
        const pct = Math.max(0, Math.min(100,
          Math.round(100 * (tot - vf) / tot)));
        const f = $("#vram-fill"), t = $("#vram-txt");
        if (f) {
          f.style.width = pct + "%";
          f.style.background = pct > 90 ? "#e06c75"
            : pct > 70 ? "#e0a050" : "var(--ok,#4caf50)";
        }
        if (t) t.textContent =
          `%${pct} dolu · ${vf >= 1024
            ? (vf / 1024).toFixed(1) + " GB" : vf + " MB"} boş`;
      }
    }
    loadSuggestions?.();   // Öneri Motoru — 60sn backend cache'li
    // Karakter rozeti — /karakter ile aynı kaynak, ucuz JSON
    try {
      const ch = await api("/api/character");
      updateCharBadge(ch);
    } catch (_) {}
  } catch (e) {}
}
// Karakter rozeti + kartı — #sb-char tıkla → ilerleme kartı.
// Veri /api/character'dan (character.status()); /karakter komutu
// aynı kaynağın metin dökümünü verir.
// Seviye atlama kutlaması — chat meta'sındaki leveled sinyaliyle
// çağrılır. Kart: yeni basamak + kazandığı yetenekler + bu turda
// açılan rozetler (localStorage ile önceki rozet seti karşılaştırılır).
async function celebrateLevelup(info) {
  let ch = null;
  try { ch = await api("/api/character"); } catch (_) {}
  const lvl = (ch && ch.level) || (info && info.leveled) || "?";
  // Bu basamağın açtığı yetenekler — ladder'da bir önceki basamağın
  // yetenekleri düşülür.
  let unlocks = [];
  const ladder = (ch && ch.ladder) || [];
  const idx = ladder.findIndex(l => l.name === lvl);
  if (idx >= 0) {
    const prev = new Set(idx > 0 ? (ladder[idx - 1].unlocks || []) : []);
    unlocks = (ladder[idx].unlocks || []).filter(u => !prev.has(u));
  }
  // Yeni açılan rozetler — localStorage'daki bilinen setle fark
  let newAch = [];
  try {
    const seen = new Set(JSON.parse(localStorage.getItem("marjio_ach") || "[]"));
    const all = ((ch && ch.achievements) || []).filter(a => a.unlocked);
    newAch = all.filter(a => !seen.has(a.id)).map(a => a.name);
    localStorage.setItem("marjio_ach",
      JSON.stringify(all.map(a => a.id)));
  } catch (_) {}
  let el = document.getElementById("lv-celebrate");
  if (el) el.remove();
  el = document.createElement("div");
  el.id = "lv-celebrate";
  el.className = "lv-celebrate";
  el.innerHTML = `
    <div class="lvc-card">
      <div class="lvc-emoji">🎉</div>
      <div class="lvc-title">Seviye atlandı!</div>
      <div class="lvc-level">${escapeHtml(lvl)}</div>
      ${unlocks.length ? `<div class="lvc-unlocks">${unlocks.map(u =>
        `<span class="lvc-unlock">✦ ${escapeHtml(u)}</span>`).join("")}</div>` : ""}
      ${newAch.length ? `<div class="lvc-ach">🏅 ${newAch.map(escapeHtml).join(" · ")}</div>` : ""}
      <div class="lvc-hint">devam et — Marjio yeni gücünü kullanıyor</div>
    </div>`;
  el.onclick = () => el.remove();
  document.body.appendChild(el);
  setTimeout(() => el.classList.add("show"), 30);
  setTimeout(() => { el.classList.remove("show");
    setTimeout(() => el.remove(), 600); }, 9000);
}

function updateCharBadge(ch) {
  const el = $("#sb-char");
  if (!el || !ch || !ch.level) return;
  const pct = ch.next_level
    ? Math.round((ch.progress || 0) * 100)
    : null;
  el.textContent = `🎭 ${ch.level}` + (pct != null ? ` %${pct}` : " ★");
  el.style.cursor = "pointer";
  el.title = "Karakter seviyesi — tıkla: detay kartı";
}
function closeCharPop() {
  const p = document.getElementById("char-pop");
  if (p) p.classList.remove("open");
}
async function toggleCharPop() {
  const p = document.getElementById("char-pop");
  if (!p) return;
  if (p.classList.contains("open")) { closeCharPop(); return; }
  let ch;
  try { ch = await api("/api/character"); }
  catch (e) { toast("Karakter durumu okunamadı"); return; }
  if (!ch || !ch.level) return;
  const esc = escapeHtml;
  const bar = (pct, cls) =>
    `<div class="cp-bar ${cls || ""}"><i style="width:${Math.max(2, Math.min(100, pct))}%"></i></div>`;
  const xpPct = ch.next_xp
    ? Math.round((ch.xp / ch.next_xp) * 100) : 100;
  const formCls = ch.form >= 70 ? "" : ch.form >= 40 ? "low" : "bad";
  const formIcon = ch.form >= 70 ? "🟢" : ch.form >= 40 ? "🟡" : "🔴";
  const kl = ch.kind_labels || {};
  const kindTr = k => kl[k] || k;
  const topSrc = Object.entries(ch.events || {})
    .sort((a, b) => b[1] - a[1]).slice(0, 4)
    .map(([k, v]) => `${esc(kindTr(k))} ×${v}`).join(" · ");
  const recent = (ch.recent || []).slice(-3).reverse()
    .map(e => `<div class="cp-row"><span>${esc(e.label || kindTr(e.kind) || "")}</span>` +
      `<span>${e.xp ? `+${e.xp} XP` : ""}${e.form ? ` form ${e.form > 0 ? "+" : ""}${e.form}` : ""}</span></div>`).join("");
  const ach = ch.achievements || [];
  const achUp = ach.filter(a => a.unlocked).length;
  const achHtml = ach.length
    ? `<div class="cp-row" style="display:block"><span style="color:var(--text-dim)">🏅 Başarımlar (${achUp}/${ach.length}):</span><br>` +
      ach.map(a =>
        `<span class="ach ${a.unlocked ? "on" : "off"}" ` +
        `title="${esc(a.desc || "")}">${a.unlocked ? "🏅" : "🔒"} ${esc(a.name)}</span>`).join("") +
      `</div>` : "";
  p.innerHTML = `
    <div class="cp-title">🎭 ${esc(ch.level)}` +
      (ch.next_level ? ` <small style="color:var(--text-dim)">→ ${esc(ch.next_level)}</small>` : " ★") +
      `</div>
    <div class="cp-row"><span>XP</span><span>${ch.xp}${ch.next_xp ? ` / ${ch.next_xp}` : ""}</span></div>
    ${ch.next_xp ? bar(xpPct) : ""}
    <div class="cp-row"><span>Form ${formIcon}</span><span>%${ch.form}</span></div>
    ${bar(ch.form, "form " + formCls)}
    <div class="cp-row"><span>Bugün</span><span>${ch.day_xp}/${ch.day_cap} XP</span></div>
    ${bar(Math.round(ch.day_xp / Math.max(1, ch.day_cap) * 100))}
    ${(ch.unlocks || []).length ? `<div class="cp-row" style="display:block"><span style="color:var(--text-dim)">Açık yetenekler:</span><br>${ch.unlocks.map(esc).join(", ")}</div>` : ""}
    ${achHtml}
    ${topSrc ? `<div class="cp-note">XP kaynakları: ${topSrc}</div>` : ""}
    ${recent ? `<div class="cp-note">Son olaylar:<br>${recent}</div>` : ""}
    <div class="cp-note">Tam döküm için: <code>/karakter</code></div>`;
  // rozete göre konumlan — statusbar üstünde, taşarsa alta
  const r = document.getElementById("sb-char").getBoundingClientRect();
  p.classList.add("open");
  const pr = p.getBoundingClientRect();
  let left = Math.min(r.left, innerWidth - pr.width - 8);
  let top = r.top - pr.height - 6;
  if (top < 8) top = r.bottom + 6;
  p.style.left = Math.max(8, left) + "px";
  p.style.top = top + "px";
}
(function () {
  const el = document.getElementById("sb-char");
  if (el) el.onclick = e => { e.stopPropagation(); toggleCharPop(); };
  document.addEventListener("click", e => {
    const p = document.getElementById("char-pop");
    if (p && p.classList.contains("open") &&
        !p.contains(e.target) && e.target.id !== "sb-char")
      closeCharPop();
  });
  document.addEventListener("keydown", e => {
    if (e.key === "Escape") closeCharPop();
  });
})();

// 2.2.13 — durum çubuğu model alanı: tıkla → model işlemleri menüsü
(function () {
  const el = document.getElementById("sb-model");
  if (!el) return;
  el.style.cursor = "pointer";
  el.title = "Model işlemleri";
  el.onclick = e => {
    e.stopPropagation();
    ctxMenu(e.clientX, e.clientY, [
      {icon: "🧠", label: "Modeli serbest bırak (RAM/VRAM boşalt)",
       fn: async () => {
         toast("Model boşaltılıyor…");
         try {
           const r = await api("/api/models/stop", {method: "POST"});
           toast((r.stopped || r.ok)
             ? "✓ Model serbest bırakıldı" : "Model zaten yüklü değil");
           refreshStatus();
         } catch (err) { toast("Hata: " + err); }
       }},
      {icon: "🔄", label: "Durumu yenile", fn: () => refreshStatus()},
    ]);
  };
})();

// GPU canlı grafiği — son ~5 dk VRAM doluluk örnekleri
const gpuHist = [];
async function pollGpu() {
  const cv = $("#sb-gpu");
  if (!cv) return;
  const ctx = cv.getContext("2d");
  try {
    const g = await api("/api/gpu");
    if (!g.ok) { cv.title = "GPU: " + (g.error || "yok"); return; }
    const pct = g.mem_total_mb ? g.mem_used_mb / g.mem_total_mb : 0;
    gpuHist.push(pct);
    if (gpuHist.length > 60) gpuHist.shift();
    cv.title = `GPU ${g.util_pct}% · VRAM ${(g.mem_used_mb/1024).toFixed(1)}/${(g.mem_total_mb/1024).toFixed(0)} GB · ${g.temp_c}°C`;
  } catch (e) { return; }
  const w = cv.width, h = cv.height;
  ctx.clearRect(0, 0, w, h);
  const n = gpuHist.length;
  if (n < 2) return;
  ctx.beginPath();
  gpuHist.forEach((v, i) => {
    const x = i / (n - 1) * w, y = h - 1 - v * (h - 2);
    i ? ctx.lineTo(x, y) : ctx.moveTo(x, y);
  });
  ctx.strokeStyle = "var(--accent, #6ea8fe)";
  ctx.lineWidth = 1.5; ctx.stroke();
  ctx.lineTo(w, h); ctx.lineTo(0, h); ctx.closePath();
  ctx.fillStyle = "rgba(110,168,254,.18)"; ctx.fill();
}
async function pollTelemetry() {
  try {
    const t = await api("/api/telemetry");
    const tk = t.tokens || {};
    $("#sb-tps").textContent = tk.gen_tps != null
      ? `⚡ ${tk.gen_tps} t/s` : "";
    const rf = t.ram?.free_gb;
    $("#sb-ram").textContent = rf != null ? `RAM boş: ${rf} GB` : "";
    const g = t.gpu || {};
    if (g.gpu_temp_c != null)
      $("#sb-ram").title = `GPU ${g.gpu_util_pct}% · ${g.gpu_temp_c}°C`;
  } catch (e) {}
}
let actTimer = null;
function startActivityWatch() {
  stopActivityWatch();
  actTimer = setInterval(async () => {
    try {
      const r = await api("/api/activity");
      const bar = $("#activity-bar");
      if (r.items && r.items.length) {
        bar.classList.add("show");
        bar.innerHTML = r.items.map(i => "⚙ " + i.text).join("<br>");
      } else {
        bar.classList.remove("show");
      }
    } catch (e) {}
  }, 1000);
}
function stopActivityWatch() {
  if (actTimer) { clearInterval(actTimer); actTimer = null; }
  $("#activity-bar").classList.remove("show");
}

// ---------- artifact kartları ----------
