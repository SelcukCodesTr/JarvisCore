// Marjio web arayuzu — index.html'den bolunen modul.
// Klasik script: ust seviye let/const/fonksiyonlar dosyalar
// arasinda global kapsamda paylasilir; yukleme sirasi onemli.

// 2.3.1 — uzun listeler: ilk N öğe + "tümünü göster" butonu.
// window._<liste>All bayrağı açılınca limit kalkar; buton ilgili
// render fonksiyonunu tekrar koşturur.
const LIST_LIM = 10;

// Sayaç imzası — 60sn yoklamada değişim tespiti için (poll bunu
// karşılaştırır; değişince panel yeniden çizilir).
function _ytSigOf(c) {
  return JSON.stringify({
    t: (c.tools || []).length, ct: (c.custom_tools || []).length,
    m: c.mcp?.servers, mt: c.mcp?.tools, s: c.skills?.total,
    sk: c.skills?.approved, p: c.packs?.total,
    cd: c.candidates?.pending, q: c.quarantine?.pending,
    run: c.tasks?.running, ir: c.installs_running});
}
// "veri X önce" rozeti — panel başlığındaki #cap-age'i tazeler.
function _ytAgeTick() {
  const el = document.getElementById("cap-age");
  if (!el) return;
  const ts = window._capLastFetch;
  el.textContent = ts ? `veri ${_ago(ts / 1000)}` : "veri yok";
}
// 60sn hafif yoklama — SSE yalnızca journal olaylı değişimleri
// yakalar; MCP sunucusu dışarıdan ölürse veya dosya elle
// silinirse panel bayat kalırdı. İmza değişmediyse yalnızca yaş
// rozeti tazelenir; formda yazı varken render ertelenir.
if (!window._ytPollTimer) window._ytPollTimer = setInterval(async () => {
  if (activeSec !== "yetenekler") return;
  const ae = document.activeElement;
  if (ae && /^(INPUT|TEXTAREA|SELECT)$/.test(ae.tagName) &&
      document.getElementById("panel")?.contains(ae)) return;
  try {
    const c = await api("/api/capabilities");
    window._capLastFetch = Date.now();
    const sig = _ytSigOf(c);
    if (sig !== window._ytSig) {
      window._ytSig = sig;
      renderYetenekler();
    } else _ytAgeTick();
  } catch (_) { _ytAgeTick(); }
}, 60000);
// Tırnak-duyarlı argüman bölücü — `--prompt "merhaba dünya"` veya
// boşluklu yollar tek argüman olarak korunur (split(/\s+/) bunları
// bozuyordu).
function _splitArgs(s) {
  const out = []; let cur = "", q = null;
  for (const ch of String(s || "")) {
    if (q) { if (ch === q) q = null; else cur += ch; }
    else if (ch === '"' || ch === "'") q = ch;
    else if (/\s/.test(ch)) { if (cur) { out.push(cur); cur = ""; } }
    else cur += ch;
  }
  if (cur) out.push(cur);
  return out;
}
// Yetenekler içi sekme atlama — Genel'deki sayaç satırları buraya
// deep-link verir (tab butonuna programatik tıklama).
function _ytGo(tab) {
  const b = document.querySelector(`#panel .yt-tab[data-yt="${tab}"]`);
  if (b) b.click();
}
function moreBtn(hidden, label, onClick) {
  if (!hidden) return null;
  const b = document.createElement("button");
  b.className = "pf-more";
  b.style.cssText = "margin-top:6px;width:100%;font-size:11.5px";
  b.textContent = `${label} — tümünü göster (${hidden} daha)`;
  b.onclick = onClick;
  return b;
}

async function renderYetenekler() {
  if (activeSec !== "yetenekler") return;   // geç kalan render paneli ezmesin
  const p = $("#panel");
  const g = panelStart();
  p.innerHTML = '<div class="panel-section">Yükleniyor…</div>';
  try {
    const [c, ctr, ins] = await Promise.all([
      api("/api/capabilities"), api("/api/custom-tools"),
      api("/api/capabilities/insights").catch(() => null)]);
    const ct = ctr.items || [];
    if (!panelAlive(g)) return;
    window._capInsights = ins;
    window._ctMap = {}; ct.forEach(t => { window._ctMap[t.id] = t; });
    window._capLastFetch = Date.now();
    window._ytSig = _ytSigOf(c);
    window._capTools = c.tools || [];
    const m = c.media || {};
    const _tools = c.tools || [];
    // Genel sekmesi özet hesapları — sağlık rozeti + politika override
    const _hl = c.health_24h || null;
    const _hlRate = _hl ? (_hl.error_rate || 0) : 1;
    const _hlIcon = !_hl ? "➖" : _hlRate < 0.02 ? "🟢"
      : _hlRate < 0.08 ? "🟡" : "🔴";
    const _ov = c.policy?.approval_overrides || {};
    const _ovOn = Object.values(_ov).filter(Boolean).length;
    const _mcpScan = c.mcp?.last_scan
      ? ` · son tarama ${_ago(c.mcp.last_scan)}` : "";
    const _chip = t => `<span class="chip">${t}</span>`;
    const toolChips = _tools.length > 5
      ? _tools.slice(0, 5).map(_chip).join(" ")
      : _tools.map(_chip).join(" ");
    const toolChipsMore = _tools.length > 5
      ? `<button id="tools-more" style="font-size:11.5px;margin-top:6px">
          +${_tools.length - 5} araç daha göster</button>
        <div id="tools-rest" style="display:none;margin-top:4px">${_tools.slice(5).map(_chip).join(" ")}</div>`
      : "";
    p.innerHTML = `
      <div class="yt-tabbar">
        <button class="yt-tab active" data-yt="genel">Genel</button>
        <button class="yt-tab" data-yt="araclar">Araçlar</button>
        <button class="yt-tab" data-yt="mcp">MCP</button>
        <button class="yt-tab" data-yt="ogrenme">Öğrenme</button>
      </div>
      <div class="yt-pane active" data-yt-pane="genel">
      <div class="panel-section"><h3>Yetenekler
        <small id="cap-age" style="float:right;color:var(--text-dim);
          font-weight:400;font-size:11px"></small></h3>
        <div class="kv yt-kv" data-k="health" style="cursor:pointer" title="Son 24s günlük sağlığı — günlüğe git"
             onclick="openSection('gunluk')"><span>24s sağlık</span><b>${_hlIcon}
          ${_hl ? `${_hl.entries} kayıt · ${_hl.errors} hata · %${Math.round(_hlRate * 100)}`
                : "veri yok"}</b></div>
        <div class="kv yt-kv" data-k="tools" style="cursor:pointer" title="Araçlar sekmesi"
             onclick="_ytGo('araclar')"><span>Araçlar</span><b>${(c.tools||[]).length} builtin + ${(c.custom_tools||[]).length} özel</b></div>
        <div class="kv yt-kv" data-k="models" style="cursor:pointer" title="Modeller paneli"
             onclick="openSection('modeller')"><span>Modeller</span><b>${c.models?.enabled ?? "?"}/${c.models?.total ?? "?"} aktif
          ${c.models?.active ? "· " + escapeHtml(c.models.active) : ""}</b></div>
        <div class="kv yt-kv" data-k="policy" style="cursor:pointer" title="Politika ayarları"
             onclick="openSection('ayarlar')"><span>Politika</span><b>${c.policy?.mode ?? "?"} · finans engeli aktif
          ${Object.keys(_ov).length ? `· ${_ovOn}/${Object.keys(_ov).length} onay ayarı` : ""}</b></div>
        <div class="kv yt-kv" data-k="queue" style="cursor:pointer" title="Canlı durum paneli"
             onclick="openSection('durum')"><span>Kuyruk</span><b>${c.tasks?.running ?? 0} çalışan · ${c.tasks?.queued ?? 0} sırada
          ${c.tasks?.interrupted ? `<span style="color:#e05c5c">· ⚠ ${c.tasks.interrupted} kesik</span>` : ""}
          ${c.installs_running ? `<span style="color:#e0a050">· ⏳${c.installs_running} kurulum</span>` : ""}</b></div>
        <div class="kv yt-kv" data-k="quarantine" style="cursor:pointer" title="Karantina paneli"
             onclick="openSection('karantina')"><span>Karantina</span><b>${c.quarantine?.pending ?? 0} onay bekliyor / ${c.quarantine?.total ?? 0} toplam
          <button id="q-manage" style="font-size:10.5px;margin-left:6px">Yönet</button></b></div>
        <div class="kv yt-kv" data-k="mcp" style="cursor:pointer" title="MCP sekmesi"
             onclick="_ytGo('mcp')"><span>MCP</span><b>${c.mcp?.servers ?? 0} sunucu · ${c.mcp?.tools ?? 0} araç
          ${c.mcp?.connected ? `· 🟢${c.mcp.connected} bağlı` : ""}${_mcpScan}</b></div>
        <div class="kv yt-kv" data-k="skills" style="cursor:pointer" title="Öğrenme sekmesi"
             onclick="_ytGo('ogrenme')"><span>Skill'ler</span><b>${c.skills?.total ?? 0} kayıt
          ${c.skills?.candidate ? `· 🟡${c.skills.candidate} aday` : ""}
          ${c.skills?.approved ? `· ✅${c.skills.approved} aktif` : ""}</b></div>
        <div class="kv yt-kv" data-k="packs" style="cursor:pointer" title="Öğrenme sekmesi"
             onclick="_ytGo('ogrenme')"><span>Paketler / Adaylar</span><b>${c.packs?.total ?? 0} paket ·
          ${c.candidates?.pending ?? 0} araç adayı bekliyor</b></div>
      </div>
      </div>
      <div class="yt-pane" data-yt-pane="araclar">
      <div class="panel-section"><h3>Araçlar</h3>
        <div style="display:flex;justify-content:space-between;align-items:center">
          <small style="color:var(--text-dim)">${(c.tools||[]).length} builtin + ${(c.custom_tools||[]).length} özel + adaylar</small>
          <button id="cap-all" style="font-size:11.5px">Tümünü görüntüle ⤢</button>
        </div>
        <div>${toolChips}${toolChipsMore}</div></div>
      </div>
      <div class="yt-pane" data-yt-pane="genel">
      <div class="panel-section"><h3>Medya</h3>
        <div class="kv yt-kv" data-k="stt" style="cursor:pointer" title="Medya paneli"
             onclick="openSection('medya')"><span>STT (whisper)</span><b>${m.stt?.ready ? "✓" : "—"}</b></div>
        <div class="kv yt-kv" data-k="tts" style="cursor:pointer" title="Medya paneli"
             onclick="openSection('medya')"><span>TTS (piper)</span><b>${m.tts?.ready ? "✓" : "—"}</b></div>
        <div class="kv yt-kv" data-k="video" style="cursor:pointer" title="Medya paneli"
             onclick="openSection('medya')"><span>Video (Wan2.2)</span><b>${m.video?.ready ? "✓" : "—"}</b></div>
        <div class="kv yt-kv" data-k="image" style="cursor:pointer" title="Medya paneli — ComfyUI"
             onclick="openSection('medya')"><span>Görsel (ComfyUI)</span><b>${m.image?.ready ? "✓" : "—"}${m.image?.reachable === false ? " · ⚠ kapalı" : ""}</b></div>
      </div>
      <div class="panel-section"><h3>Komutlar</h3>
        <div class="kv yt-kv" data-k="cmds" style="cursor:pointer" title="Tüm komutlar — açıklamalı liste"
             onclick="openCapModal('komut')"><span>Slash komutları</span><b>${(c.slash_commands||[]).length} komut
          <button id="cmd-list" style="font-size:10.5px;margin-left:6px">listele ⤢</button></b></div>
      </div>
      </div>
      <div class="yt-pane" data-yt-pane="araclar">
      <div class="panel-section"><h3>Özel Araçlar</h3>
        <small style="color:var(--text-dim);display:block;margin-bottom:8px">
        Tekrar ettiğin komutları "custom:" aracı olarak kaydedersin —
        Marjio bunları araç gibi çağırır. İstersen sohbette "bunu araç
        olarak kaydet" de, onayla eklenir.</small>
        <div id="ct-list">${ct.slice(0, 5).map(ctCard).join("") ||
          '<small style="color:var(--text-dim)">Özel araç yok</small>'}</div>
        ${ct.length > 5 ? `<button id="ct-more" style="font-size:11.5px;margin-top:6px">
          +${ct.length - 5} araç daha göster</button>
          <div id="ct-rest" style="display:none">${ct.slice(5).map(ctCard).join("")}</div>` : ""}
        <div style="margin-top:10px;display:flex;flex-direction:column;gap:6px">
          <input id="ct-name" placeholder="Araç adı (örn: disk-temizle)" style="font-size:12.5px">
          <input id="ct-cmd" placeholder="Komut şablonu — {args} argüman yerine geçer" style="font-size:12.5px;font-family:monospace">
          <button id="ct-add" style="font-size:12.5px">+ Araç ekle</button>
        </div>
        <small style="color:var(--text-dim);display:block;margin-top:6px">
        Her çalıştırma politika motorundan geçer — riskli komutlar onay ister.
        {args} yerine çalıştırırken verilen argüman yazılır.</small>
      </div>
      <div class="panel-section"><h3>🔍 Araç Keşfi</h3>
        <div style="display:flex;gap:6px;margin-bottom:8px">
          <input id="td-q" placeholder="Ne arıyorsun? (örn: pdf, git, medya)" style="flex:1;font-size:12.5px">
          <button id="td-go" style="font-size:12.5px">Ara</button>
        </div>
        <div id="td-list"></div>
      </div>
      </div>
      <div class="yt-pane" data-yt-pane="mcp">
      <div class="panel-section"><h3>🔌 MCP Sunucuları
        <button id="mcp-refresh" style="font-size:10.5px;margin-left:8px">🔄 Yeniden Tara</button>
        <button id="mcp-analyze" style="font-size:10.5px;margin-left:6px">🔍 Tıkanma Analizi</button></h3>
        <div id="mcp-list"></div>
        <div id="mcp-analysis" style="margin-top:8px"></div>
        <div style="margin-top:8px;display:flex;flex-direction:column;gap:6px">
          <input id="mcp-name" placeholder="Sunucu adı" style="font-size:12.5px">
          <input id="mcp-cmd" placeholder="Komut (örn: npx, python)" style="font-size:12.5px;font-family:monospace">
          <input id="mcp-args" placeholder="Argümanlar — boşlukla ayrılmış (örn: -y @modelcontextprotocol/server-filesystem C:\\proje)" style="font-size:12.5px;font-family:monospace">
          <button id="mcp-add" style="font-size:12.5px">+ MCP sunucusu ekle</button>
        </div>
        <small style="color:var(--text-dim);display:block;margin-top:6px">
        MCP araçları <code>mcp:&lt;sunucu&gt;:&lt;araç&gt;</code> adıyla
        ajana açılır; her çağrı politika onayından geçer.</small>
      </div>
      </div>
      <div class="yt-pane" data-yt-pane="ogrenme">
      <div class="panel-section"><h3>🌐 Yetenek Ara</h3>
        <small style="color:var(--text-dim);display:block;margin-bottom:8px">
        Tek arama — GitHub, MCP registry, npm ve PyPI taranır.
        Sonuçlar tipe göre gruplanır: talimat paketi, MCP sunucusu,
        kütüphane/paket, araç reposu.</small>
        <div style="display:flex;gap:6px;margin-bottom:8px">
          <input id="cap-q" placeholder="Ne lazım? (örn: kodlama, pdf, git, nvidia, test)"
            style="flex:1;min-width:0;font-size:12.5px">
          <button id="cap-go" style="font-size:12.5px;flex:none">🔍 Ara</button>
        </div>
        <div id="cap-results"></div>
      </div>
      <div class="panel-section"><h3>⭐ Skill Adayları</h3>
        <div id="skills-list"></div>
        <small style="color:var(--text-dim);display:block;margin-top:6px">
        Aynı araç zinciri 2+ kez başarıyla tekrarlanırsa aday olur;
        onaylanan skill tek tıkla yeniden çalıştırılır.</small>
      </div>
      <div class="panel-section"><h3>📦 Skill Paketleri</h3>
        <small style="color:var(--text-dim);display:block;margin-bottom:8px">
        SKILL.md bilgi paketleri — eşleşen görevde talimatları
        bağlama girer. Pasiftirler; araçlar yine onaydan geçer.</small>
        <div id="packs-list"></div>
        <div style="margin-top:8px;display:flex;gap:6px">
          <input id="pack-path" placeholder="SKILL.md veya klasör yolu"
            style="flex:1;min-width:0;font-size:12px">
          <button id="pack-add" style="font-size:12px;flex:none">Kur</button>
        </div>
        <small style="color:var(--text-dim);display:block;margin-top:6px">
        İnternetten kurmak için yukarıdaki "Yetenek Ara" kutusunu kullan.</small>
      </div>
      <div class="panel-section"><h3>🔧 Self-improve Önerileri</h3>
        <div id="selfimp-list"></div>
        <small style="color:var(--text-dim);display:block;margin-top:6px">
        Tekrarlayan hatalardan üretilen öneriler — sadece bildirilir,
        asla otomatik uygulanmaz.</small>
      </div>
      <div class="panel-section"><h3>📊 Sağlık &amp; Kullanım</h3>
        <div id="insights-box"></div>
      </div>
      <div class="panel-section"><h3>💾 Envanter</h3>
        <button id="cap-export" style="font-size:12px">⬇ Yetenek envanterini dışa aktar (JSON)</button>
        <small style="color:var(--text-dim);display:block;margin-top:6px">
        Özel araçlar + skill'ler + paketler + MCP kayıtları tek dosya —
        başka kuruluma taşımak için.</small>
      </div>
      </div>`;
    // değişim bildirimi — bir önceki render'a göre değeri değişen
    // envanter satırları kısa süre parlar (A1)
    const _prevVals = window._ytVals || {};
    const _nowVals = {};
    $$("#panel .yt-kv").forEach(el => {
      const k = el.dataset.k;
      if (!k) return;
      const v = el.textContent.replace(/\s+/g, " ").trim();
      _nowVals[k] = v;
      if (_prevVals[k] !== undefined && _prevVals[k] !== v)
        el.classList.add("yt-flash");
    });
    window._ytVals = _nowVals;
    _ytAgeTick();
  } catch (e) { if (panelAlive(g)) p.innerHTML = "Yetenekler alınamadı: " + e; }
  // alt-sekme geçişi — aktif sekme yeniden çizimlerde korunur
  $$("#panel .yt-tab").forEach(tb => tb.onclick = () => {
    window._ytTab = tb.dataset.yt;
    $$("#panel .yt-tab").forEach(x => x.classList.toggle("active", x === tb));
    $$("#panel [data-yt-pane]").forEach(pn =>
      pn.classList.toggle("active", pn.dataset.ytPane === tb.dataset.yt));
  });
  const _ytSaved = window._ytTab || "genel";
  const _ytFirst = $(`#panel .yt-tab[data-yt="${_ytSaved}"]`);
  if (_ytFirst && _ytSaved !== "genel") _ytFirst.click();
  // "Tümünü görüntüle" — araçların tam listesi modalda (arama + sayfalama)
  const capAll = $("#cap-all");
  if (capAll) capAll.onclick = openCapModal;
  const qm = $("#q-manage");
  if (qm) qm.onclick = (e) => { e.stopPropagation();
    openSection("karantina"); };
  // özel araçlar: ilk 5 görünür, gerisi genişletilebilir
  // yerleşik araçlar: ilk 5 görünür, gerisi genişletilebilir
  const toolsMore = $("#tools-more");
  if (toolsMore) toolsMore.onclick = () => {
    const r = $("#tools-rest");
    const open = r.style.display === "none";
    r.style.display = open ? "" : "none";
    toolsMore.textContent = open
      ? "− gizle"
      : `+${(_capTools || []).length - 5} araç daha göster`;
  };
  const ctMore = $("#ct-more");
  if (ctMore) ctMore.onclick = () => {
    const r = $("#ct-rest");
    const open = r.style.display === "none";
    r.style.display = open ? "" : "none";
    ctMore.textContent = open ? "− gizle" : `+${ct.length - 5} araç daha göster`;
  };
  const addBtn = $("#ct-add");
  if (addBtn) addBtn.onclick = async () => {
    const name = $("#ct-name").value.trim();
    const command = $("#ct-cmd").value.trim();
    if (!name || !command) return;
    const r = await api("/api/custom-tools", {method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({name, command})});
    const err = apiErr(r);
    if (err) toast("Araç eklenemedi: " + err);
    else toast("Özel araç eklendi");
    renderYetenekler();
  };
  // MCP sunucuları
  const mcpRender = async () => {
    try {
      const d = await api("/api/mcp");
      const el = $("#mcp-list");
      if (!el) return;
      window._mcpMap = {}; (d.servers || []).forEach(s => { window._mcpMap[s.id] = s; });
      const all = d.servers || [];
      const lim = window._mcpAll ? all.length : LIST_LIM;
      el.innerHTML = all.slice(0, lim).map(s => {
        // 🟢 canlı bağlantı · 🟡 açık ama bağlanamadı/kontrol edilmedi · ⚪ kapalı
        const icon = !s.enabled ? "⚪" : (s.connected || (s.probe && s.probe.ok)) ? "🟢" : "🟡";
        const probeNote = s.probe && !s.probe.ok ?
          ` · ⚠ ${escapeHtml((s.probe.error || "bağlanamadı").slice(0, 60))}` : "";
        return `
        <div data-mcp="${s.id}" style="padding:6px 0;border-bottom:1px solid var(--border)">
          <div style="display:flex;justify-content:space-between;align-items:center;gap:6px">
            <span>${icon} <b>${escapeHtml(s.name || s.id)}</b>
              <small style="color:var(--text-dim)"> · ${s.tools} araç${s.connected ? " · bağlı" : ""}${probeNote}</small></span>
            <span style="display:flex;gap:6px;flex-shrink:0">
              <button class="mcp-probe" data-id="${s.id}" style="font-size:10.5px" title="Sağlık kontrolü">test</button>
              <button class="mcp-tgl" data-id="${s.id}" data-en="${s.enabled ? 0 : 1}" style="font-size:10.5px">${s.enabled ? "kapat" : "aç"}</button>
              <button class="mcp-del" data-id="${s.id}" style="font-size:10.5px">sil</button>
            </span>
          </div>
          <code style="display:block;margin-top:3px;font-size:11px;color:var(--text-dim);
            white-space:normal;word-break:break-all">${escapeHtml(s.command)} ${escapeHtml((s.args||[]).join(" "))}</code>
        </div>`;
      }).join("") ||
        '<small style="color:var(--text-dim)">Kayıtlı MCP sunucusu yok</small>';
      const mb = moreBtn(all.length - lim, "MCP sunucuları",
                         () => { window._mcpAll = true; mcpRender(); });
      if (mb) el.appendChild(mb);
      el.querySelectorAll(".mcp-probe").forEach(b => b.onclick = async () => {
        b.disabled = true; b.textContent = "…";
        try {
          const r = await api(`/api/mcp/servers/${b.dataset.id}/probe`, {method: "POST"});
          const err = apiErr(r);
          if (err) toast("Test başarısız: " + err);
          else if (r.ok) toast(`✅ Bağlantı OK — ${r.tools} araç`);
          else toast("❌ Bağlanamadı: " + (r.error || "bilinmeyen hata"));
        } catch (e) { toast("Test hatası: " + e); }
        b.disabled = false; b.textContent = "test";
        mcpRender();
      });
      el.querySelectorAll(".mcp-tgl").forEach(b => b.onclick = async () => {
        b.disabled = true;
        const r = await api(`/api/mcp/servers/${b.dataset.id}/enable`, {method: "POST",
          headers: {"Content-Type": "application/json"},
          body: JSON.stringify({enabled: b.dataset.en === "1"})});
        const err = apiErr(r);
        if (err) toast("MCP güncellenemedi: " + err);
        else if (r.probe && !r.probe.ok)
          toast("⚠ Sunucu açıldı ama bağlantı testi başarısız: " +
                (r.probe.error || "").slice(0, 80));
        b.disabled = false;
        mcpRender();
      });
      el.querySelectorAll(".mcp-del").forEach(b => b.onclick = async () => {
        if (!await uiConfirm("MCP sunucusu silinsin mi?", {danger:true})) return;
        const r = await api(`/api/mcp/servers/${b.dataset.id}`, {method: "DELETE"});
        const err = apiErr(r);
        if (err) toast("MCP silinemedi: " + err);
        mcpRender();
      });
      const toolNames = (d.tools || []).map(t => t.name).join(", ");
      // innerHTML+= YASAK — property ile bağlanan onclick'leri siler;
      // insertAdjacentHTML mevcut düğümleri korur.
      if (toolNames) el.insertAdjacentHTML("beforeend",
        `<details style="margin-top:6px">
        <summary style="cursor:pointer;font-size:11px;color:var(--text-dim)">Keşfedilen araçlar (${d.tools.length})</summary>
        <code style="display:block;margin-top:4px;font-size:11px;color:var(--text-dim);
          white-space:normal;word-break:break-all">${escapeHtml(toolNames)}</code></details>`);
    } catch (e) { $("#mcp-list") && ($("#mcp-list").innerHTML = "MCP listesi alınamadı: " + e); }
  };
  const mcpRefreshBtn = $("#mcp-refresh");
  if (mcpRefreshBtn) mcpRefreshBtn.onclick = async () => {
    mcpRefreshBtn.disabled = true; mcpRefreshBtn.textContent = "taranıyor…";
    try {
      await api("/api/mcp/refresh", {method: "POST"});
      toast("🔌 MCP sunucuları yeniden tarandı");
    } catch (e) { toast("Tarama hatası: " + e); }
    mcpRefreshBtn.disabled = false; mcpRefreshBtn.textContent = "🔄 Yeniden Tara";
    mcpRender();
  };
  // Tıkanma analizi + katalog kurulumu (v2.2.20)
  const mcpAnalyze = async () => {
    const box = $("#mcp-analysis");
    if (!box) return;
    box.innerHTML = '<small style="color:var(--text-dim)">analiz ediliyor…</small>';
    try {
      const d = await api("/api/mcp/analysis?hours=72");
      const sig = (d.signals || []).slice(0, 5).map(s =>
        `<div style="font-size:11px;padding:2px 0"><b>×${s.count}</b>
         <span style="color:var(--text-dim)">${escapeHtml(s.sample)}</span></div>`).join("");
      const den = (d.denials || []).slice(0, 4).map(x =>
        `<span style="font-size:11px;margin-right:8px">🚫 ${escapeHtml(x.action)} ×${x.count}</span>`).join("");
      const sugg = (d.suggestions || []).filter(s => s.score > 0).slice(0, 6);
      const serr = (d.server_errors || []).map(x =>
        `<div style="font-size:11px;color:#e0a050">⚠ ${escapeHtml(x.server)}: ${x.errors} hata</div>`).join("");
      box.innerHTML = `
        <details ${sugg.length || sig ? "open" : ""}>
        <summary style="cursor:pointer;font-size:11.5px;color:var(--accent)">Analiz — son ${d.hours}sa</summary>
        ${serr}
        ${sig ? `<div style="margin:4px 0"><b style="font-size:11px">Tekrarlayan hatalar</b>${sig}</div>` : ""}
        ${den ? `<div style="margin:4px 0"><b style="font-size:11px">Politika retleri</b><div>${den}</div></div>` : ""}
        ${sugg.length ? `<div style="margin:4px 0"><b style="font-size:11px">Önerilen MCP sunucuları</b>` +
          sugg.map(s => `
            <div style="padding:4px 0;border-bottom:1px solid var(--border)">
              <div style="display:flex;justify-content:space-between;align-items:center;gap:6px">
                <span style="font-size:12px"><b>${escapeHtml(s.name)}</b>
                  <small style="color:var(--text-dim)"> · skor ${s.score}${s.chat_hits ? ` · ${s.chat_hits} istek` : ""}</small></span>
                <button class="mcp-inst" data-id="${s.id}" data-req='${JSON.stringify(s.requires || [])}'
                  style="font-size:10.5px">${s.runtime_missing ? "kur (runtime yok)" : "kur"}</button>
              </div>
              <small style="color:var(--text-dim);display:block">${escapeHtml(s.desc)}${s.runtime_missing ? " — ⚠ Node.js gerekli" : ""}</small>
            </div>`).join("") + `</div>` :
          '<small style="color:var(--text-dim);display:block;margin-top:4px">Eşleşen öneri yok — journal temiz görünüyor.</small>'}
        </details>`;
      box.querySelectorAll(".mcp-inst").forEach(b => b.onclick = async () => {
        const req = JSON.parse(b.dataset.req || "[]");
        // değişken ipuçları — prompt'ta varsayılan gösterilir,
        // boş bırakılırsa varsayılan kullanılır
        const HINTS = {db: "C:\\JarvisCore\\data\\app.db",
                       path: "C:\\JarvisCore",
                       repo: "C:\\JarvisCore"};
        const LABELS = {db: "SQLite veritabanı dosyası",
                        path: "Erişilecek klasör", repo: "Git deposu"};
        const vars = {};
        for (const k of req) {
          const d = HINTS[k] || "";
          const v = prompt(`${LABELS[k] || k} [${d || "değer"}]:`, d);
          if (v === null) return;
          vars[k] = v.trim() || d;
        }
        b.disabled = true; b.textContent = "kuruluyor…";
        let r;
        try {
          r = await api("/api/mcp/install", {method: "POST",
            headers: {"Content-Type": "application/json"},
            body: JSON.stringify({id: b.dataset.id, vars})});
        } catch (e) {
          toast("Kurulum isteği başarısız: " + e);
          b.disabled = false; b.textContent = "kur"; return;
        }
        const err = apiErr(r);
        if (err) { toast("Kurulum başarısız: " + err); b.disabled = false; b.textContent = "kur"; return; }
        const p = r.probe;
        toast(`MCP kuruldu: ${(r.server || {}).name || b.dataset.id}` +
              (r.pip_installed === false ? " (pip paketi kurulamadı — elle kurman gerekebilir)" : "") +
              (p && !p.ok ? ` — ⚠ bağlantı testi başarısız: ${(p.error || "").slice(0, 80)}` :
               p && p.ok ? ` — ✅ ${p.tools} araç bulundu` : ""));
        mcpRender(); mcpAnalyze();
      });
    } catch (e) { box.innerHTML = "Analiz alınamadı: " + e; }
  };
  const mcpAnalyzeBtn = $("#mcp-analyze");
  if (mcpAnalyzeBtn) mcpAnalyzeBtn.onclick = mcpAnalyze;
  mcpRender();
  const mcpAdd = $("#mcp-add");
  if (mcpAdd) mcpAdd.onclick = async () => {
    const name = $("#mcp-name").value.trim();
    const command = $("#mcp-cmd").value.trim();
    const args = _splitArgs($("#mcp-args").value);
    if (!name || !command) return;
    // dedupe — aynı isim VEYA aynı komut+argümanla ikinci kayıt açılmasın
    const dup = Object.values(window._mcpMap || {}).some(s =>
      s.name === name ||
      (s.command === command &&
       JSON.stringify(s.args || []) === JSON.stringify(args)));
    if (dup) { toast("Bu MCP sunucusu zaten kayıtlı"); return; }
    try {
      const r = await api("/api/mcp/servers", {method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({name, command, args})});
      const err = apiErr(r);
      if (err) { toast("MCP eklenemedi: " + err); return; }
      const p = r.probe;
      toast(p && p.ok ? `✅ MCP eklendi — ${p.tools} araç bulundu`
            : `MCP kaydedildi ama bağlantı testi başarısız: ${(p && p.error || "").slice(0, 80)}`);
      renderYetenekler();
    } catch (e) { toast("MCP eklenemedi: " + e); }
  };
  // Skill adayları
  const skillsRender = async () => {
    try {
      const d = await api("/api/skills");
      const el = $("#skills-list");
      if (!el) return;
      window._skillsMap = {}; (d.skills || []).forEach(s => { window._skillsMap[s.id] = s; });
      const badge = {candidate: "🟡 aday", approved: "✅ aktif",
                     watching: "👁 izleniyor", rejected: "🚫"};
      const skillRow = s => {
        // 30g'deki gerçek invoke sayısı — paketleme önerisi için
        const _u = s.status === "approved"
          ? ((window._capInsights?.usage?.skills) || {})[s.id] || 0 : 0;
        return `
        <div class="kv" data-sk="${s.id}" style="align-items:flex-start">
          <span>${badge[s.status] || s.status} <b>${escapeHtml((s.tools||[]).join(" → "))}</b>
            <br><small style="color:var(--text-dim)">${s.hits} tekrar${_u ? ` · 🔥${_u} kullanım` : ""}${_u >= 10 ? " · 📦 paketlenmeye değer" : ""} · ${escapeHtml((s.example_message||"").slice(0,80))}</small></span>
          <b style="display:flex;gap:6px;flex-wrap:wrap;justify-content:flex-end">
            ${s.status === "candidate" ? `
              <button class="sk-ok" data-id="${s.id}" style="font-size:10.5px">onayla</button>
              <button class="sk-no" data-id="${s.id}" style="font-size:10.5px">reddet</button>` : ""}
            ${s.status === "approved" ? `
              <button class="sk-run" data-id="${s.id}" style="font-size:10.5px">▶ çalıştır</button>
              <button class="sk-pkg" data-id="${s.id}" style="font-size:10.5px" title="${_u >= 10 ? "30 günde çok kullanıldı — kalıcı pakete dönüştür" : "SKILL.md paketine dönüştür"}">paketle</button>` : ""}
          </b>
        </div>`;
      };
      // M5: aday / aktif / izlenen ayrı gruplar — onaylanan aday
      // "aday" listesinde kalmaz; paketleme sonrası liste tazelenir.
      const all = d.skills || [];
      const cands = all.filter(s => s.status === "candidate");
      const apps = all.filter(s => s.status === "approved");
      const watch = all.filter(s => s.status === "watching");
      const rejected = all.filter(s => s.status === "rejected");
      const lim = window._skAll ? 1e9 : 5;   // panel sade: 5 + "daha fazlası"
      let hidden = 0;
      const grp = (label, arr) => {
        if (!arr.length) return "";
        const take = arr.slice(0, lim);
        hidden += arr.length - take.length;
        return `<div style="font-size:11px;color:var(--text-dim);font-weight:600;
             margin:8px 0 2px">${label} (${arr.length})</div>` +
          take.map(skillRow).join("");
      };
      // Reddedilenler ayrı ve sönük grupta — "neyi neden reddettim"
      // hafızası görünür; onay/red butonları gösterilmez.
      const rejRow = s => `
        <div class="kv" data-sk="${s.id}" style="align-items:flex-start;opacity:.55">
          <span>🚫 <b>${escapeHtml((s.tools||[]).join(" → "))}</b>
            <br><small style="color:var(--text-dim)">${s.hits} tekrar · ${escapeHtml((s.example_message||"").slice(0,60))}</small></span>
          <b><button class="sk-restore" data-id="${s.id}" style="font-size:10.5px">izlemeye al</button></b>
        </div>`;
      el.innerHTML = grp("🟡 Onay bekleyen adaylar", cands) +
        grp("✅ Onaylı skill'ler", apps) +
        grp("👁 İzlenen tekrarlar", watch) +
        (rejected.length
          ? `<div style="font-size:11px;color:var(--text-dim);font-weight:600;
               margin:8px 0 2px">🚫 Reddedilenler (${rejected.length})</div>` +
            rejected.slice(0, 5).map(rejRow).join("") +
            (rejected.length > 5
              ? `<small style="color:var(--text-dim)">+${rejected.length - 5} daha</small>` : "")
          : "") ||
        '<small style="color:var(--text-dim)">Henüz skill adayı yok</small>';
      const smb = moreBtn(hidden, "Skill kayıtları",
        () => { window._skAll = true; skillsRender(); });
      if (smb) el.appendChild(smb);
      el.querySelectorAll(".sk-ok").forEach(b => b.onclick = async () => {
        const r = await api(`/api/skills/${b.dataset.id}/status`, {method: "POST",
          headers: {"Content-Type": "application/json"},
          body: JSON.stringify({status: "approved"})});
        const err = apiErr(r);
        if (err) toast("Onaylanamadı: " + err);
        skillsRender();
      });
      el.querySelectorAll(".sk-no").forEach(b => b.onclick = async () => {
        const r = await api(`/api/skills/${b.dataset.id}/status`, {method: "POST",
          headers: {"Content-Type": "application/json"},
          body: JSON.stringify({status: "rejected"})});
        const err = apiErr(r);
        if (err) toast("Reddedilemedi: " + err);
        skillsRender();
      });
      el.querySelectorAll(".sk-restore").forEach(b => b.onclick = async () => {
        const r = await api(`/api/skills/${b.dataset.id}/status`, {method: "POST",
          headers: {"Content-Type": "application/json"},
          body: JSON.stringify({status: "watching"})});
        const err = apiErr(r);
        if (err) toast("Geri alınamadı: " + err);
        skillsRender();
      });
      el.querySelectorAll(".sk-run").forEach(b => b.onclick = async () => {
        try {
          const inv = await api(`/api/skills/${b.dataset.id}/invoke`, {method: "POST"});
          const err = apiErr(inv);
          if (err) { toast("Skill çalıştırılamadı: " + err); return; }
          if (inv.message) {
            $("#input").value = inv.message;
            $("#input").focus();
            toast("Skill ipucu yüklendi — gönderince aynı zincir tekrarlanır");
          }
        } catch (e) { toast("Skill çalıştırılamadı: " + e); }
      });
      el.querySelectorAll(".sk-pkg").forEach(b => b.onclick = async () => {
        try {
          const r = await api(`/api/skills/${b.dataset.id}/export`,
                              {method: "POST"});
          const err = apiErr(r);
          if (err) { toast("Paketlenemedi: " + err); return; }
          toast(`Paket kuruldu: ${r.name} — Yetenekler → Skill Paketleri'nde görünür`);
          packsRender();
          skillsRender();
        } catch (e) { toast("Paketlenemedi: " + e); }
      });
    } catch (e) { $("#skills-list") && ($("#skills-list").innerHTML = "Skill listesi alınamadı: " + e); }
  };
  skillsRender();
  // Skill paketleri (SKILL.md)
  const packsRender = async () => {
    try {
      const d = await api("/api/skillpacks");
      const el = $("#packs-list");
      if (!el) return;
      window._packsMap = {}; (d.packs || []).forEach(pk => { window._packsMap[pk.name] = pk; });
      const all = d.packs || [];
      const lim = window._pkAll ? all.length : 5;   // 5 + "daha fazlası"
      el.innerHTML = all.slice(0, lim).map(pk => `
        <div class="kv" data-pk="${escapeHtml(pk.name)}" style="align-items:flex-start;${pk.enabled === false ? "opacity:.55" : ""}">
          <span>${pk.enabled === false ? "⏸" : "📦"} <b>${escapeHtml(pk.name)}</b>
            ${pk.kind && pk.kind !== "skill"
              ? ` <small style="color:var(--accent)">[${escapeHtml(pk.kind)}]</small>` : ""}
            ${pk.enabled === false ? ' <small style="color:var(--text-dim)">(kapalı)</small>' : ""}
            <br><small style="color:var(--text-dim)">
            ${escapeHtml((pk.description||"").slice(0,90))}
            ${pk.triggers?.length ? " · " + escapeHtml(pk.triggers.join(", ")) : ""}
            </small>
            ${pk.capabilities?.length
              ? `<br><small style="color:var(--ok)">${pk.capabilities.slice(0,4).map(c => "◆ " + escapeHtml(c)).join(" · ")}${pk.capabilities.length > 4 ? " …" : ""}</small>` : ""}
            ${pk.tools?.length
              ? `<br><small style="color:var(--text-dim)">araçlar: ${escapeHtml(pk.tools.slice(0,6).join(", "))}${pk.tools.length > 6 ? " …" : ""}</small>` : ""}</span>
          <b style="display:flex;gap:6px;flex-shrink:0">
            <button class="pk-tgl" data-n="${escapeHtml(pk.name)}" data-en="${pk.enabled === false ? 1 : 0}"
              style="font-size:10.5px">${pk.enabled === false ? "etkinleştir" : "devre dışı"}</button>
            <button class="pk-del" data-n="${escapeHtml(pk.name)}"
              style="font-size:10.5px">sil</button>
          </b>
        </div>`).join("") ||
        '<small style="color:var(--text-dim)">Paket yok</small>';
      const pmb = moreBtn(all.length - lim, "Skill paketleri",
        () => { window._pkAll = true; packsRender(); });
      if (pmb) el.appendChild(pmb);
      el.querySelectorAll(".pk-tgl").forEach(b => b.onclick = async () => {
        const en = b.dataset.en === "1";
        const r = await api(`/api/skillpacks/${encodeURIComponent(b.dataset.n)}/enable`,
          {method: "POST", headers: {"Content-Type": "application/json"},
           body: JSON.stringify({enabled: en})});
        const err = apiErr(r);
        if (err) toast("Paket güncellenemedi: " + err);
        packsRender();
      });
      el.querySelectorAll(".pk-del").forEach(b => b.onclick = async () => {
        if (!await uiConfirm(`"${b.dataset.n}" paketi silinsin mi?`, {danger:true})) return;
        const r = await api(`/api/skillpacks/${encodeURIComponent(b.dataset.n)}`,
                  {method: "DELETE"});
        const err = apiErr(r);
        if (err) toast("Paket silinemedi: " + err);
        packsRender();
      });
    } catch (e) { $("#packs-list") && ($("#packs-list").innerHTML = "Paket listesi alınamadı: " + e); }
  };
  packsRender();
  // Sağlık & kullanım içgörüleri — 90g journal taramasından
  // (backend 60sn önbellekli); render anında çekilen _capInsights
  // kullanılır, SSE tazelemesinde güncel kalır.
  const insightsRender = () => {
    const box = $("#insights-box");
    if (!box) return;
    const ins = window._capInsights;
    if (!ins) {
      box.innerHTML = '<small style="color:var(--text-dim)">İçgörüler yüklenemedi</small>';
      return;
    }
    const h = ins.health || {};
    const scoreCol = (h.score ?? 0) >= 80 ? "#4c4"
      : (h.score ?? 0) >= 50 ? "#e0a050" : "#e05c5c";
    const lvl = {bad: "🔴", warn: "🟡", info: "⚪", ok: "✅"};
    const nameOf = (kind, id) => {
      const m = kind === "custom" ? window._ctMap
              : kind === "mcp" ? window._mcpMap : window._skillsMap;
      const it = m && m[id];
      return (it && (it.name || (it.tools || []).join(" → "))) || id;
    };
    // 7 günlük araç çağrısı — mini bar grafik
    const daily = ins.usage?.daily_7d || {};
    let maxD = 1;
    const dayKeys = [];
    for (let i = 6; i >= 0; i--) {
      const d = new Date(Date.now() - i * 864e5);
      const key = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
      dayKeys.push([key, daily[key] || 0]);
      if ((daily[key] || 0) > maxD) maxD = daily[key];
    }
    const bars = dayKeys.map(([k, n]) => {
      const hgt = Math.max(2, Math.round(n / maxD * 34));
      const lbl = k.slice(5).split("-").reverse().join(".");
      return `<div title="${k}: ${n} çağrı" style="display:flex;flex-direction:column;align-items:center;gap:2px">
        <small style="font-size:9.5px;color:var(--text-dim)">${n || ""}</small>
        <div style="width:14px;height:${hgt}px;background:var(--accent);border-radius:2px;opacity:.8"></div>
        <small style="font-size:8.5px;color:var(--text-dim)">${lbl}</small></div>`;
    }).join("");
    // en çok kullanılan 5 yetenek (30g)
    const top = [];
    for (const [id, n] of Object.entries(ins.usage?.custom || {}))
      top.push([nameOf("custom", id), n, "özel"]);
    for (const [id, n] of Object.entries(ins.usage?.mcp || {}))
      top.push([nameOf("mcp", id), n, "MCP"]);
    for (const [id, n] of Object.entries(ins.usage?.skills || {}))
      top.push([nameOf("skill", id), n, "skill"]);
    top.sort((a, b) => b[1] - a[1]);
    const topHtml = top.slice(0, 5).map(([nm, n, k]) =>
      `<span class="chip" title="${k}">${escapeHtml(String(nm).slice(0, 28))} · ${n}</span>`).join(" ")
      || '<small style="color:var(--text-dim)">Son 30 günde araç çağrısı yok</small>';
    // 90g kullanılmayanlar
    const un = ins.unused_90d || {};
    const unNames = [...(un.custom || []).map(id => nameOf("custom", id)),
                     ...(un.mcp || []).map(id => nameOf("mcp", id)),
                     ...(un.skills || []).map(id => nameOf("skill", id))];
    const unHtml = unNames.length
      ? unNames.slice(0, 6).map(nm =>
          `<span class="chip" style="opacity:.6">${escapeHtml(String(nm).slice(0, 26))}</span>`).join(" ") +
        (unNames.length > 6 ? `<small style="color:var(--text-dim)"> +${unNames.length - 6}</small>` : "")
      : '<small style="color:var(--text-dim)">Hepsi en az bir kez kullanılmış</small>';
    const dups = (ins.duplicates || []).map(g =>
      `<div style="font-size:11.5px;color:#e0a050">⚠ ${g.map(x => escapeHtml(x)).join(" ≈ ")}</div>`).join("");
    const dens = Object.entries(ins.denials || {}).sort((a, b) => b[1] - a[1]).slice(0, 3)
      .map(([t, n]) => `<div style="font-size:11.5px;color:#e05c5c">🚫 ${escapeHtml(t.slice(0, 60))} ×${n}</div>`).join("");
    const issues = (h.issues || []).slice(0, 8).map(it =>
      `<div style="font-size:11.5px;padding:1px 0">${lvl[it.level] || "⚪"}
        <b>${escapeHtml(nameOf(it.kind === "custom" ? "custom" : it.kind === "mcp" ? "mcp" : "skill", it.id))}</b>
        <small style="color:var(--text-dim)"> — ${escapeHtml(it.detail)}</small></div>`).join("");
    box.innerHTML = `
      <div class="kv" style="cursor:default"><span>Yetenek sağlığı</span>
        <b style="color:${scoreCol}">${h.score ?? "?"}/100
          <small style="color:var(--text-dim)"> · ${h.total ?? 0} aktif yetenek</small></b></div>
      <div style="margin:6px 0"><b style="font-size:11px;color:var(--text-dim)">Son 7 gün araç çağrısı</b>
        <div style="display:flex;gap:5px;align-items:flex-end;margin-top:4px">${bars}</div></div>
      <div style="margin:6px 0"><b style="font-size:11px;color:var(--text-dim)">En çok kullanılan (30g)</b><div style="margin-top:3px">${topHtml}</div></div>
      <div style="margin:6px 0"><b style="font-size:11px;color:var(--text-dim)">90g'de hiç kullanılmayan</b><div style="margin-top:3px">${unHtml}</div></div>
      ${dups ? `<div style="margin:6px 0"><b style="font-size:11px;color:var(--text-dim)">Örtüşen araçlar</b>${dups}</div>` : ""}
      ${dens ? `<div style="margin:6px 0"><b style="font-size:11px;color:var(--text-dim)">Politika retleri</b>${dens}</div>` : ""}
      ${issues ? `<div style="margin:6px 0"><b style="font-size:11px;color:var(--text-dim)">Dikkat isteyenler</b>${issues}</div>` :
        '<small style="color:var(--text-dim)">Sorun yok — tüm yetenekler sağlıklı görünüyor.</small>'}`;
  };
  insightsRender();
  const packAdd = $("#pack-add");
  if (packAdd) packAdd.onclick = async () => {
    const path = $("#pack-path").value.trim();
    if (!path) return;
    try {
      const r = await api("/api/skillpacks/install", {method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({path})});
      if (r && r.ok) {
        $("#pack-path").value = "";
        toast("Paket kuruldu: " + r.name);
        packsRender();
      } else {
        toast("Kurulamadı: " + ((r && (r.detail || r.error)) || "bilinmeyen hata"));
      }
    } catch (e) { toast("Kurulamadı: " + e); }
  };
  // Envanter dışa aktarımı — taşınabilir JSON indirme (C14)
  const capExp = $("#cap-export");
  if (capExp) capExp.onclick = async () => {
    try {
      const d = await api("/api/capabilities/export");
      const blob = new Blob([JSON.stringify(d, null, 2)],
                            {type: "application/json"});
      const a = document.createElement("a");
      a.href = URL.createObjectURL(blob);
      a.download = "marjio-yetenek-envanteri-" +
        new Date().toISOString().slice(0, 10) + ".json";
      a.click();
      URL.revokeObjectURL(a.href);
      toast("Envanter indirildi");
    } catch (e) { toast("Dışa aktarılamadı: " + e); }
  };
  // Birleşik yetenek araması — skill/MCP/paket/repo grupları
  const capGo = $("#cap-go");
  if (capGo) {
    const GROUPS = [
      ["system", "🖥️ Sistem Araçları"],
      ["skill", "📄 Talimat Paketleri"],
      ["mcp", "🔌 MCP Sunucuları"],
      ["package", "📦 Kütüphane/Paketler"],
      ["repo", "🛠 Araç/Repo Adayları"],
    ];
    const row = (name, desc, meta, actions, url) => `
      <div class="kv" style="align-items:flex-start">
        <span><b>${escapeHtml(name)}</b>
          <small style="color:var(--text-dim)"> ${meta}</small><br>
          <small style="color:var(--text-dim)">${escapeHtml((desc || "").slice(0, 110))}</small></span>
        <b style="display:flex;gap:6px;flex-shrink:0;align-items:center">
          ${actions}${url ? `<a href="${escapeHtml(url)}" target="_blank" style="font-size:10.5px">🔗</a>` : ""}
        </b>
      </div>`;
    // Tek-tık kurulum — tip ne olursa olsun /api/capability/install
    const capInstall = async (type, idx, btn) => {
      const groups = window._capGroups || {};
      const item = (groups[type] || [])[idx];
      if (!item) return;
      btn.disabled = true; btn.textContent = "…";
      // önceki denemenin install_log'unu baz al — retry'da eski
      // log yeni kurulum bitmeden 'başarısız' sanılmasın
      let baseLog = null;
      try {
        const cd0 = await api("/api/tools/candidates");
        const c0 = (cd0.items || []).find(x => x.name === item.name);
        baseLog = c0 ? (c0.install_log || "") : "";
      } catch (_) {}
      try {
        const r = await api("/api/capability/install", {method: "POST",
          headers: {"Content-Type": "application/json"},
          body: JSON.stringify({type, item})});
        const err = apiErr(r);
        if (err) { toast("Kurulamadı: " + err); btn.disabled = false; btn.textContent = "Kur"; return; }
        if (r.installed) {
          toast(r.message || "Kuruldu");
          if (type === "skill") packsRender();
          if (type === "mcp") mcpRender();
          doCapSearch();
        } else {
          toast(r.message || "Kurulum başladı");
          btn.textContent = "kuruluyor…";
          // arka plan kurulumunu izle — aday kaydındaki installed/install_log'a bak
          const nm = item.name;
          let tries = 0;
          const timer = setInterval(async () => {
            tries++;
            try {
              const cd = await api("/api/tools/candidates");
              const c = (cd.items || []).find(x => x.name === nm);
              if (c && c.installed) {
                clearInterval(timer);
                btn.textContent = "✓ kuruldu";
                toast(nm + " kuruldu");
                doCapSearch();
              } else if (c && c.install_log && c.install_log !== baseLog && !c.installed) {
                clearInterval(timer);
                btn.textContent = "Kur"; btn.disabled = false;
                toast("Kurulum başarısız: " + nm);
              }
            } catch (_) {}
            if (tries > 40) clearInterval(timer);  // ~3.5 dk yeter
          }, 5000);
        }
      } catch (e) { toast("Kurulamadı: " + e); btn.disabled = false; btn.textContent = "Kur"; }
    };
    // Sonuçları _capGroups'tan boyar — "daha fazla" butonu yeniden
    // aramadan tekrar çağırır (2.3.1).
    const paintCapResults = () => {
      const box = $("#cap-results");
      const lim = window._capAll ? 1e9 : LIST_LIM;
      let html = "", hidden = 0;
      for (const [key, label] of GROUPS) {
        const items = window._capGroups[key] || [];
        if (!items.length) continue;
        const take = items.slice(0, lim);
        hidden += items.length - take.length;
        html += `<div style="margin:8px 0 2px"><b style="font-size:11.5px;color:var(--accent)">${label}</b></div>`;
        html += take.map((it, idx) => {
            let meta = "", durum = "";
            if (key === "system") {
              meta = `🪟 winget · ${escapeHtml(it.winget_id || "")}`;
            } else if (key === "skill") {
              meta = `★${it.stars ?? 0} · ${it.kind}${it.alt_paths?.length ? " · +" + it.alt_paths.length + " dosya" : ""}`;
            } else if (key === "mcp") {
              meta = `${it.version || ""} ${it.install_hint ? "· " + escapeHtml(it.install_hint) : ""}`;
            } else if (key === "package") {
              meta = `📦 ${it.ecosystem} · ${escapeHtml(it.install_hint || "")}`;
            } else {
              meta = `★${it.stars ?? 0}${it.language ? " · " + escapeHtml(it.language) : ""}`;
            }
            // kurulum durumu rozeti
            if (it.installed) durum = ' <span style="color:var(--ok,#4c4)">✓ kurulu</span>';
            else if (it.candidate_status === "approved") durum = ' <span style="color:var(--ok,#4c4)">✓ aday onaylı</span>';
            else if (it.candidate_status === "rejected") durum = ' <span style="color:var(--danger)">✗ reddedildi</span>';
            else if (it.candidate_status === "pending") durum = ' <span style="color:var(--warning,#c90)">⏳ aday bekliyor</span>';
            meta += durum;
            const kurulabilir = !(key === "mcp" && it.remote_url && !it.install_hint)
                             && !it.installed;
            let actions = "";
            if (kurulabilir)
              actions += `<button class="cap-act" data-g="${key}" data-i="${idx}" style="font-size:10.5px">Kur</button>`;
            if (key === "repo")
              actions += `<button class="cap-readme" data-r="${escapeHtml(it.name)}" title="README / kurulum talimatı" style="font-size:10.5px">📄</button>`;
            return row(it.name, it.description, meta, actions, it.url);
          }).join("");
      }
      if (!html) html = '<small style="color:var(--text-dim)">Sonuç bulunamadı</small>';
      const errs = window._capErrs || "";
      if (errs) html += `<small style="color:var(--warning,#c90)">⚠ ${escapeHtml(errs)}</small>`;
      box.innerHTML = html;
      window._capHtml = html;
      const cmb = moreBtn(hidden, "Sonuçlar",
        () => { window._capAll = true; paintCapResults(); });
      if (cmb) box.appendChild(cmb);
      box.querySelectorAll(".cap-act").forEach(b => b.onclick = () =>
        capInstall(b.dataset.g, +b.dataset.i, b));
        // README görüntüleyici — repo satırının altına açılır
        box.querySelectorAll(".cap-readme").forEach(b => b.onclick = async () => {
          const repo = b.dataset.r;
          const kv = b.closest(".kv");
          let pre = kv && kv.nextElementSibling;
          if (pre && pre.classList.contains("cap-readme-pre")) {
            pre.remove(); return;
          }
          const loading = document.createElement("div");
          loading.className = "cap-readme-pre";
          loading.style.cssText = "font-size:11px;max-height:220px;overflow:auto;background:var(--bg2,#111);padding:8px;margin:2px 0 8px;border-radius:6px;white-space:pre-wrap";
          loading.textContent = "README yükleniyor…";
          kv.after(loading);
          try {
            const d = await api("/api/capability/readme?repo=" + encodeURIComponent(repo));
            loading.textContent = (d.text || "").slice(0, 6000) || "(boş)";
          } catch (e) {
            loading.textContent = "README alınamadı: " + e;
          }
        });
    };
    const doCapSearch = async () => {
      const q = $("#cap-q").value.trim();
      const box = $("#cap-results");
      window._capLastQ = q;
      if (!q) { box.innerHTML = ""; window._capHtml = ""; return; }
      box.innerHTML = '<small style="color:var(--text-dim)">Tüm kaynaklar taranıyor (GitHub + MCP + npm + PyPI)…</small>';
      try {
        const d = await api("/api/capability/search?q=" + encodeURIComponent(q));
        window._capGroups = d.groups || {};
        window._capErrs = Object.entries(d.errors || {})
          .map(([k, v]) => `${k}: ${v}`).join(" · ");
        paintCapResults();
      } catch (e) { box.innerHTML = "Arama başarısız: " + e; }
    };
    capGo.onclick = doCapSearch;
    $("#cap-q").addEventListener("keydown",
      e => { if (e.key === "Enter") doCapSearch(); });
    window._doCapSearch = doCapSearch;
    // SSE refresh paneli yeniden çizince sonuçlar silinir —
    // önce cache'teki sonucu anında geri koy, sonra taze ara
    if (window._capLastQ) {
      $("#cap-q").value = window._capLastQ;
      const _box = $("#cap-results");
      if (_box && window._capHtml) _box.innerHTML = window._capHtml;
      setTimeout(doCapSearch, 60);
    }
  }
  // Self-improve öneri geçmişi
  const selfimpRender = async () => {
    try {
      const d = await api("/api/self-improve");
      const el = $("#selfimp-list");
      if (!el) return;
      const all = d.items || [];
      const lim = window._siAll ? all.length : LIST_LIM;
      el.innerHTML = all.slice(0, lim).map(it => `
        <div style="padding:6px 0;border-bottom:1px solid var(--border)">
          <small style="color:var(--text-dim)">${escapeHtml(it.when)}</small>
          <ul style="margin:4px 0 0;padding-left:16px">
            ${(it.suggestions||[]).map(s =>
              `<li style="font-size:12px">${escapeHtml(s)}</li>`).join("")}
          </ul>
        </div>`).join("") ||
        '<small style="color:var(--text-dim)">Henüz öneri yok</small>';
      const smb = moreBtn(all.length - lim, "Öneriler",
        () => { window._siAll = true; selfimpRender(); });
      if (smb) el.appendChild(smb);
    } catch (e) { const el = $("#selfimp-list"); if (el) el.innerHTML = "Öneriler alınamadı: " + e; }
  };
  selfimpRender();
  // Araç keşfi
  const tdGo = $("#td-go");
  if (tdGo) {
    const doSearch = async () => {
      const q = $("#td-q").value.trim();
      if (!q) return;
      $("#td-list").innerHTML = '<small style="color:var(--text-dim)">Aranıyor…</small>';
      const r = await api("/api/tools/discover", {method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({query: q})});
      renderCandidates();
    };
    tdGo.onclick = doSearch;
    $("#td-q").addEventListener("keydown", e => { if (e.key === "Enter") doSearch(); });
    renderCandidates();
  }
}
// özel araç kartı — liste ve "daha fazla" bölümü ortak kullanır
function ctCard(t) {
  return `<div class="proj-item" data-ct="${t.id}" style="flex-direction:column;align-items:stretch;gap:3px">
    <div style="display:flex;justify-content:space-between;align-items:center">
      <b style="font-size:12.5px">${escapeHtml(t.name)}
        ${t.enabled ? "" : " <small style='color:var(--text-dim)'>(kapalı)</small>"}</b>
      <span>
        <button style="padding:1px 8px;font-size:11px" title="Test et — argümanlarla çalıştır"
          onclick="ctTest('${t.id}')">▶</button>
        <button style="padding:1px 8px;font-size:11px" title="Test beklentisi — çıktının uyması gereken regex"
          onclick="ctExpect('${t.id}')">⌗</button>
        <button style="padding:1px 8px;font-size:11px" onclick="ctToggle('${t.id}',${!t.enabled})">${t.enabled?"kapat":"aç"}</button>
        <button style="padding:1px 8px;font-size:11px" onclick="ctDel('${t.id}')">✕</button>
      </span></div>
    <small style="color:var(--text-dim);font-family:monospace">${escapeHtml(t.command)}</small>
    ${t.description ? `<small style="color:var(--text-dim)">${escapeHtml(t.description)}</small>` : ""}
    ${t.expect ? `<small style="color:#7ec8a9">⌗ beklenti: ${escapeHtml(t.expect)}</small>` : ""}
    <pre id="ct-out-${t.id}" style="display:none;max-height:180px;overflow:auto;font-size:11px;background:var(--bg-2);padding:8px;border-radius:6px;white-space:pre-wrap;margin:4px 0 0"></pre>
  </div>`;
}
// ---------- profil: Marjio benliği + kullanıcı profili ----------
async function renderCandidates() {
  const el = $("#td-list");
  if (!el) return;
  let d;
  try { d = await api("/api/tools/candidates?status=pending"); }
  catch (e) { el.innerHTML = "Adaylar alınamadı: " + e; return; }
  const items = (d.items || []).sort((a, b) => (b.score || 0) - (a.score || 0));
  // benzer adaylar: aynı arama sorgusundan gelenleri grupla
  const groups = new Map();
  for (const c of items) {
    const k = c.query || "(genel)";
    if (!groups.has(k)) groups.set(k, []);
    groups.get(k).push(c);
  }
  const pushedTxt = p => {
    if (!p) return "";
    const days = Math.floor((Date.now() - new Date(p).getTime()) / 864e5);
    return days < 30 ? " · 🟢 aktif" : days < 180 ? " · 🟡 " + days + "g" : " · 🔴 eski";
  };
  const card = c =>
    `<div class="proj-item" style="flex-direction:column;align-items:stretch;gap:3px">
      <div style="display:flex;justify-content:space-between;align-items:center">
        <b style="font-size:12.5px">${escapeHtml(c.name)}
          <small style="color:var(--text-dim)">[${c.source}${c.stars?" · ★"+c.stars:""}${c.language?" · "+escapeHtml(c.language):""}${pushedTxt(c.pushed_at)} · skor ${c.score||0}]</small></b>
        <span>
          <button style="padding:1px 8px;font-size:11px" title="README önizle"
            onclick="candReadme('${c.id}')">📄</button>
          <button class="primary" style="padding:1px 10px;font-size:11px" onclick="candDecide('${c.id}',true)">Onayla</button>
          <button style="padding:1px 10px;font-size:11px" onclick="candDecide('${c.id}',false)">Reddet</button>
        </span></div>
      <small style="color:var(--text-dim)">${escapeHtml(c.description||"")}</small>
      <small style="font-family:monospace;color:var(--accent)">${escapeHtml(c.install_hint||c.url)}</small>
      <div id="rd-${c.id}" style="display:none;margin-top:4px">
        <pre style="max-height:220px;overflow:auto;font-size:11px;background:var(--bg-2);padding:8px;border-radius:6px;white-space:pre-wrap">yükleniyor…</pre>
      </div>
    </div>`;
  const multi = groups.size > 1;
  const lim = window._tdAll ? 1e9 : LIST_LIM + 5;   // adaylar biraz daha göster
  let remaining = lim, hidden = 0;
  const parts = [];
  for (const [q, cs] of groups) {
    if (remaining <= 0) { hidden += cs.length; continue; }
    const take = cs.slice(0, remaining);
    remaining -= take.length;
    hidden += cs.length - take.length;
    parts.push(
      (multi ? `<div style="font-size:11px;color:var(--text-dim);margin:8px 0 3px;font-weight:600">🔍 "${escapeHtml(q)}" (${cs.length})</div>` : "") +
      take.map(card).join(""));
  }
  el.innerHTML = parts.join("") ||
    '<small style="color:var(--text-dim)">Arama yapınca adaylar burada listelenir</small>';
  const tmb = moreBtn(hidden, "Adaylar",
    () => { window._tdAll = true; renderCandidates(); });
  if (tmb) el.appendChild(tmb);
}
// ---------- yetenekler modalı ----------
let capItems = [], capShown = 20;
async function openCapModal(preset) {
  try {
    const [c, ctr] = await Promise.all([
      api("/api/capabilities"), api("/api/custom-tools")]);
    const ct = ctr.items || [];
    let cand = [];
    try { cand = (await api("/api/tools/candidates?status=pending")).items || []; }
    catch (e) {}
    capItems = [];
    for (const t of (c.tools || []))
      capItems.push({icon: "🔧", title: t, desc: "Yerleşik politika-kapılı araç", tag: "araç"});
    for (const t of ct)
      capItems.push({icon: "🛠", title: t.name,
        desc: (t.description ? t.description + " — " : "") + (t.command || ""),
        tag: t.enabled ? "özel" : "özel·kapalı"});
    for (const t of cand)
      capItems.push({icon: "🔍", title: t.name,
        desc: (t.description || "") + " " + (t.install_hint || ""),
        tag: "aday·" + (t.source || "?") + (t.score ? " ·★" + t.score : "")});
    for (const cm of (c.slash_commands || []))
      capItems.push({icon: "⌨", title: cm, desc: "Slash komutu", tag: "komut"});
    // MCP sunucuları
    try {
      const md = await api("/api/mcp");
      for (const s of (md.servers || []))
        capItems.push({icon: "🔌", title: s.name || s.id,
          desc: `${s.command || ""} ${(s.args || []).join(" ")}`.trim() +
                ` · ${s.tools ?? "?"} araç${s.connected ? " · bağlı" : ""}`,
          tag: s.enabled ? "mcp" : "mcp·kapalı"});
    } catch (e) {}
    // Skill adayları + paketler
    try {
      const sd = await api("/api/skills");
      for (const s of (sd.skills || []))
        capItems.push({icon: "⭐", title: (s.tools || []).join(" → ") || s.id,
          desc: `${s.status} · ${s.hits ?? 0} tekrar`, tag: "skill"});
      const pd = await api("/api/skillpacks");
      for (const pk of (pd.packs || []))
        capItems.push({icon: "📦", title: pk.name,
          desc: pk.description || "", tag: "paket"});
    } catch (e) {}
    const m = c.media || {};
    for (const [k, lbl] of [["stt", "Ses tanıma (Whisper)"],
                            ["tts", "Ses sentezi (Piper)"],
                            ["video", "Video üretimi (Wan2.2)"]])
      capItems.push({icon: "🎬", title: lbl,
        desc: m[k]?.ready ? "hazır" : "kurulum gerekli", tag: "medya"});
    capShown = 20;
    $("#cap-modal-q").value = preset || "";
    renderCapModal(preset || "");
    $("#cap-modal-ov").classList.add("open");
    $("#cap-modal-q").focus();
  } catch (e) { toast("Yetenekler alınamadı: " + e); }
}
function renderCapModal(f) {
  const q = (f || "").toLowerCase();
  const shown = capItems.filter(it =>
    !q || (it.title + " " + it.desc + " " + it.tag).toLowerCase().includes(q));
  const slice = shown.slice(0, capShown);
  $("#cap-modal-list").innerHTML = slice.map(it =>
    `<div class="cap-item"><span class="ci-ic">${it.icon}</span>
      <div class="ci-b"><div class="ci-t">${escapeHtml(it.title)}</div>
      <div class="ci-d" title="${escapeHtml(it.desc || "")}">${escapeHtml(it.desc || "")}</div></div>
      <span class="ci-tag">${escapeHtml(it.tag)}</span></div>`).join("")
    || '<div style="color:var(--text-dim);text-align:center;padding:30px 0">Eşleşme yok</div>';
  const more = $("#cap-modal-more");
  more.style.display = shown.length > capShown ? "" : "none";
  more.textContent = `Daha fazla göster (${shown.length - capShown} kaldı)`;
}
async function candReadme(id) {
  const box = document.getElementById("rd-" + id);
  if (!box) return;
  if (box.style.display !== "none") { box.style.display = "none"; return; }
  box.style.display = "block";
  const pre = box.querySelector("pre");
  try {
    const r = await api(`/api/tools/candidates/${id}/readme`);
    pre.textContent = r.ok ? r.text : ("README alınamadı: " + (r.error || "?"));
  } catch (e) { pre.textContent = "Hata: " + e; }
}
async function candDecide(id, approve) {
  const r = await api(`/api/tools/candidates/${id}/decision`, {method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify({approve})});
  const err = apiErr(r);
  if (err) toast("Karar kaydedilemedi: " + err);
  else if (approve && r.installing) toast("Kurulum arka planda başladı — bitince bildirim gelir");
  renderCandidates();
}
async function ctToggle(id, enabled) {
  const r = await api(`/api/custom-tools/${id}/toggle`, {method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify({enabled})});
  const err = apiErr(r);
  if (err) toast("Araç güncellenemedi: " + err);
  renderYetenekler();
}
async function ctDel(id) {
  const t = (window._ctMap || {})[id];
  if (!await uiConfirm(`"${t?.name || id}" aracı silinsin mi?`, {danger: true})) return;
  const r = await api(`/api/custom-tools/${id}`, {method: "DELETE"});
  const err = apiErr(r);
  if (err) toast("Araç silinemedi: " + err);
  renderYetenekler();
}
async function ctTest(id) {
  const out = document.getElementById("ct-out-" + id);
  if (!out) return;
  if (out.style.display !== "none") { out.style.display = "none"; return; }
  out.style.display = "block";
  const args = prompt("Test argümanları ({args} yerine geçer):", "") || "";
  out.textContent = "çalışıyor…";
  const run = (approved, token) => api(`/api/custom-tools/${id}/run`,
    {method: "POST", headers: {"Content-Type": "application/json"},
     body: JSON.stringify({args, approved, approval_token: token})});
  let r = await run(false);
  let d = r.data || r;
  if (d?.pending_approval) {
    if (await uiConfirm("Onay gerekiyor:\n" + (d.reason || "") +
                "\n\nYine de çalıştırılsın mı?")) {
      // sunucu onayı — jeton al, tek kullanımlık onayla çalıştır
      const ap = await api(`/api/custom-tools/${id}/approve`,
        {method: "POST", headers: {"Content-Type": "application/json"},
         body: JSON.stringify({args})});
      const token = (ap.data || ap).approval_token;
      r = await run(true, token); d = r.data || r;
    }
  }
  const dd = d?.data || d;
  let txt = d?.ok === false
    ? "✗ " + (dd?.error || d?.reason || JSON.stringify(dd).slice(0, 300))
    : "✓ çıkış " + (dd?.returncode ?? "?") + "\n" +
      (dd?.output || JSON.stringify(dd).slice(0, 800));
  // Kayıtlı beklenti regex'i — test sonucu doğrulanır (C12)
  const _t = (window._ctMap || {})[id];
  if (_t?.expect && dd?.output != null) {
    try {
      const okM = new RegExp(_t.expect, "i").test(String(dd.output));
      txt += okM ? "\n⌗ beklenti ✓" : "\n⌗ beklenti ✗ (regex tutmadı)";
    } catch (_) { txt += "\n⌗ beklenti regex'i geçersiz"; }
  }
  out.textContent = txt;
}
// Test beklentisi (regex) düzenleme — boş bırakılırsa kaldırılır
async function ctExpect(id) {
  const t = (window._ctMap || {})[id];
  const v = prompt("Test beklentisi — çıktının uyması gereken regex (boş = kaldır):",
                   t?.expect || "");
  if (v === null) return;
  const r = await api(`/api/custom-tools/${id}/expect`, {method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify({expect: v})});
  const err = apiErr(r);
  if (err) toast("Beklenti kaydedilemedi: " + err);
  renderYetenekler();
}

async function karar(qid, approve) {
  const r = await api(`/api/quarantine/${qid}/decision`, {method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify({approve})});
  const err = apiErr(r);
  if (err) toast("Karar kaydedilemedi: " + err);
  renderKarantina();
}

// ---------- ayarlar ----------
function capSkillMenu(s) {
  const items = [
    {icon: "📄", label: "Detaylar", fn: () => detailModal("Skill detayı",
      `<div class="kv"><span>Durum</span><b>${escapeHtml(s.status || "?")}</b></div>
       <div class="kv"><span>Araçlar</span><b>${escapeHtml((s.tools || []).join(" → ") || "—")}</b></div>
       <div class="kv"><span>Tekrar</span><b>${s.hits ?? "?"}</b></div>
       <div class="kv"><span>Örnek mesaj</span><b>${escapeHtml((s.example_message || "—").slice(0, 200))}</b></div>
       <div class="kv"><span>Oluşturulma</span><b>${s.created_at ? new Date(s.created_at * 1000).toLocaleString("tr-TR") : "—"}</b></div>
       <div class="kv"><span>Son görülme</span><b>${s.last_seen ? new Date(s.last_seen * 1000).toLocaleString("tr-TR") : "—"}</b></div>`)},
  ];
  if (s.status === "candidate") {
    items.push({icon: "✅", label: "Onayla / Kur", fn: async () => {
      const r = await api(`/api/skills/${s.id}/status`, {method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({status: "approved"})});
      const err = apiErr(r);
      if (err) toast("Onaylanamadı: " + err);
      renderYetenekler();
    }});
    items.push({icon: "🚫", label: "Reddet", fn: async () => {
      const r = await api(`/api/skills/${s.id}/status`, {method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({status: "rejected"})});
      const err = apiErr(r);
      if (err) toast("Reddedilemedi: " + err);
      renderYetenekler();
    }});
  }
  if (s.status === "approved") {
    items.push({icon: "▶", label: "Çalıştır", fn: async () => {
      try {
        const inv = await api(`/api/skills/${s.id}/invoke`, {method: "POST"});
        if (inv.message) {
          $("#input").value = inv.message;
          $("#input").focus();
          toast("Skill ipucu yüklendi — gönderince aynı zincir tekrarlanır");
        }
      } catch (e) { toast("Skill çalıştırılamadı: " + e); }
    }});
    items.push({icon: "📦", label: "Pakete dönüştür", fn: async () => {
      try {
        const r = await api(`/api/skills/${s.id}/export`, {method: "POST"});
        const err = apiErr(r);
        if (err) { toast("Paketlenemedi: " + err); return; }
        toast(`Paket kuruldu: ${r.name}`);
        renderYetenekler();
      } catch (e) { toast("Paketlenemedi: " + e); }
    }});
  }
  items.push({sep: true});
  items.push({icon: "🗑", label: "Sil", danger: true, fn: async () => {
    if (await uiConfirm(`"${(s.tools || []).join(" → ") || s.id}" skill'i silinsin mi?`,
                        {danger: true})) {
      const r = await api(`/api/skills/${s.id}`, {method: "DELETE"});
      const err = apiErr(r);
      if (err) toast("Silinemedi: " + err);
      renderYetenekler();
    }
  }});
  return items;
}

