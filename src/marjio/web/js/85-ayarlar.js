// Marjio web arayuzu — index.html'den bolunen modul.
// Klasik script: ust seviye let/const/fonksiyonlar dosyalar
// arasinda global kapsamda paylasilir; yukleme sirasi onemli.

const GROUP_LABELS = {
  models: "Modeller", media: "Medya", policy: "Güvenlik & Politika",
  ui: "Arayüz", system: "Sistem", paths: "Yollar", chat: "Sohbet",
  takvim: "Takvim", kosullar: "Koşullar", ekip: "Ekip",
  whatsapp: "WhatsApp", persona: "Persona", swarm: "Sürü (Swarm)",
  night: "Gece vardiyası",
};

// Süper gruplar — 20 bölüm 5 büyük grupta toplanır. Select tek
// satırda 5 seçenek gösterir; süper grup seçilince üye bölümler
// chip'lerle hızlı atlanır. Bilinmeyen bölümler sona düşer.
const SUPER_GROUPS = [
  {id: "gorunum", label: "Arayüz & Kişilik",
   items: ["ui", "persona", "chat"]},
  {id: "zeka", label: "Zeka & Üretim",
   items: ["models", "media", "swarm", "ekip"]},
  {id: "sistem", label: "Sistem & Güvenlik",
   items: ["system", "paths", "policy", "night", "kosullar"]},
  {id: "hesap", label: "Hesaplar & Entegrasyonlar",
   items: ["whatsapp", "whatsapp-card", "connections",
           "plugins", "integrations"]},
  {id: "zaman", label: "Zaman & Yedek",
   items: ["takvim", "history", "profiles"]},
];
const ITEM2SUPER = {};
const ITEM_ORDER = {};
SUPER_GROUPS.forEach((sg, si) => sg.items.forEach((it, ii) => {
  ITEM2SUPER[it] = sg.id;
  ITEM_ORDER[it] = si * 100 + ii;
}));
const NAV_LABELS = {
  "ui": "Arayüz", "chat": "Sohbet", "models": "Modeller",
  "media": "Medya", "swarm": "Sürü", "ekip": "Ekip",
  "persona": "Persona", "takvim": "Takvim", "kosullar": "Koşullar",
  "night": "Gece vardiyası", "whatsapp": "WhatsApp",
  "whatsapp-card": "WhatsApp Köprüsü", "system": "Sistem",
  "paths": "Yollar", "policy": "Güvenlik & Politika",
  "connections": "🔗 Hesap Bağlantıları", "plugins": "Eklentiler",
  "integrations": "Entegrasyonlar", "history": "Değişiklik Geçmişi",
  "profiles": "Profil Setleri",
};

async function renderAyarlar() {
  if (activeSec !== "ayarlar") return;   // geç kalan render paneli ezmesin
  const p = $("#panel");
  const g = panelStart();
  p.innerHTML = '<div class="panel-section">Yükleniyor…</div>';
  try {
    const s = await api("/api/settings");
    appSettings = s.values;
    // Seviye kilitli kişiselleştirme ayarları — status()["gates"]
    const ch = await api("/api/character").catch(() => null);
    const charGates = {};
    for (const gt of (ch?.gates || [])) charGates[gt.key] = gt;
    // Süper grup seçici — 5 büyük grup; seçim üye chip'lerini açar.
    // history yalnızca kayıt varsa listelenir (aşağıda option silinir).
    const _present = new Set(Object.keys(s.schema));
    ["connections", "plugins", "integrations", "whatsapp-card",
     "history", "profiles"].forEach(k => _present.add(k));
    const navOpts = SUPER_GROUPS
      .filter(sg => sg.items.some(it => _present.has(it)))
      .map(sg => `<option value="${sg.id}">${sg.label}</option>`).join("");
    let html = '<input id="set-q" placeholder="Ayarda ara…" ' +
      'style="width:100%;margin-bottom:8px;font-size:13px">' +
      '<select id="set-nav" style="width:100%;margin-bottom:6px;font-size:12.5px">' +
      '<option value="">Tüm bölümler</option>' + navOpts + '</select>' +
      '<div id="set-sub" style="display:none;gap:4px;flex-wrap:wrap;margin-bottom:10px"></div>' +
      '<div class="readonly-note">⚠ Finansal sistem engeli bu listede ' +
      'yoktur — değiştirilemez. Tehlikeli ayarlar anında uygulanır ve günlüğe yazılır.</div>' +
      '<div class="set-group" id="setgrp-plugins"><h4>Eklentiler</h4>' +
      '<div id="plugins-sum" style="font-size:12px;color:var(--text-dim)">Yükleniyor…</div></div>' +
      '<div class="set-group" id="setgrp-integrations"><h4>Entegrasyonlar</h4>' +
      '<div id="int-sum" style="font-size:12px;color:var(--text-dim)">Yükleniyor…</div>' +
      '<div id="int-search" style="margin-top:8px;display:none">' +
      '<div style="display:flex;gap:6px;flex-wrap:wrap"><input id="int-q" placeholder="Vektör hafızada ara…" style="flex:1;min-width:0;font-size:12px">' +
      '<button id="int-go" style="font-size:11px;flex:none">Ara</button></div>' +
      '<div id="int-res" style="font-size:11.5px;margin-top:6px"></div></div>' +
      '<div id="int-ext" style="margin-top:10px;display:none">' +
      '<div style="font-size:11px;color:var(--text-dim);margin-bottom:4px">Harici modelle tamamlama (litellm)</div>' +
      '<div style="display:flex;gap:6px;flex-wrap:wrap"><input id="int-ext-model" placeholder="openai/gpt-4o-mini" style="flex:1;min-width:0;font-size:12px">' +
      '<input id="int-ext-prompt" placeholder="mesaj…" style="flex:2;min-width:0;font-size:12px"></div>' +
      '<div style="display:flex;gap:6px;margin-top:4px;flex-wrap:wrap"><input id="int-ext-base" placeholder="api_base (opsiyonel, örn. http://localhost:8080/v1)" style="flex:1;min-width:0;font-size:11px">' +
      '<button id="int-ext-go" style="font-size:11px;flex:none">Gönder</button></div>' +
      '<div id="int-ext-res" style="font-size:11.5px;margin-top:6px;white-space:pre-wrap"></div></div></div>';
    // grup bazlı varsayılanlar — "tümünü sıfırla" için
    const grpDefaults = {};
    let histCount = 0;
    for (const [g, specs] of Object.entries(s.schema))
      grpDefaults[g] = Object.fromEntries(
        specs.filter(sp => sp.default !== undefined)
             .map(sp => [sp.key, sp.default]));
    for (const [grp, specs] of Object.entries(s.schema)) {
      const vals = s.values[grp] || {};
      const grpReset = Object.keys(grpDefaults[grp] || {}).length
        ? ` <button class="set-grp-reset" data-g="${grp}"
             title="Gruptaki tüm ayarları varsayılana döndür"
             style="font-size:10px;padding:0 6px">↺ grup</button>` : "";
      // Gruplar katlanabilir — uzun ayarlar listesi sonsuz kaydırma
      // yerine özet görünüm sunar; açık/kapalı durumu localStorage'da.
      const grpOpen = (JSON.parse(localStorage.getItem("jc_set_open") || "{}"));
      const isOpen = grpOpen[grp] ?? (["ui", "models"].includes(grp));
      html += `<div class="set-group" id="setgrp-${grp}"><h4 class="set-grp-h" data-g="${grp}" style="cursor:pointer;user-select:none">` +
        `<span class="set-grp-chev" style="display:inline-block;width:12px">${isOpen ? "▾" : "▸"}</span>` +
        `${GROUP_LABELS[grp] || grp}${grpReset}</h4>` +
        `<div class="set-body" data-g="${grp}" style="${isOpen ? "" : "display:none"}">`;
      for (const sp of specs) {
        const v = vals[sp.key];
        const restart = sp.restart ? ' <span class="set-badge">↻ restart</span>' : "";
        const gate = charGates[`${grp}.${sp.key}`];
        let ctrl = "";
        if (sp.type === "bool") {
          ctrl = `<input type="checkbox" data-g="${grp}" data-k="${sp.key}" ${v ? "checked" : ""}>`;
        } else if (sp.options) {
          // Mevcut değer listede yoksa (eski/özel değer) sona ekle —
          // kullanıcının ayarı kaybolmasın
          const opts = [...sp.options];
          if (v !== undefined && v !== null && !opts.some(o => String(o) === String(v)))
            opts.push(v);
          ctrl = `<select data-g="${grp}" data-k="${sp.key}">` +
            opts.map(o => `<option value="${escapeHtml(String(o))}" ${String(o) === String(v) ? "selected" : ""}>${escapeHtml(String(o))}</option>`).join("") +
            `</select>`;
        } else if (sp.type === "list") {
          // Liste ayarları: nesne öğeli listeler JSON olarak,
          // skaler listeler satır satır düzenlenir
          const items = Array.isArray(v) ? v : [];
          const hasObj = items.some(x => x && typeof x === "object");
          const content = hasObj ? JSON.stringify(items, null, 1)
                                 : items.join("\n");
          ctrl = `<textarea data-g="${grp}" data-k="${sp.key}" rows="${hasObj ? 6 : 3}" ` +
            `data-json="${hasObj ? 1 : 0}" ` +
            `placeholder="${hasObj ? "JSON dizi: [{&quot;ad&quot;:&quot;...&quot;}]" : "Her satıra bir öğe&#10;örn: E:\\Önemli"}" ` +
            `style="flex:1;min-width:0;font-family:inherit;font-size:12px">${escapeHtml(content)}</textarea>`;
        } else {
          ctrl = `<input type="${sp.type === "str" ? "text" : "number"}" ` +
            `data-g="${grp}" data-k="${sp.key}" value="${escapeHtml(String(v ?? ""))}" ` +
            (sp.min != null ? `min="${sp.min}" ` : "") +
            (sp.max != null ? `max="${sp.max}" ` : "") +
            (sp.type === "float" ? 'step="0.1"' : 'step="1"') + `>`;
          // Vurgu rengi: renk seçici + hazır swatch'lar — hex yazma
          // zahmetini kaldırır, anında önizlenir.
          if (grp === "ui" && sp.key === "accent_color") {
            const presets = ["#7aa2f7", "#bb9af7", "#9ece6a", "#e0af68",
                             "#f7768e", "#7dcfff", "#ff9e64", "#c0caf5"];
            const cur = /^#[0-9a-fA-F]{6}$/.test(String(v || "")) ? v : "#7aa2f7";
            ctrl = `<span style="display:flex;gap:4px;align-items:center;flex-wrap:wrap">` +
              `<input type="color" class="accent-pick" value="${cur}" ` +
              `title="Renk seç" style="width:34px;height:26px;padding:0;border:1px solid var(--border);border-radius:5px;background:none;cursor:pointer">` +
              presets.map(c =>
                `<button class="accent-sw" data-c="${c}" title="${c}" ` +
                `style="width:18px;height:18px;border-radius:5px;border:1px solid var(--border);` +
                `background:${c};cursor:pointer;${String(v).toLowerCase() === c ? "outline:2px solid var(--text);outline-offset:1px" : ""}"></button>`).join("") +
              `</span>` + ctrl;
          }
        }
        const lockBadge = gate?.locked
          ? ` <span class="set-badge" title="${escapeHtml(gate.min_level)} seviyesinde açılır — /karakter">🔒 ${escapeHtml(gate.min_level)}+</span>` : "";
        const lockCtrl = gate?.locked
          ? `<span style="font-size:11px;color:var(--text-dim);cursor:help" ` +
            `title="${escapeHtml(gate.min_level)} seviyesinde açılır — 🎭 rozetine tıkla">🔒 kilitli</span>` : ctrl;
        html += `<div class="set-row${sp.type === "list" ? " list-row" : ""}">
          <div class="sl"><b>${sp.label}</b>${restart}${lockBadge}
            ${sp.help ? `<small>${sp.help}</small>` : ""}</div>${lockCtrl}
          <button class="set-reset" data-g="${grp}" data-k="${sp.key}"
            data-def="${escapeHtml(JSON.stringify(sp.default ?? ""))}"
            title="Varsayılana dön">↺</button></div>`;
      }
      // S5/Q5 — persona tonu için canlı önizleme (kaydetmeden gör)
      if (grp === "persona") {
        html += `<div class="persona-preview" id="persona-preview"></div>`;
      }
      html += `</div></div>`;
    }
    // WhatsApp köprüsü kartı — durum + QR + köprü kontrolleri
    // (şema-driven grubun üstüne değil, ayrı kart olarak)
    html += `<div class="set-group" id="setgrp-whatsapp-card"><h4>WhatsApp Köprüsü</h4>` +
      `<div id="wa-card" style="font-size:12px;color:var(--text-dim)">Yükleniyor…</div></div>`;
    // hesap bağlantıları — gmail/github/openai vb. dış servisler
    try {
      const cn = await api("/api/connections");
      html += `<div class="set-group" id="setgrp-connections"><h4>🔗 Hesap Bağlantıları</h4>` +
        `<div class="readonly-note">Token/anahtarlar <code>data/connections.json</code> ` +
        `altında saklanır; hiçbir yere gönderilmez. Sosyal medya ` +
        `(Instagram/YouTube/TikTok) hesapları 📣 Sosyal Medya panelinde.</div>`;
      for (const s of cn.services || []) {
        const acc = (cn.accounts || {})[s.id] || {};
        const fhtml = (s.fields || []).map(f =>
          `<div class="set-row"><div class="sl"><b style="font-size:11.5px">${escapeHtml(f.label)}${f.required ? " *" : ""}</b></div>` +
          `<input type="${f.secret ? "password" : "text"}" data-cs="${s.id}" data-cf="${f.key}" ` +
          `value="${escapeHtml(String(acc[f.key] || ""))}" placeholder="${escapeHtml(f.placeholder || "")}" ` +
          `autocomplete="off" style="flex:1 1 220px;min-width:170px;font-size:12px"></div>`).join("");
        const guide = (s.guide || []).length
          ? `<details style="margin:4px 0"><summary style="font-size:11px;color:var(--text-dim);cursor:pointer">Nasıl alınır?</summary>` +
            `<ol style="font-size:11.5px;margin:4px 0 4px 18px">${s.guide.map(g => `<li>${escapeHtml(g)}</li>`).join("")}</ol></details>` : "";
        const badge = s.configured
          ? `<span class="conn-badge ok">● Bağlı</span>`
          : `<span class="conn-badge dim">○ Tanımlı değil</span>`;
        html += `<div class="conn-card" data-svc="${s.id}">
          <div class="conn-head">
            <span class="conn-ico">${s.icon || "🔗"}</span>
            <div style="flex:1;min-width:0">
              <b style="font-size:12.5px">${escapeHtml(s.name)}</b>
              ${badge}<span class="conn-verify-res" style="font-size:10.5px;color:var(--text-dim);margin-left:6px"></span>
              <div style="font-size:11px;color:var(--text-dim)">${escapeHtml(s.desc || "")}</div>
            </div>
            <span style="display:flex;gap:5px;flex-shrink:0">
              <button class="conn-verify" data-s="${s.id}" style="font-size:10.5px">Test</button>
              <button class="conn-save btn-primary" data-s="${s.id}" style="font-size:10.5px">Kaydet</button>
              ${s.configured ? `<button class="conn-del" data-s="${s.id}" style="font-size:10.5px">Kaldır</button>` : ""}
            </span>
          </div>
          ${guide}${fhtml}</div>`;
      }
      html += `</div>`;
    } catch (e) {}
    // değişiklik geçmişi — günlüğeki 'settings' kayıtları
    try {
      const j = await api("/api/journal?limit=300");
      const hist = (j.entries || []).filter(e => e.kind === "settings")
        .slice(-12).reverse();
      histCount = hist.length;
      if (hist.length) {
        html += `<div class="set-group" id="setgrp-history"><h4>Değişiklik Geçmişi</h4>` +
          hist.map(e => `<div class="kv"><span>${new Date(e.ts*1000)
            .toLocaleString("tr-TR")}</span><b style="font-weight:400;font-size:11.5px">${escapeHtml(e.summary)}</b></div>`).join("") +
          `</div>`;
      }
    } catch (e) {}
    // profil setleri — adlandırılmış ayar anlık görüntüleri (tarayıcıda saklanır)
    const profs = JSON.parse(localStorage.getItem("jc_set_profiles") || "{}");
    html += `<div class="set-group" id="setgrp-profiles"><h4>Profil Setleri</h4>
      <div style="display:flex;gap:6px;flex-wrap:wrap">
        <select id="prof-sel" style="flex:1;min-width:120px;font-size:12px">
          ${Object.keys(profs).map(n => `<option>${escapeHtml(n)}</option>`).join("")}
          <option value="">— yeni profil —</option></select>
        <button id="prof-name-btn" style="font-size:11px">Adlandır+Kaydet</button>
        <button id="prof-load" style="font-size:11px">Yükle</button>
        <button id="prof-del" style="font-size:11px">Sil</button>
        <button id="set-export" style="font-size:11px" title="Tüm ayarları JSON olarak indir">⬇ Dışa aktar</button>
        <button id="set-import" style="font-size:11px" title="Daha önce dışa aktarılmış ayarları yükle">⬆ İçe aktar</button>
        <input type="file" id="set-import-file" accept=".json,application/json" style="display:none">
      </div>
      <small style="color:var(--text-dim)">Anlık görüntü bu tarayıcıda saklanır;
      yükleme tüm grupları değiştirir ve günlüğe yazılır.</small></div>`;
    if (!panelAlive(g)) return;
    p.innerHTML = html;
    // Bölüm sıralaması — set-group'lar süper grup sırasına göre
    // (içlerinde üye sırası korunur) yeniden dizer; bilinmeyenler sona.
    [...p.querySelectorAll(".set-group")].sort((a, b) =>
      (ITEM_ORDER[a.id.replace("setgrp-", "")] ?? 9999) -
      (ITEM_ORDER[b.id.replace("setgrp-", "")] ?? 9999)
    ).forEach(el => p.appendChild(el));
    // NOT: geçmiş kaydı yoksa setgrp-history zaten render edilmez;
    // üye chip'leri de var olmayan #setgrp-<k>'ları eler — ek iş yok.
    applyThemeAndScale();
    // sekme görünümü: setView "" (tümü) | süper grup id | üye id
    let setView = "";
    const applySetTab = () => {
      const isSuper = SUPER_GROUPS.some(sg => sg.id === setView);
      $$(".set-group").forEach(g => {
        const key = g.id.replace("setgrp-", "");
        const show = !setView ||
          (isSuper ? ITEM2SUPER[key] === setView : key === setView);
        g.style.display = show ? "" : "none";
      });
    };
    // Süper grup seçilince üye chip'leri — tek bölüme atlama
    const renderSubChips = () => {
      const box = $("#set-sub");
      if (!box) return;
      const sg = SUPER_GROUPS.find(s => s.id === setView);
      const items = sg ? sg.items.filter(k =>
        p.querySelector(`#setgrp-${k}`)) : [];
      if (!items.length) { box.style.display = "none"; box.innerHTML = ""; return; }
      box.style.display = "flex";
      box.innerHTML = items.map(k =>
        `<button class="chip set-sub-chip" data-k="${k}" ` +
        `style="cursor:pointer;font-size:11px;background:none">` +
        `${NAV_LABELS[k] || GROUP_LABELS[k] || k}</button>`).join("");
      box.querySelectorAll(".set-sub-chip").forEach(b => b.onclick = () => {
        setView = b.dataset.k;
        box.querySelectorAll(".set-sub-chip").forEach(x =>
          x.classList.toggle("set-chip-on", x === b));
        applySetTab();
      });
    };
    const _nav = $("#set-nav");
    if (_nav) _nav.onchange = () => {
      setView = _nav.value;
      renderSubChips();
      applySetTab();
    };
    // grup katlama — durum localStorage'da kalıcı
    $$(".set-grp-h").forEach(h => h.onclick = e => {
      if (e.target.closest(".set-grp-reset")) return;
      const g = h.dataset.g;
      const body = p.querySelector(`.set-body[data-g="${g}"]`);
      const open = body.style.display !== "none";
      body.style.display = open ? "none" : "";
      h.querySelector(".set-grp-chev").textContent = open ? "▸" : "▾";
      const st = JSON.parse(localStorage.getItem("jc_set_open") || "{}");
      st[g] = !open;
      localStorage.setItem("jc_set_open", JSON.stringify(st));
    });
    applySetTab();
    // profil setleri
    const profStore = () => JSON.parse(localStorage.getItem("jc_set_profiles") || "{}");
    const profSave = () => {
      const name = (prompt("Profil adı:", "iş") || "").trim();
      if (!name) return;
      const all = profStore();
      all[name] = JSON.parse(JSON.stringify(appSettings));
      localStorage.setItem("jc_set_profiles", JSON.stringify(all));
      toast("💾 Profil kaydedildi: " + name); renderAyarlar();
    };
    $("#prof-name-btn") && ($("#prof-name-btn").onclick = profSave);
    $("#prof-load") && ($("#prof-load").onclick = async () => {
      const name = $("#prof-sel").value;
      const snap = profStore()[name];
      if (!snap) { toast("Önce bir profil seç"); return; }
      if (!await uiConfirm(`"${name}" profili yüklensin mi? Mevcut ayarlar değişir.`)) return;
      for (const [g, vals] of Object.entries(snap)) {
        await api(`/api/settings/${g}`, {method: "PUT",
          headers: {"Content-Type": "application/json"},
          body: JSON.stringify(vals)});
      }
      toast("📂 Profil yüklendi: " + name); renderAyarlar();
    });
    $("#prof-del") && ($("#prof-del").onclick = () => {
      const name = $("#prof-sel").value;
      if (!name) return;
      const all = profStore(); delete all[name];
      localStorage.setItem("jc_set_profiles", JSON.stringify(all));
      renderAyarlar();
    });
    // grup bazlı sıfırlama
    p.querySelectorAll(".set-grp-reset").forEach(b => b.onclick = async () => {
      const g = b.dataset.g;
      const defs = grpDefaults[g] || {};
      if (!Object.keys(defs).length) return;
      if (!await uiConfirm(`"${GROUP_LABELS[g] || g}" grubundaki tüm ayarlar varsayılana dönsün mü?`, {danger: true})) return;
      const r = await api(`/api/settings/${g}`, {method: "PUT",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify(defs)});
      if (r.ok) { toast("↺ " + (GROUP_LABELS[g] || g) + " varsayılana döndü"); renderAyarlar(); }
      else toast("Sıfırlanamadı: " + JSON.stringify(r.errors || r.detail || r));
    });
    // ayar dışa/içe aktarım — profil setlerinden bağımsız tam yedek
    $("#set-export")?.addEventListener("click", () => {
      const blob = new Blob([JSON.stringify(appSettings, null, 2)],
                            {type: "application/json"});
      const a = document.createElement("a");
      a.href = URL.createObjectURL(blob);
      a.download = `marjio-ayarlar-${new Date().toISOString().slice(0, 10)}.json`;
      a.click();
      URL.revokeObjectURL(a.href);
      toast("⬇ Ayarlar indirildi");
    });
    $("#set-import")?.addEventListener("click", () => $("#set-import-file").click());
    $("#set-import-file")?.addEventListener("change", async e => {
      const f = e.target.files[0];
      e.target.value = "";
      if (!f) return;
      try {
        const snap = JSON.parse(await f.text());
        if (!snap || typeof snap !== "object" || Array.isArray(snap))
          throw new Error("geçersiz dosya");
        if (!await uiConfirm("İçe aktarılan ayarlar tüm gruplara uygulanacak. Devam?", {danger: true})) return;
        let ok = 0, fail = 0;
        for (const [g, vals] of Object.entries(snap)) {
          if (!vals || typeof vals !== "object") { fail++; continue; }
          try {
            const r = await api(`/api/settings/${g}`, {method: "PUT",
              headers: {"Content-Type": "application/json"},
              body: JSON.stringify(vals)});
            if (r.ok) ok++; else fail++;
          } catch (_) { fail++; }
        }
        toast(`📥 ${ok} grup uygulandı${fail ? `, ${fail} grup atlandı` : ""}`);
        renderAyarlar();
      } catch (err) { toast("İçe aktarma hatası: " + err); }
    });
    // varsayılana dön
    p.querySelectorAll(".set-reset").forEach(b => b.onclick = async () => {
      const def = JSON.parse(b.dataset.def);
      await api(`/api/settings/${b.dataset.g}`, {
        method: "PUT", headers: {"Content-Type": "application/json"},
        body: JSON.stringify({[b.dataset.k]: def})});
      renderAyarlar();
    });
    // ayar arama: satır bazlı filtreleme — eşleşen gruplar otomatik
    // açılır (katlı gövdede eşleşme görünmezdi); temizlenince
    // jc_set_open'daki katlama durumu geri yüklenir.
    $("#set-q").oninput = e => {
      const f = e.target.value.toLowerCase();
      $$(".set-row").forEach(row => {
        const hay = row.textContent.toLowerCase() + "|" +
          [...row.querySelectorAll("input,select,textarea")]
            .map(el => String(el.value || "").toLowerCase()).join("|");
        row.style.display = !f || hay.includes(f) ? "" : "none";
      });
      const grpOpen = JSON.parse(localStorage.getItem("jc_set_open") || "{}");
      $$(".set-group").forEach(g => {
        const grp = g.id.replace("setgrp-", "");
        const body = g.querySelector(".set-body");
        // .set-body'siz gruplar (bağlantılar, eklentiler…) tüm
        // .set-row'larıyla değerlendirilir
        const anyVisible = [...(body || g).querySelectorAll(".set-row")]
          .some(r => r.style.display !== "none");
        if (f) {
          // arama: yalnız eşleşen gruplar; body'si geçici açık
          g.style.display = anyVisible ? "" : "none";
          if (body) {
            if (anyVisible) {
              body.dataset.autoOpen = "1";
              body.style.display = "";
            }
          }
        } else {
          g.style.display = "";
          if (body && body.dataset.autoOpen) {
            delete body.dataset.autoOpen;
            const open = grpOpen[grp] ?? (["ui", "models"].includes(grp));
            body.style.display = open ? "" : "none";
            const chev = g.querySelector(".set-grp-chev");
            if (chev) chev.textContent = open ? "▾" : "▸";
          }
        }
      });
      if (!f) applySetTab();
    };
    refreshPersonaPreview();
    // yalnızca gerçek ayar kontrolleri — data-k'siz data-g'ler
    // (çipler, grup başlıkları, reset butonları) kapsam dışı
    p.querySelectorAll("[data-g][data-k]").forEach(el => {
      if (el.dataset.g === "persona")
        el.addEventListener("input", refreshPersonaPreview);
      el.onchange = async () => {
        const g = el.dataset.g, k = el.dataset.k;
        let v;
        if (el.type === "checkbox") v = el.checked;
        else if (el.tagName === "SELECT") {
          const cur = appSettings[g]?.[k];
          // Sayısal seçeneklerde sayıya geri çevir
          v = /^-?\d+(\.\d+)?$/.test(el.value) && typeof cur === "number"
            ? Number(el.value) : el.value;
        } else if (el.tagName === "TEXTAREA") {
          if (el.dataset.json === "1") {
            try {
              const parsed = JSON.parse(el.value);
              v = Array.isArray(parsed) ? parsed : [parsed];
            } catch (e) {
              toast("JSON hatası: " + e.message);
              return;
            }
          } else {
            v = el.value.split("\n").map(s => s.trim()).filter(Boolean);
          }
        } else {
          v = el.type === "number" ? Number(el.value) : el.value;
        }
        const r = await api(`/api/settings/${g}`, {
          method: "PUT", headers: {"Content-Type": "application/json"},
          body: JSON.stringify({[k]: v}),
        });
        if (r.ok) {
          if (!appSettings[g]) appSettings[g] = {};
          appSettings[g][k] = v;
          if (r.restart_notes?.length)
            toast("Kaydedildi — restart gerekli:<br>" +
              r.restart_notes.join("<br>"), 10000);
          else toast("✓ Kaydedildi");
          applyThemeAndScale();
        } else {
          toast("Reddedildi: " + JSON.stringify(r.errors || r.detail || r));
          renderAyarlar();
        }
      };
    });
    // vurgu rengi seçici + swatch'lar — hex input'u güncelleyip
    // mevcut kaydet akışını tetikler; anında canlı önizleme de olur.
    const accentHex = p.querySelector(
      'input[data-g="ui"][data-k="accent_color"]');
    // input = yalnızca canlı önizleme (sürüklemede PUT spam'i olmasın);
    // change = seçici kapanışı/swatch → tek seferlik kayıt
    const accentPreview = hex => {
      if (accentHex) accentHex.value = hex;
      document.documentElement.style.setProperty("--accent", hex);
    };
    const accentApply = hex => {
      accentPreview(hex);
      if (accentHex) accentHex.dispatchEvent(new Event("change"));
    };
    p.querySelector(".accent-pick")?.addEventListener("input", e =>
      accentPreview(e.target.value));
    p.querySelector(".accent-pick")?.addEventListener("change", e =>
      accentApply(e.target.value));
    p.querySelectorAll(".accent-sw").forEach(b =>
      b.onclick = () => accentApply(b.dataset.c));
    // vektör arama — Enter da çalışsın
    $("#int-q")?.addEventListener("keydown", e => {
      if (e.key === "Enter") $("#int-go")?.click();
    });
    // hesap bağlantıları — kaydet / test / kaldır
    p.querySelectorAll(".conn-save").forEach(b => b.onclick = async () => {
      const sid = b.dataset.s;
      const fields = {};
      p.querySelectorAll(`[data-cs="${sid}"][data-cf]`).forEach(el => {
        const v = el.value.trim();
        if (v) fields[el.dataset.cf] = v;
      });
      if (!Object.keys(fields).length) { toast("Değişiklik yok"); return; }
      const r = await api(`/api/connections/${sid}`, {method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({fields})});
      if (r.ok) {
        // Kaydet sonrası otomatik doğrulama — bağlantının gerçekten
        // çalıştığını kullanıcı anında görsün (teyit akışı).
        const card = p.querySelector(`.conn-card[data-svc="${sid}"]`);
        const resEl = card?.querySelector(".conn-verify-res");
        const vr = await api(`/api/connections/${sid}/verify`, {method: "POST"});
        const msg = (vr.ok ? "✅ " : "❌ ") + (vr.detail || "");
        if (resEl) {
          resEl.textContent = "test: " + msg;
          resEl.style.color = vr.ok ? "var(--ok)" : "var(--danger)";
        }
        toast(msg);
        renderAyarlar();
      }
      else toast("Hata: " + JSON.stringify(r.detail || r));
    });
    p.querySelectorAll(".conn-verify").forEach(b => b.onclick = async () => {
      b.disabled = true; b.textContent = "…";
      const card = b.closest(".conn-card");
      const resEl = card?.querySelector(".conn-verify-res");
      const r = await api(`/api/connections/${b.dataset.s}/verify`, {method: "POST"});
      const msg = (r.ok ? "✅ " : "❌ ") + (r.detail || "");
      toast(msg);
      if (resEl) {
        resEl.textContent = msg;
        resEl.style.color = r.ok ? "var(--ok)" : "var(--danger)";
      }
      b.disabled = false; b.textContent = "Test";
    });
    p.querySelectorAll(".conn-del").forEach(b => b.onclick = async () => {
      if (!await uiConfirm("Bağlantı kaldırılsın mı?", {danger: true})) return;
      await api(`/api/connections/${b.dataset.s}`, {method: "DELETE"});
      renderAyarlar();
    });
    // WhatsApp köprüsü kartı — cloud/baileys durumu + QR + kontroller
    (function waCard() {
      const el = p.querySelector("#wa-card");
      if (!el) return;
      let poll = null;
      async function draw() {
        if (!panelAlive(g) || !el.isConnected) { clearInterval(poll); return; }
        try {
          const [st, qr] = await Promise.all([
            api("/api/whatsapp/status").catch(() => null),
            api("/api/whatsapp/bridge/qr").catch(() => null)]);
          if (!st) { el.innerHTML = "WhatsApp durumu alınamadı"; return; }
          const b = st.bridge || {};
          const gw = st.gateway || "cloud";
          let h = `<div class="kv"><span>Gateway</span><b>${gw === "baileys" ? "Kişisel numara (Baileys)" : "Meta Cloud API"}</b></div>` +
            `<div class="kv"><span>Durum</span><b>${st.enabled ? (st.configured ? "● Hazır" : "○ Ayar eksik") : "○ Kapalı"}</b></div>`;
          if (gw === "baileys") {
            h += `<div class="kv"><span>Köprü</span><b>${b.connected ? "● Bağlı " + escapeHtml(b.phone || "") : b.running ? "◌ Bağlanıyor…" : "○ Kapalı"}</b></div>`;
            if (b.last_error) h += `<div style="font-size:11px;color:var(--danger,#f7768e)">${escapeHtml(b.last_error)}</div>`;
            if (!b.bridge_installed) h += `<div style="font-size:11px;color:var(--text-dim)">Node bağımlılıkları yok — tools/whatsapp-baileys'te <code>npm install</code></div>`;
            if (!b.node_ok) h += `<div style="font-size:11px;color:var(--danger,#f7768e)">Node.js bulunamadı</div>`;
            h += `<div style="display:flex;gap:6px;margin-top:6px;flex-wrap:wrap">` +
              `<button class="wa-bridge-btn" data-a="start" style="font-size:11px">▶ Başlat</button>` +
              `<button class="wa-bridge-btn" data-a="stop" style="font-size:11px">■ Durdur</button>` +
              `<button class="wa-bridge-btn" data-a="logout" style="font-size:11px" title="Oturumu sıfırla — yeniden QR gerekir">↺ QR sıfırla</button></div>`;
            if (qr && qr.qr) {
              h += `<div style="margin-top:8px"><img src="/api/whatsapp/bridge/qr.png?t=${Date.now()}" style="width:200px;border-radius:8px;background:#fff;padding:6px" alt="WhatsApp QR">` +
                `<div style="font-size:10.5px;color:var(--text-dim);margin-top:4px">WhatsApp → Bağlı cihazlar → Cihaz bağla ile okut (QR ~20sn'de yenilenir)</div></div>`;
            } else if (b.running && !b.connected) {
              h += `<div style="font-size:11px;color:var(--text-dim);margin-top:6px">QR bekleniyor… (köprü başlatıldıysa birkaç saniye sürebilir)</div>`;
            }
          } else {
            h += `<div style="font-size:11px;color:var(--text-dim);margin-top:4px">Resmi API: Ayarlar → WhatsApp alanlarını doldur + Meta dashboard'da webhook'u <code>/api/whatsapp/webhook</code> adresine bağla.</div>`;
          }
          el.innerHTML = h;
          el.querySelectorAll(".wa-bridge-btn").forEach(btn => {
            btn.onclick = async () => {
              const a = btn.dataset.a;
              if (a === "logout" && !await uiConfirm(
                  "WhatsApp oturumu sıfırlansın mı? Yeniden QR okutman gerekir.",
                  {danger: true})) return;
              btn.disabled = true;
              try {
                await api(`/api/whatsapp/bridge/${a}`, {method: "POST"});
              } catch (e) { toast("Köprü: " + (e.message || e)); }
              setTimeout(draw, 800);
            };
          });
          // QR varken 4sn'de bir tazele (QR ~20sn'de yenilenir)
          clearInterval(poll);
          if (qr && qr.qr) poll = setInterval(draw, 4000);
        } catch (e) { el.innerHTML = "WhatsApp kartı hatası"; }
      }
      draw();
    })();
    // Eklenti özeti — MCP + özel araç + skill paketleri tek satırda
    try {
      const [mcp, ct, sp, sk] = await Promise.all([
        api("/api/mcp/servers"), api("/api/custom-tools"),
        api("/api/skillpacks"), api("/api/skills")]);
      const mcpSrv = mcp.servers || mcp.items || [];
      const mcpBad = mcpSrv.filter(s => s.probe && s.probe.ok === false).length;
      const tools = ct.items || [];
      const packs = sp.packs || sp.items || [];
      const skills = sk.skills || sk.items || [];
      const parts = [
        `${mcpSrv.length} MCP sunucu${mcpBad ? ` (${mcpBad} ⚠)` : ""}`,
        `${tools.length} özel araç`,
        `${packs.length} skill paketi`,
        `${skills.length} skill`];
      const el = p.querySelector("#plugins-sum");
      if (el) el.innerHTML = parts.join(" · ") +
        ` — yönetim: <a href="#yetenekler" style="color:var(--accent)">Yetenekler</a>`;
    } catch (e) {}
    // Entegrasyonlar — litellm/instructor, turkishnlp, qdrant + subagent'lar
    try {
      const [ist, subs, up] = await Promise.all([
        api("/api/integrations/status").catch(() => null),
        api("/api/subagents").catch(() => null),
        api("/api/userprofile").catch(() => null)]);
      const el = p.querySelector("#int-sum");
      if (el) {
        const mark = ok => ok ? "✅" : "⚪";
        const L = (ist && ist.litellm_instructor) || {};
        const T = (ist && ist.turkishnlp) || {};
        const V = (ist && ist.vectormem) || {};
        el.innerHTML =
          `<div class="kv"><span>LiteLLM + Instructor</span>` +
          `<b>${mark(L.litellm)} ${L.litellm ? "kurulu" : "yok"}` +
          `${(L.connected || []).length ? " · bağlı: " + L.connected.join(", ") : ""}` +
          `${!(L.connected || []).length && (L.providers || []).length ? " · " + L.providers.length + " env anahtarı" : ""}</b></div>` +
          `<div class="kv"><span>TurkishNLP</span>` +
          `<b>${mark(T.turkishnlp)} ${T.data_ready ? "veri hazır" : "veri yok"}</b></div>` +
          `<div class="kv"><span>Vektör Hafıza (Qdrant)</span>` +
          `<b>${mark(V.qdrant)} ${V.points ?? 0} kayıt · ${escapeHtml(V.collection || "")}</b></div>` +
          `<div class="kv"><span>Subagent Profilleri</span>` +
          `<b>${((subs && subs.profiles) || []).length} rol — /bol görevlerinde otomatik</b></div>` +
          (up ? `<div class="kv"><span>Kullanıcı Profili</span>` +
            `<b>${up.messages || 0} mesaj · ${up.facts || 0} tercih` +
            ` · ${up.keywords || 0} konu` +
            ` <button id="up-reset" style="font-size:10px;margin-left:6px">sıfırla</button></b></div>` : "") +
          `<div style="margin-top:6px;font-size:11px;color:var(--text-dim)">` +
          `Roller: ${((subs && subs.profiles) || []).map(x => escapeHtml(x.name)).join(", ")}</div>` +
          (up && up.context ? `<details style="margin-top:6px;font-size:11px;color:var(--text-dim)"><summary>profil bağlamı (modele giden)</summary><pre style="white-space:pre-wrap;font-size:10.5px">${escapeHtml(up.context)}</pre></details>` : "");
        const ur = p.querySelector("#up-reset");
        if (ur) ur.onclick = async () => {
          if (!await uiConfirm("Kullanıcı profili sıfırlansın mı?", {danger: true})) return;
          await api("/api/userprofile/reset", {method: "POST"});
          renderAyarlar && renderAyarlar();
        };
        if (V.qdrant) {
          const sb = p.querySelector("#int-search");
          if (sb) sb.style.display = "";
        }
        if (L.litellm) {
          const xb = p.querySelector("#int-ext");
          if (xb) xb.style.display = "";
          const xgo = p.querySelector("#int-ext-go");
          if (xgo && !xgo.dataset.bound) {
            xgo.dataset.bound = "1";
            xgo.onclick = async () => {
              const model = (p.querySelector("#int-ext-model") || {}).value || "";
              const prompt = (p.querySelector("#int-ext-prompt") || {}).value || "";
              const base = (p.querySelector("#int-ext-base") || {}).value || "";
              const res = p.querySelector("#int-ext-res");
              if (!model.trim() || !prompt.trim() || !res) return;
              res.textContent = "…";
              try {
                const r = await api("/api/extllm/complete", {
                  method: "POST",
                  headers: {"Content-Type": "application/json"},
                  body: JSON.stringify({
                    model: model.trim(),
                    api_base: base.trim() || null,
                    messages: [{role: "user", content: prompt}]})});
                res.textContent = r.ok ? (r.text || "(boş)")
                                       : ("hata: " + (r.error || "?"));
              } catch (e) { res.textContent = "hata: " + e; }
            };
          }
        }
        if (V.qdrant) {
          const go = p.querySelector("#int-go");
          if (go && !go.dataset.bound) {
            go.dataset.bound = "1";
            go.onclick = async () => {
              const q = (p.querySelector("#int-q") || {}).value || "";
              const res = p.querySelector("#int-res");
              if (!q.trim() || !res) return;
              res.innerHTML = "aranıyor…";
              try {
                const r = await api("/api/vectormem/search", {
                  method: "POST",
                  headers: {"Content-Type": "application/json"},
                  body: JSON.stringify({query: q, k: 5})});
                res.innerHTML = (r.results || []).length
                  ? r.results.map(h =>
                      `<div class="kv"><span>${h.score.toFixed(2)}</span>` +
                      `<b style="font-weight:400">${escapeHtml((h.text || "").slice(0, 120))}</b></div>`).join("")
                  : '<span style="color:var(--text-dim)">sonuç yok</span>';
              } catch (e) { res.innerHTML = "hata"; }
            };
          }
        }
      }
    } catch (e) {}
    // TTS sesi: piper klasöründeki gerçek .onnx'leri listele
    try {
      const ms = await api("/api/media/status");
      const voices = ms.tts?.voices || [];
      const sel = p.querySelector('select[data-g="media"][data-k="tts_voice"]');
      if (sel && voices.length) {
        const cur = sel.value;
        sel.innerHTML = voices.map(v =>
          `<option value="${v}" ${v === cur ? "selected" : ""}>${v}</option>`).join("");
      }
    } catch (e) {}
  } catch (e) { if (panelAlive(g)) p.innerHTML = "Ayarlar alınamadı: " + e; }
}

// S5 — persona ton ayarları için örnek yanıt önizlemesi.
function refreshPersonaPreview() {
  const host = document.getElementById("persona-preview");
  if (!host) return;
  const val = k => {
    const el = document.querySelector(`#setgrp-persona [data-k="${k}"]`);
    return el ? String(el.value ?? "") : "";
  };
  const hitap = val("hitap") === "siz" ? "siz" : "sen";
  const emoji = val("emoji") || "orta";
  const uzunluk = val("uzunluk") || "dengeli";
  const ton = val("ses_tonu") || "ciddi";
  const marks = emoji === "çok" ? " 🎉✨🚀" : (emoji === "az" ? "" : " ✨");
  const opening = hitap === "siz"
    ? "Tamam, dosyayı sizin için güncelledim."
    : "Tamam, dosyayı senin için güncelledim.";
  let body = " Değişiklik tek satırda; testler geçti.";
  if (uzunluk === "kısa") body = " Testler geçti.";
  else if (uzunluk === "detaylı")
    body = " Önce yedek aldım, sonra satırı değiştirdim, " +
           "ardından ilgili testleri çalıştırdım — 1041 test geçti.";
  const mood = ton === "neşeli" ? "harika!" :
               (ton === "kısa" ? "bitti." : "tamamlandı.");
  host.innerHTML = `<div class="pv-label">Önizleme</div>` +
    `<div class="pv-bubble">${escapeHtml(opening + body + " " + mood + marks)}</div>` +
    `<div class="pv-meta">${escapeHtml(hitap)} hitap · ${escapeHtml(emoji)} emoji · ` +
    `${escapeHtml(uzunluk)} uzunluk · ${escapeHtml(ton)} ton</div>`;
}

function applyThemeAndScale() {
  const u = appSettings?.ui || {};
  if (u.theme) document.documentElement.dataset.theme = u.theme;
  else delete document.documentElement.dataset.theme;
  // font_scale: CSS'te 186 sabit px font-size var — body'deki
  // calc(15px * var(--font-scale)) onları ezemediği için ayar
  // neredeyse hiçbir şeyi büyütmüyordu. zoom tüm UI'ı orantılı
  // ölçekler; --font-scale=1'e sabitlenir ki çift ölçek olmasın.
  const _fs = Number(u.font_scale) || 1;
  document.documentElement.style.zoom = String(_fs);
  document.body.style.setProperty("--font-scale", 1);
  // Q3 — canlı önizleme: yoğunluk, yazı tipi, vurgu rengi
  document.body.classList.toggle("density-compact", u.density === "kompakt");
  document.body.dataset.font = u.font_family || "system";
  document.body.style.fontFamily = u.font_family === "mono"
    ? 'ui-monospace, "Cascadia Code", Consolas, monospace' : "";
  if (u.accent_color && /^#[0-9a-fA-F]{3,8}$/.test(u.accent_color)) {
    document.documentElement.style.setProperty("--accent", u.accent_color);
  } else {
    document.documentElement.style.removeProperty("--accent");
  }
}

// ---------- durum + bildirim ----------
async function loadSettings() {
  try {
    const s = await api("/api/settings");
    appSettings = s.values;
    applyThemeAndScale();
    // İzin yalnızca BİR KEZ istenir — kullanıcı reddederse veya
    // pencereyi kapatırsa her açılışta tekrar sormayız (localStorage
    // bayrağı). Kullanıcı Ayarlar'dan elle değiştirebilir.
    if (appSettings.ui?.os_notifications && "Notification" in window &&
        Notification.permission === "default" &&
        !localStorage.getItem("jc_notif_asked")) {
      localStorage.setItem("jc_notif_asked", "1");
      Notification.requestPermission();
    }
  } catch (e) {}
}

// ---------- canlı işlem durumu ----------
let micRec = null, micChunks = [];
let _uiBuild = null, _codeBuild = null, _updateToast = null;
async function checkVersion() {
  try {
    const v = await api("/api/version");
    if (_uiBuild === null) { _uiBuild = v.ui; _codeBuild = v.build; return; }
    const uiChanged = v.ui !== _uiBuild;
    const codeChanged = v.build !== _codeBuild;
    _uiBuild = v.ui; _codeBuild = v.build;
    if ((uiChanged || codeChanged) && !_updateToast) {
      if (uiChanged && !codeChanged) showUiToast();
      else showUpdateToast();
    }
    // Q8 — yerel sürüm/migasyon uyumluluğu (ağ yok, git tag / dosya)
    const u = await api("/api/update/check");
    if (u.schema_ok === false) {
      toast("⚠️ Veri şeması bu sürümden daha yeni — güncelleme gerekli");
    } else if (u.update_available && !_updateToast) {
      _updateToast = document.createElement("div");
      _updateToast.className = "jc-toast";
      _updateToast.innerHTML = `<b>🆕 ${escapeHtml(u.latest || "Yeni sürüm")} mevcut</b><br>
        <small>${escapeHtml(u.changelog || "")}</small>
        <div style="margin-top:8px;display:flex;gap:8px">
          <button id="upd-changelog" class="primary" style="padding:4px 12px">Yenilikler</button>
          <button id="upd-later" style="padding:4px 12px">Daha sonra</button>
        </div>`;
      $("#toast-stack").appendChild(_updateToast);
      $("#upd-changelog").onclick = () => $("#version-badge")?.click();
      $("#upd-later").onclick = () => {
        _updateToast?.remove(); _updateToast = null;
      };
    }
  } catch (e) { /* sunucu meşgul olabilir */ }
}
function showUiToast() {
  _updateToast = document.createElement("div");
  _updateToast.className = "jc-toast";
  _updateToast.innerHTML = `<b>Arayüz güncellendi</b><br>
    <small>Yeni görünüm hazır — sayfayı yenileyince gelir (sunucu çalışmaya devam eder).</small>
    <div style="margin-top:8px;display:flex;gap:8px">
      <button id="ui-reload" class="primary" style="padding:4px 12px">Şimdi yenile</button>
      <button id="ui-close" style="padding:4px 12px">Kapat</button>
    </div>`;
  $("#toast-stack").appendChild(_updateToast);
  // Otomatik yenileme YOK — kullanıcı kendisi karar verir.
  $("#ui-reload").onclick = () => location.reload();
  $("#ui-close").onclick = () => {
    _updateToast.classList.add("out");
    setTimeout(() => _updateToast?.remove(), 300);
    _updateToast = null;
  };
}
function showUpdateToast() {
  _updateToast = document.createElement("div");
  _updateToast.className = "jc-toast";
  _updateToast.innerHTML = `<b>Güncelleme hazır</b><br>
    <small>Yeni sürüm arka planda yüklendi. Uygulamak için yeniden başlatın.</small>
    <div style="margin-top:8px;display:flex;gap:8px">
      <button id="upd-apply" class="primary" style="padding:4px 12px">Yeniden başlat</button>
      <button id="upd-close" style="padding:4px 12px">Daha sonra</button>
    </div>`;
  $("#toast-stack").appendChild(_updateToast);
  $("#upd-apply").onclick = async () => {
    $("#upd-apply").textContent = "Yeniden başlatılıyor…";
    $("#upd-apply").disabled = true;
    await api("/api/system/restart", {method: "POST"});
  };
  $("#upd-close").onclick = () => {
    _updateToast.classList.add("out");
    setTimeout(() => _updateToast?.remove(), 300);
    _updateToast = null;
  };
}
// ---------- tema geçişi ----------
