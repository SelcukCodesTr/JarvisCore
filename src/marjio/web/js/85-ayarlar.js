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

// ---------- OAuth hesap bağlama (tarayıcı onay akışı) ----------
let _oauthProviders = [];
let _oauthPollTimer = null;

async function _oauthLoad() {
  try {
    const d = await api("/api/oauth/providers");
    _oauthProviders = d.providers || [];
    return d;
  } catch (e) { _oauthProviders = []; return null; }
}

function _oauthCardHtml(p) {
  const acc = p.connected || null;
  const who = acc ? (acc.display_name || acc.email || acc.username ||
    acc.account_id || "Bağlı") : "";
  const badge = acc
    ? `<span class="conn-badge ok">● ${escapeHtml(who)}</span>`
    : `<span class="conn-badge dim">○ Bağlı değil</span>`;
  const scopes = (p.scope_tr || []).map(s =>
    `<li>${escapeHtml(s)}</li>`).join("");
  const guide = (p.guide || []).map(g =>
    `<li>${escapeHtml(g)}</li>`).join("");
  let btns;
  if (acc) {
    btns = `<button class="oauth-refresh" data-p="${p.id}" title="Token yenile" style="font-size:10.5px">🔄</button>` +
      `<button class="oauth-disc" data-p="${p.id}" style="font-size:10.5px">Kaldır</button>`;
  } else if (p.app_ready) {
    btns = `<button class="oauth-start btn-primary" data-p="${p.id}" style="font-size:10.5px">Hesap bağla</button>`;
  } else {
    btns = `<button class="oauth-appcfg" data-p="${p.id}" style="font-size:10.5px">🔑 App kimliği gerekli</button>`;
  }
  return `<div class="conn-card oauth-card" data-p="${escapeHtml(p.id)}">
    <div class="conn-head">
      <span class="conn-ico">${p.icon || "🔗"}</span>
      <div style="flex:1;min-width:0">
        <b style="font-size:12.5px">${escapeHtml(p.name)}</b>${badge}
        <div style="font-size:11px;color:var(--text-dim)">${escapeHtml(p.desc || "")}</div>
      </div>
      <span style="display:flex;gap:5px;flex-shrink:0;flex-wrap:wrap;justify-content:flex-end">${btns}</span>
    </div>
    ${acc ? "" : `<details class="oauth-consent" style="margin:4px 0">
      <summary style="font-size:11px;color:var(--text-dim);cursor:pointer">Kapsam ve yasal hakların</summary>
      <div style="font-size:11.5px;margin:4px 0">
        <b>Erişim kapsamı:</b>
        <ul style="margin:2px 0 6px 18px">${scopes}</ul>
        <div style="color:var(--text-dim);font-size:11px;line-height:1.5">
        Marjio bu yetkileri yalnızca senin hesabın adına işlem yapmak için kullanır;
        verilerin üçüncü taraflarla paylaşılmaz. Token'ların bu bilgisayarda DPAPI ile
        şifrelenerek saklanır, hiçbir yere gönderilmez. Ayarlar'dan istediğin an
        kaldırabilirsin — token'lar anında silinir. Verilerinin kopyasını veya
        silinmesini sağlayıcının kendi hesap ayarlarından (KVKK/GDPR hakların)
        talep edebilirsin.</div>
        <label style="display:flex;gap:6px;align-items:center;margin-top:6px;font-size:11.5px;cursor:pointer">
          <input type="checkbox" class="oauth-okcb"> Okudum, onaylıyorum</label>
      </div></details>`}
    <div class="oauth-appform" style="display:none;margin:4px 0;padding:6px;border:1px dashed var(--border,#444);border-radius:6px">
      <div style="font-size:11px;color:var(--text-dim);margin-bottom:4px">OAuth uygulaması kimliği — sağlayıcının geliştirici konsolundan bir kez alınır:</div>
      <ol style="font-size:11px;margin:0 0 6px 18px;color:var(--text-dim)">${guide}</ol>
      <div class="set-row"><div class="sl"><b style="font-size:11.5px">Client ID *</b></div>
        <input class="oauth-cid" type="text" placeholder="client_id" autocomplete="off" style="flex:1;min-width:170px;font-size:12px"></div>
      <div class="set-row"><div class="sl"><b style="font-size:11.5px">Client Secret</b></div>
        <input class="oauth-csec" type="password" placeholder="client_secret (varsa)" autocomplete="off" style="flex:1;min-width:170px;font-size:12px"></div>
      <button class="oauth-appsave btn-primary" data-p="${escapeHtml(p.id)}" style="font-size:10.5px;margin-top:4px">Kaydet</button>
    </div>
    <div class="oauth-wait" style="font-size:11.5px;margin:4px 0"></div>
  </div>`;
}

function _oauthCardsHtml() {
  return _oauthProviders.map(_oauthCardHtml).join("");
}

function _oauthPollUntilConnected(pid, tries) {
  clearTimeout(_oauthPollTimer);
  tries = tries || 0;
  if (tries > 90) return;  // ~6 dk
  _oauthPollTimer = setTimeout(async () => {
    const d = await _oauthLoad();
    const p = (d && (d.providers || []) || _oauthProviders)
      .find(x => x.id === pid);
    if (p && p.connected) {
      renderAyarlar();
      toast("✅ " + pid + " bağlandı");
      return;
    }
    _oauthPollUntilConnected(pid, tries + 1);
  }, 4000);
}

function _oauthDeviceWait(pid, r) {
  const card = document.querySelector(`.oauth-card[data-p="${pid}"]`);
  if (!card) return;
  let w = card.querySelector(".oauth-wait");
  if (!w) {
    w = document.createElement("div");
    w.className = "oauth-wait";
    const head = card.querySelector(".conn-head");
    if (head) head.after(w);
  }
  w.innerHTML = `Cihaz kodu: <b style="font-size:15px;letter-spacing:1px">${escapeHtml(r.user_code || "")}</b> — ` +
    `<a href="${escapeHtml(r.verify_url || "#")}" target="_blank" rel="noopener">doğrulama sayfası</a> ` +
    `sayfasında giriş yapıp bu kodu gir. <span class="oauth-wait-st">bekleniyor…</span>`;
  const iv = Math.max(3, r.interval || 5) * 1000;
  setTimeout(() => _oauthDevicePoll(pid, r, w, iv), iv);
}

async function _oauthDevicePoll(pid, r, w, iv) {
  const pr = await api(`/api/oauth/${pid}/poll?state=${encodeURIComponent(r.state || "")}`,
    {method: "POST"});
  if (pr.status === "connected") {
    renderAyarlar();
    toast("✅ Bağlandı: " + (pr.account || pid));
    return;
  }
  if (pr.status === "pending") {
    setTimeout(() => _oauthDevicePoll(pid, r, w, iv), iv);
    return;
  }
  const st = w.querySelector(".oauth-wait-st");
  const msg = pr.status === "denied" ? "erişim reddedildi"
    : pr.status === "expired" ? "süre doldu — yeniden başlat"
    : "hata: " + (pr.detail || pr.status);
  if (st) st.textContent = msg;
  toast("OAuth: " + msg);
}

async function _oauthStart(pid, root) {
  const card = (root || document).querySelector(`.oauth-card[data-p="${pid}"]`);
  const okBox = card && card.querySelector(".oauth-okcb");
  if (okBox && !okBox.checked) {
    const d = card.querySelector("details.oauth-consent");
    if (d) d.open = true;
    toast("Önce kapsam ve yasal metni okuyup onay kutusunu işaretle");
    return;
  }
  const wait = card && card.querySelector(".oauth-wait");
  if (wait) wait.innerHTML = "Başlatılıyor…";
  const r = await api(`/api/oauth/${pid}/start`, {method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify({open_browser: true})});
  const err = apiErr(r);
  if (err) {
    if (wait) wait.innerHTML = "❌ " + escapeHtml(err);
    toast("Hata: " + err);
    return;
  }
  if (r.status === "connected") {
    // gh CLI gibi anında bağlanan akışlar — tarayıcı adımı yok
    if (wait) wait.innerHTML = "✅ Bağlandı: " +
      escapeHtml(r.account || pid);
    toast("✅ " + (r.account || pid) + " bağlandı");
    renderAyarlar();
    return;
  }
  if (r.user_code) {
    _oauthDeviceWait(pid, r);
  } else if (r.auth_url) {
    if (wait) {
      wait.innerHTML = "Tarayıcıda sağlayıcının giriş/onay sayfası açıldı — " +
        "girişi tamamlayınca bu kart otomatik güncellenir. " +
        `<a href="${escapeHtml(r.auth_url)}" target="_blank" rel="noopener">Sayfa açılmazsa tıkla</a>`;
    }
    _oauthPollUntilConnected(pid);
  }
}

function _oauthBind(root) {
  root.querySelectorAll(".oauth-start").forEach(b =>
    b.onclick = () => _oauthStart(b.dataset.p, root));
  root.querySelectorAll(".oauth-disc").forEach(b => b.onclick = async () => {
    if (!await uiConfirm("Bu hesap bağlantısı kaldırılsın mı? " +
      "Erişim token'ları anında silinir.", {danger: true})) return;
    await api(`/api/oauth/${b.dataset.p}`, {method: "DELETE"});
    renderAyarlar();
  });
  root.querySelectorAll(".oauth-refresh").forEach(b => b.onclick = async () => {
    b.disabled = true;
    const r = await api(`/api/oauth/${b.dataset.p}/refresh`, {method: "POST"});
    const e = apiErr(r);
    toast(e ? "❌ " + e : "✅ Token yenilendi");
    b.disabled = false;
  });
  root.querySelectorAll(".oauth-appcfg").forEach(b => b.onclick = () => {
    const card = b.closest(".oauth-card");
    const f = card && card.querySelector(".oauth-appform");
    if (f) f.style.display = f.style.display === "none" ? "" : "none";
  });
  root.querySelectorAll(".oauth-appsave").forEach(b => b.onclick = async () => {
    const card = b.closest(".oauth-card");
    const pid = card && card.dataset.p;
    const cid = card.querySelector(".oauth-cid").value.trim();
    const csec = card.querySelector(".oauth-csec").value.trim();
    if (!cid) { toast("Client ID gerekli"); return; }
    const r = await api(`/api/oauth/apps/${pid}`, {method: "PUT",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({client_id: cid, client_secret: csec})});
    const e = apiErr(r);
    if (e) { toast("❌ " + e); return; }
    toast("✅ App kimliği kaydedildi — 'Hesap bağla' artık aktif");
    renderAyarlar();
  });
}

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
    // TTS sesi listesi — media.tts_voice şemada serbest str (optionsuz);
    // kurulu .onnx sesleri buradan select olarak çizilir.
    const _mediaSt = await api("/api/media/status").catch(() => null);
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
        if (grp === "media" && sp.key === "tts_voice") {
          // Kurulu piper sesleri — optionsuz serbest str ayarı;
          // kayıtlı değer listede yoksa (örn. ses silinmiş) korunur.
          const voices = (_mediaSt?.tts?.voices) || [];
          const opts = voices.map(String);
          if (v != null && v !== "" && !opts.includes(String(v)))
            opts.push(String(v));
          if (!opts.length) opts.push(String(v ?? ""));
          ctrl = `<select data-g="media" data-k="tts_voice">` +
            opts.map(o => `<option value="${escapeHtml(o)}" ` +
              `${String(o) === String(v ?? "") ? "selected" : ""}>` +
              `${escapeHtml(o)}</option>`).join("") + `</select>`;
        } else if (sp.type === "bool") {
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
      // + kişilik sihirbazı konteyneri (render sonrası doldurulur)
      if (grp === "persona") {
        html += `<div class="persona-preview" id="persona-preview"></div>` +
          `<div id="persona-wiz"></div>`;
      }
      // Arayüz araçları — tema kartları, yazı boyutu kaydırıcısı,
      // görünüm sıfırlama, tema paketleri (render sonrası doldurulur)
      if (grp === "ui") {
        html += `<div id="ui-tools"></div>`;
      }
      html += `</div></div>`;
    }
    // WhatsApp köprüsü kartı — durum + QR + köprü kontrolleri
    // (şema-driven grubun üstüne değil, ayrı kart olarak)
    html += `<div class="set-group" id="setgrp-whatsapp-card"><h4>WhatsApp Köprüsü</h4>` +
      `<div id="wa-card" style="font-size:12px;color:var(--text-dim)">Yükleniyor…</div></div>`;
    // hesap bağlantıları — OAuth (tarayıcı onayı) + manuel servisler
    try {
      const cn = await api("/api/connections");
      const od = await _oauthLoad();
      const legalTxt = od && od.consent
        ? String(od.consent).replace("{scopes}",
            (_oauthProviders || []).flatMap(p => p.scope_tr || [])
              .map(s => "• " + s).join("\n"))
        : "";
      html += `<div class="set-group" id="setgrp-connections"><h4>🔗 Hesap Bağla</h4>` +
        `<div class="readonly-note">OAuth ile bağlan — tarayıcıda sağlayıcının kendi ` +
        `giriş/onay sayfası açılır; şifren Marjio'ya gelmez, yalnızca onayladığın ` +
        `kapsam yetkilendirilir. Token'lar DPAPI ile şifreli saklanır ` +
        `(<code>data/</code>), hiçbir yere gönderilmez.</div>` +
        `<div id="oauth-cards">${_oauthCardsHtml()}</div>` +
        (legalTxt ? `<details id="oauth-legal" style="margin:6px 0"><summary style="font-size:11px;color:var(--text-dim);cursor:pointer">Yasal metin — kapsam, veri ve hakların (KVKK/GDPR)</summary>` +
          `<div style="white-space:pre-wrap;font-size:11px;color:var(--text-dim);margin:4px 0;line-height:1.5">${escapeHtml(legalTxt)}</div></details>` : "") +
        `<div style="font-size:11.5px;color:var(--text-dim);margin:10px 0 2px">Manuel bağlantılar — API anahtarı / uygulama şifresi (OAuth varken gerek yok):</div>`;
      for (const s of cn.services || []) {
        if (s.oauth) continue;  // OAuth kartında yönetiliyor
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
    // Ekip rolleri canlı doğrulama — backend _run_team geçersiz
    // JSON/eksik alanları sessizce atlayıp varsayılan rollere düşer;
    // kullanıcı bunu satırda görsün (yazarken de doğrular).
    const rolesTa = p.querySelector(
      '[data-g="ekip"][data-k="roles"]');
    if (rolesTa) {
      const warn = document.createElement("small");
      warn.style.cssText =
        "color:var(--text-dim);display:block;font-size:10.5px";
      rolesTa.closest(".set-row")?.querySelector(".sl")
        ?.appendChild(warn);
      const _roleOk = r =>
        (r && typeof r === "object" && !Array.isArray(r) &&
         String(r.ad || "").trim() && String(r.yonerge || "").trim()) ||
        (typeof r === "string" &&
         (() => { const i = r.indexOf("|");
                  return i > 0 && r.slice(0, i).trim() &&
                         r.slice(i + 1).trim(); })());
      const check = () => {
        const raw = rolesTa.value.trim();
        if (!raw || raw === "[]") {
          warn.style.color = "var(--text-dim)";
          warn.textContent = "Boş — varsayılan Mimar/Uygulayıcı/" +
            "Eleştirmen rolleri kullanılır.";
          return;
        }
        let arr;
        try { arr = JSON.parse(raw); }
        catch (e) {
          warn.style.color = "var(--danger)";
          warn.textContent = "⚠ Geçersiz JSON — /ekip varsayılan " +
            "rollere düşer: " + e.message;
          return;
        }
        if (!Array.isArray(arr)) {
          warn.style.color = "var(--danger)";
          warn.textContent = "⚠ Dizi (liste) bekleniyor — " +
            "varsayılan rollere düşer.";
          return;
        }
        const bad = arr.filter(r => !_roleOk(r)).length;
        warn.style.color = bad ? "var(--accent-warm)"
                               : "var(--ok, #9ece6a)";
        warn.textContent = bad
          ? `⚠ ${bad} rol eksik/bozuk (ad+yonerge ya da "ad|yonerge" ` +
            `gerekli) — o roller atlanır, kalan ${arr.length - bad} ` +
            `rol kullanılır.`
          : `${arr.length} özel rol — /ekip ve /tartisma bunları ` +
            `kullanır.`;
      };
      rolesTa.addEventListener("input", check);
      check();
    }
    // Takvim özel günleri canlı doğrulama — backend _custom_entries
    // geçersiz kayıtları sessizce atlar; kullanıcı bunu satırda görsün.
    // Kabul: {"ad":"...","tarih":"MM-DD"|"YYYY-MM-DD"} (. da olur).
    const daysTa = p.querySelector(
      '[data-g="takvim"][data-k="custom_days"]');
    if (daysTa) {
      const warn = document.createElement("small");
      warn.style.cssText =
        "color:var(--text-dim);display:block;font-size:10.5px";
      daysTa.closest(".set-row")?.querySelector(".sl")
        ?.appendChild(warn);
      const _tarihOk = t => {
        const parts = String(t || "").trim()
          .replace(/\./g, "-").split("-").map(Number);
        if (parts.length < 2 || parts.length > 3 ||
            parts.some(n => !Number.isFinite(n))) return false;
        const [m, d] = parts.length === 3 ? [parts[1], parts[2]]
                                          : parts;
        return m >= 1 && m <= 12 && d >= 1 && d <= 31;
      };
      const _dayOk = r =>
        (r && typeof r === "object" && !Array.isArray(r) &&
         String(r.ad || "").trim() && _tarihOk(r.tarih));
      const check = () => {
        const raw = daysTa.value.trim();
        if (!raw || raw === "[]") {
          warn.style.color = "var(--text-dim)";
          warn.textContent = "Boş — özel gün tanımlı değil; " +
            "hatırlatmada 'ozel:<ad>' kullanılamaz.";
          return;
        }
        let arr;
        try { arr = JSON.parse(raw); }
        catch (e) {
          warn.style.color = "var(--danger)";
          warn.textContent = "⚠ Geçersiz JSON — özel günler " +
            "yüklenmez: " + e.message;
          return;
        }
        if (!Array.isArray(arr)) {
          warn.style.color = "var(--danger)";
          warn.textContent = "⚠ Dizi (liste) bekleniyor — " +
            "özel günler yüklenmez.";
          return;
        }
        const bad = arr.filter(r => !_dayOk(r)).length;
        warn.style.color = bad ? "var(--accent-warm)"
                               : "var(--ok, #9ece6a)";
        warn.textContent = bad
          ? `⚠ ${bad} gün atlanır (ad + MM-DD/YYYY-MM-DD gerekli ` +
            `— backend geçersizleri sessizce atlar), kalan ` +
            `${arr.length - bad} gün kullanılır.`
          : `${arr.length} özel gün — hatırlatmada 'ozel:<ad>' ` +
            `olarak kullanılır.`;
      };
      daysTa.addEventListener("input", check);
      check();
      // Hızlı-ekle formu — JSON elle yazmadan gün ekler; textarea'ya
      // yazıp change tetikleyerek normal kayıt akışı çalışır.
      const form = document.createElement("div");
      form.style.cssText = "display:flex;gap:6px;margin-top:6px;" +
        "flex-wrap:wrap";
      form.innerHTML =
        `<input class="cd-ad" placeholder="Ad — örn. Yıldönümü" ` +
        `style="flex:1;min-width:110px;font-size:11px">` +
        `<input class="cd-tarih" placeholder="MM-DD veya YYYY-MM-DD" ` +
        `style="width:140px;font-size:11px">` +
        `<button type="button" class="cd-add" ` +
        `style="font-size:11px">＋ Ekle</button>`;
      daysTa.insertAdjacentElement("afterend", form);
      form.querySelector(".cd-add").onclick = () => {
        const ad = form.querySelector(".cd-ad").value.trim();
        const tarih = form.querySelector(".cd-tarih").value.trim();
        if (!ad || !_tarihOk(tarih)) {
          warn.style.color = "var(--danger)";
          warn.textContent = "⚠ Ad ve geçerli tarih gerekli " +
            "(MM-DD veya YYYY-MM-DD).";
          return;
        }
        let arr;
        try { arr = JSON.parse(daysTa.value.trim() || "[]"); }
        catch (_) {
          warn.style.color = "var(--danger)";
          warn.textContent = "⚠ Önce listedeki JSON'u düzelt.";
          return;
        }
        if (!Array.isArray(arr)) {
          warn.style.color = "var(--danger)";
          warn.textContent = "⚠ Liste (dizi) bekleniyor.";
          return;
        }
        if (arr.some(r => r && typeof r === "object" &&
            String(r.ad || "").trim().toLowerCase() ===
            ad.toLowerCase())) {
          warn.style.color = "var(--accent-warm)";
          warn.textContent = `⚠ "${ad}" zaten listede.`;
          return;
        }
        arr.push({ad, tarih});
        daysTa.value = JSON.stringify(arr, null, 1);
        daysTa.dispatchEvent(new Event("change"));
        form.querySelector(".cd-ad").value = "";
        form.querySelector(".cd-tarih").value = "";
        check();
      };
    }
    // n_gpu_layers notu — auto_offload açıkken (varsayılan) bu ayar
    // plan_model tarafından ezilir; kullanıcı nerede olduğunu görsün.
    const _nglRow = p.querySelector(
      '[data-g="models"][data-k="n_gpu_layers"]')?.closest(".set-row");
    if (_nglRow && appSettings?.models?.auto_offload) {
      const _sm = document.createElement("small");
      _sm.style.cssText = "color:var(--text-dim);display:block";
      _sm.textContent = "auto_offload açıkken plan_model karar " +
        "verir — bu ayar yalnızca 'Akıllı katman dağıtımı' " +
        "kapalıyken geçerli";
      _nglRow.querySelector(".sl")?.appendChild(_sm);
    }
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
          // Elle görünüm değişikliği erişilebilirlik ön ayarını
          // "kullanılmış" sayar — işaret dürüst kalsın diye kapanır.
          if (g === "ui" && APPEAR_KEYS.has(k)) markPresetDirty();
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
    // ---------- Arayüz & Kişilik araçları ----------
    const ui = appSettings?.ui || {};
    // 5) Erişilebilirlik ön ayarı — paket seçimi tek PUT ile tüm
    // görünüm anahtarlarını ayarlar; elle yapılan sonradan
    // değişiklikler ön ayarı "kullanılmış" sayıp kapatır.
    const APPEAR_KEYS = new Set(["theme", "accent_color", "density",
                                 "font_family", "font_scale"]);
    const PRESETS = {
      "kapalı": {},
      "büyük yazı": {font_scale: 1.2, density: "rahat"},
      "yüksek kontrast": {theme: "light", font_scale: 1.1,
                          density: "kompakt", accent_color: ""},
      "sakin": {font_scale: 0.95, density: "kompakt"},
    };
    const presetEl = p.querySelector(
      '[data-g="ui"][data-k="accessibility_preset"]');
    const markPresetDirty = () => {
      const cur = (appSettings.ui || {}).accessibility_preset;
      if (!cur || cur === "kapalı") return;
      if (presetEl) presetEl.value = "kapalı";
      if (appSettings.ui) appSettings.ui.accessibility_preset = "kapalı";
      api("/api/settings/ui", {method: "PUT",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({accessibility_preset: "kapalı"})});
    };
    if (presetEl) presetEl.onchange = async () => {
      const name = presetEl.value;
      const body = {accessibility_preset: name,
                    ...(PRESETS[name] || {})};
      const r = await api("/api/settings/ui", {method: "PUT",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify(body)});
      const err = apiErr(r);
      if (err) { toast("Ön ayar uygulanamadı: " + err); return; }
      if (body.theme) window._themeManual = true;
      Object.assign(appSettings.ui || (appSettings.ui = {}), body);
      toast(name === "kapalı" ? "Ön ayar kapatıldı"
                             : "✓ Ön ayar uygulandı: " + name);
      renderAyarlar();
    };
    // 1) Tema kartları — 5 palet, tek tık uygula
    const THEMES = [
      {id: "dark",    name: "Gece",    bg: "#0d1117", panel: "#161b22",
       accent: "#6ea8fe"},
      {id: "light",   name: "Gün",     bg: "#f4f6f9", panel: "#ffffff",
       accent: "#3b6fd4"},
      {id: "morlak",  name: "Morlak",  bg: "#120d1c", panel: "#1b1430",
       accent: "#b07cff"},
      {id: "okyanus", name: "Okyanus", bg: "#07131c", panel: "#0d2130",
       accent: "#38bdf8"},
      {id: "sepya",   name: "Sepya",   bg: "#1b1610", panel: "#251e15",
       accent: "#d2a56a"},
    ];
    const tools = p.querySelector("#ui-tools");
    if (tools) {
      tools.innerHTML =
        `<div class="readonly-note" style="margin:2px 0 6px">` +
        `Görünüm araçları — tema kartları, yazı boyutu kaydırıcısı, ` +
        `erişilebilirlik ön ayarı (yukarıdaki select) ve tema ` +
        `paketleri.</div>` +
        `<div class="theme-cards">` + THEMES.map(t => `
          <button class="theme-card${ui.theme === t.id ? " on" : ""}"
            data-t="${t.id}" title="${t.name} teması">
            <span class="tc-swatch">
              <i style="background:${t.bg}"></i>
              <i style="background:${t.panel}"></i>
              <i style="background:${t.accent}"></i>
            </span>
            <span class="tc-name">${t.name}</span>
          </button>`).join("") + `</div>` +
        `<div class="fs-slider-row"><span>Yazı boyutu</span>` +
        `<input type="range" id="fs-range" min="85" max="130" step="5" ` +
        `value="${Math.round((Number(ui.font_scale) || 1) * 100)}">` +
        `<span class="fs-val" id="fs-val">` +
        `${Math.round((Number(ui.font_scale) || 1) * 100)}%</span>` +
        `<button id="ui-reset-view" style="font-size:10.5px" ` +
        `title="Tema, vurgu rengi, yoğunluk, yazı tipi/boyutu, ` +
        `erişilebilirlik ön ayarı ve gece temasını varsayılana döndürür">` +
        `↺ görünümü sıfırla</button></div>` +
        `<div class="pack-row"><span style="color:var(--text-dim)">` +
        `Tema paketleri</span><span id="pack-list"></span>` +
        `<button id="pack-save" style="font-size:10.5px" ` +
        `title="Mevcut görünümü isimli paket olarak sakla">＋ kaydet</button>` +
        `<button id="pack-exp" style="font-size:10.5px" ` +
        `title="Paketleri JSON olarak indir">⬇</button>` +
        `<button id="pack-imp" style="font-size:10.5px" ` +
        `title="Paket JSON'u yükle">⬆</button>` +
        `<input type="file" id="pack-imp-file" accept=".json" ` +
        `style="display:none"></div>`;
      // tema kartı tıklama — accent_color korunur (özel vurgu ezebilir)
      tools.querySelectorAll(".theme-card").forEach(b => b.onclick = async () => {
        const t = b.dataset.t;
        if (ui.theme === t) return;
        const r = await api("/api/settings/ui", {method: "PUT",
          headers: {"Content-Type": "application/json"},
          body: JSON.stringify({theme: t})});
        const err = apiErr(r);
        if (err) { toast("Tema uygulanamadı: " + err); return; }
        window._themeManual = true;   // bu oturumda auto_theme'i ez
        if (appSettings.ui) appSettings.ui.theme = t;
        applyThemeAndScale();
        tools.querySelectorAll(".theme-card").forEach(x =>
          x.classList.toggle("on", x === b));
        markPresetDirty();
        toast("✓ Tema: " + (THEMES.find(x => x.id === t) || {}).name);
      });
      // 2) font_scale kaydırıcısı — input'ta canlı zoom, change'de
      // tek seferlik kayıt. Şema satırındaki number input gizlenir
      // (satır arama/filtreleme için yerinde kalır).
      const fsRow = p.querySelector(
        '[data-g="ui"][data-k="font_scale"]')?.closest(".set-row");
      const fsRange = tools.querySelector("#fs-range");
      const fsVal = tools.querySelector("#fs-val");
      if (fsRow && fsRange) {
        const oldInp = fsRow.querySelector(
          'input[data-g="ui"][data-k="font_scale"]');
        if (oldInp) oldInp.style.display = "none";
        fsRange.addEventListener("input", () => {
          const v = Number(fsRange.value) / 100;
          fsVal.textContent = fsRange.value + "%";
          if (appSettings.ui) appSettings.ui.font_scale = v;
          applyThemeAndScale();
          markPresetDirty();
        });
        fsRange.addEventListener("change", async () => {
          const v = +(Number(fsRange.value) / 100).toFixed(2);
          const r = await api("/api/settings/ui", {method: "PUT",
            headers: {"Content-Type": "application/json"},
            body: JSON.stringify({font_scale: v})});
          const err = apiErr(r);
          if (err) { toast("Yazı boyutu reddedildi: " + err); return; }
          if (appSettings.ui) appSettings.ui.font_scale = v;
          toast("✓ Yazı boyutu kaydedildi");
        });
      }
      // 4) Görünüm sıfırlama — yalnızca görünüm anahtarları
      tools.querySelector("#ui-reset-view").onclick = async () => {
        if (!await uiConfirm(
          "Görünüm ayarları (tema, vurgu rengi, yoğunluk, yazı tipi, " +
          "yazı boyutu, erişilebilirlik ön ayarı, gece teması) " +
          "varsayılana dönsün mü?", {danger: true})) return;
        const defs = {theme: "dark", accent_color: "", density: "rahat",
                      font_family: "system", font_scale: 1.0,
                      accessibility_preset: "kapalı", auto_theme: "kapalı"};
        const r = await api("/api/settings/ui", {method: "PUT",
          headers: {"Content-Type": "application/json"},
          body: JSON.stringify(defs)});
        const err = apiErr(r);
        if (err) { toast("Sıfırlanamadı: " + err); return; }
        renderAyarlar();
      };
      // 9) Tema paketleri — localStorage; tema+vurgu+yoğunluk+tip+boyut
      const packs = () => JSON.parse(
        localStorage.getItem("jc_theme_packs") || "{}");
      const savePacks = pks =>
        localStorage.setItem("jc_theme_packs", JSON.stringify(pks));
      const packKeys = ["theme", "accent_color", "density",
                        "font_family", "font_scale"];
      const drawPacks = () => {
        const box = tools.querySelector("#pack-list");
        const pks = packs();
        const names = Object.keys(pks);
        const cur = JSON.stringify(Object.fromEntries(packKeys.map(
          k => [k, (appSettings.ui || {})[k] ?? null])));
        box.innerHTML = names.length ? names.map(n =>
          `<button class="pack-chip${JSON.stringify(pks[n]) === cur ? " on" : ""}" ` +
          `data-p="${escapeHtml(n)}" title="Uygula — sağ tık: sil">` +
          `${escapeHtml(n)}</button>`).join("")
          : '<span style="color:var(--text-dim);font-size:10.5px">paket yok</span>';
        box.querySelectorAll(".pack-chip").forEach(b => {
          b.onclick = async () => {
            const pk = packs()[b.dataset.p];
            if (!pk) return;
            const r = await api("/api/settings/ui", {method: "PUT",
              headers: {"Content-Type": "application/json"},
              body: JSON.stringify(pk)});
            const err = apiErr(r);
            if (err) { toast("Paket uygulanamadı: " + err); return; }
            Object.assign(appSettings.ui || (appSettings.ui = {}), pk);
            markPresetDirty();
            toast("🎨 Paket uygulandı: " + b.dataset.p);
            renderAyarlar();
          };
          b.oncontextmenu = e => {
            e.preventDefault();
            const all = packs(); delete all[b.dataset.p];
            savePacks(all); drawPacks();
          };
        });
      };
      drawPacks();
      tools.querySelector("#pack-save").onclick = async () => {
        const name = (prompt("Paket adı:", "benim-temam") || "").trim();
        if (!name) return;
        const all = packs();
        all[name] = Object.fromEntries(packKeys.map(
          k => [k, (appSettings.ui || {})[k] ?? null]));
        savePacks(all); drawPacks();
        toast("🎨 Tema paketi kaydedildi: " + name);
      };
      tools.querySelector("#pack-exp").onclick = () => {
        const blob = new Blob([JSON.stringify(packs(), null, 2)],
                              {type: "application/json"});
        const a = document.createElement("a");
        a.href = URL.createObjectURL(blob);
        a.download = "marjio-tema-paketleri.json";
        a.click();
        URL.revokeObjectURL(a.href);
      };
      tools.querySelector("#pack-imp").onclick = () =>
        tools.querySelector("#pack-imp-file").click();
      tools.querySelector("#pack-imp-file").onchange = async e => {
        const f = e.target.files[0]; e.target.value = "";
        if (!f) return;
        try {
          const inc = JSON.parse(await f.text());
          if (!inc || typeof inc !== "object") throw new Error("geçersiz");
          const all = packs(); Object.assign(all, inc); savePacks(all);
          drawPacks(); toast("🎨 Paketler içe aktarıldı");
        } catch (err) { toast("İçe aktarma hatası: " + err); }
      };
    }
    // 7+3) Persona — kişilik sihirbazı butonu + sesli önizleme +
    // çelişki uyarısı refreshPersonaPreview içinde kurulur
    // (her persona input'ta yeniden render edilir).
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
    // OAuth hesap bağlama — başlat / cihaz-kodu / kaldır / yenile / app kimliği
    _oauthBind(p);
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
            const wu = st.webhook_url || "";
            h += `<div class="kv"><span>Webhook URL</span>` +
              `<b style="font-size:10.5px;word-break:break-all">` +
              `<code>${escapeHtml(wu)}</code> ` +
              `<button class="wa-copy" data-u="${escapeHtml(wu)}" ` +
              `style="font-size:10px">kopyala</button></b></div>` +
              `<div style="font-size:11px;color:var(--text-dim);margin-top:4px">` +
              `Resmi API: Meta dashboard → WhatsApp → Configuration'da ` +
              `bu adresi gir + verify token'ı eşleştir.</div>`;
          }
          if (st.enabled) {
            h += `<div style="margin-top:8px;display:flex;gap:6px;` +
              `flex-wrap:wrap;align-items:center">` +
              `<input id="wa-test-to" placeholder="905xxxxxxxxx" ` +
              `style="width:120px;font-size:11px">` +
              `<input id="wa-test-text" value="Marjio test ✅" ` +
              `style="flex:1;min-width:110px;font-size:11px">` +
              `<button id="wa-test-go" style="font-size:11px">` +
              `✉ Gönder</button>` +
              `<span id="wa-test-res" style="font-size:11px"></span>` +
              `</div>`;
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
          el.querySelectorAll(".wa-copy").forEach(b => b.onclick = () => {
            navigator.clipboard?.writeText(b.dataset.u)
              .then(() => toast("Webhook URL kopyalandı"))
              .catch(() => toast("Kopyalanamadı"));
          });
          const tgo = el.querySelector("#wa-test-go");
          if (tgo) tgo.onclick = async () => {
            const to = (el.querySelector("#wa-test-to")?.value || "")
              .trim();
            const text = (el.querySelector("#wa-test-text")?.value || "")
              .trim();
            const rs = el.querySelector("#wa-test-res");
            if (!to) { toast("Numara gir"); return; }
            tgo.disabled = true;
            if (rs) rs.textContent = "…";
            try {
              const r = await api("/api/whatsapp/test", {method: "POST",
                headers: {"Content-Type": "application/json"},
                body: JSON.stringify({to, text})});
              const err = apiErr(r);
              if (rs) {
                rs.textContent = err ? "❌ " + err : "✅ İletildi";
                rs.style.color = err ? "var(--danger,#f7768e)"
                                     : "var(--ok,#9ece6a)";
              }
            } catch (e) {
              if (rs) rs.textContent = "❌ " + e;
            }
            tgo.disabled = false;
          };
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
    // TTS sesi: piper sesleri render başında (_mediaSt) select'e
    // işlendi — burada tekrar listeleme gerekmiyor.
  } catch (e) { if (panelAlive(g)) p.innerHTML = "Ayarlar alınamadı: " + e; }
}

// Persona grubundaki select'in güncel (kaydedilmemiş) değerini okur.
function personaVal(k) {
  const el = document.querySelector(`#setgrp-persona [data-k="${k}"]`);
  return el ? String(el.value ?? "") : "";
}

// Kişilik sihirbazının ruh-modu önerisi — persona tonlarından
// chat.personality (kuru/normal/espri/resmi/ruh) için tutarlı eşleşme.
function suggestPersonality(hitap, emoji, uzunluk, ton) {
  if (emoji === "çok" && (uzunluk === "kısa" || ton === "neşeli" ||
                          ton === "kısa")) return "espri";
  if (emoji === "az" && uzunluk === "detaylı") return "kuru";
  if (hitap === "siz" && emoji === "az") return "resmi";
  return "normal";
}

// Persona ayarlarından örnek yanıt metni üretir — hem önizleme
// balonu hem TTS için ortak kaynak (spoken emoji'siz sürüm).
function personaSample() {
  const hitap = personaVal("hitap") === "siz" ? "siz" : "sen";
  const emoji = personaVal("emoji") || "orta";
  const uzunluk = personaVal("uzunluk") || "dengeli";
  const ton = personaVal("ses_tonu") || "ciddi";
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
  return {hitap, emoji, uzunluk, ton,
          bubble: opening + body + " " + mood + marks,
          spoken: opening + body + " " + mood,
          meta: `${hitap} hitap · ${emoji} emoji · ${uzunluk} ` +
                `uzunluk · ${ton} ton`};
}

// Persona ↔ ruh modu çelişki kontrolü — ikisi de "kişilik" yüzeyi;
// zıt kombinasyonlar kullanıcıyı yanıltır. 'ruh' modu tam kişilik
// istediği için çelişki sayılmaz.
function personaConflicts(s) {
  const pers = (appSettings?.chat || {}).personality || "normal";
  if (pers === "ruh") return [];
  const out = [];
  if (pers === "resmi" && s.emoji === "çok")
    out.push("ruh modu 'resmi' ama emoji 'çok' — biri 'az/orta' " +
             "ya da modu 'normal'e çek");
  if (pers === "espri" && s.ton === "ciddi")
    out.push("ruh modu 'espri' ama ses tonu 'ciddi' — tonu " +
             "'neşeli' ya da modu 'normal' düşünebilirsin");
  if (pers === "kuru" && s.emoji === "çok")
    out.push("ruh modu 'kuru' (ince mizah) ama emoji 'çok' — " +
             "emoji'yi 'az/orta'ya çek");
  if (pers === "resmi" && s.ton === "neşeli")
    out.push("ruh modu 'resmi' ama ses tonu 'neşeli' — tonu " +
             "'ciddi' ya da modu 'normal' düşünebilirsin");
  return out;
}

// S5 — persona ton ayarları için örnek yanıt önizlemesi + sesli
// dinleme + çelişki uyarısı.
function refreshPersonaPreview() {
  const host = document.getElementById("persona-preview");
  if (!host) return;
  const s = personaSample();
  const warns = personaConflicts(s);
  host.innerHTML = `<div class="pv-label">Önizleme</div>` +
    `<div class="pv-bubble">${escapeHtml(s.bubble)}</div>` +
    `<div class="pv-meta">${escapeHtml(s.meta)}</div>` +
    warns.map(w => `<div class="pv-warn">⚠ ${escapeHtml(w)}</div>`).join("") +
    `<div class="pv-actions">` +
    `<button class="pv-speak" style="font-size:11px" ` +
    `title="Örnek metni seslendir — ses, Medya grubundaki TTS ` +
    `persona/stil ayarlarından gelir">🔊 dinle</button>` +
    `<button class="pv-wiz" style="font-size:11px" ` +
    `title="3 soruda tutarlı kişilik seti + ruh modu önerisi">` +
    `🎭 kişilik sihirbazı</button>` +
    `<span style="font-size:10px;color:var(--text-dim)">ses: ` +
    `Medya › TTS ayarları</span></div>`;
  host.querySelector(".pv-speak")?.addEventListener("click", e => {
    speakText(e.currentTarget, s.spoken);
  });
  host.querySelector(".pv-wiz")?.addEventListener("click",
    renderPersonaWizard);
}

// Kişilik sihirbazı — persona grubunun 3 ton ayarını tek akışta
// toplar; tutarlı set + chat.personality önerisi uygular.
function renderPersonaWizard() {
  const wizHost = document.getElementById("persona-wiz");
  if (!wizHost) return;
  const cur = {hitap: personaVal("hitap") || "sen",
               emoji: personaVal("emoji") || "orta",
               uzunluk: personaVal("uzunluk") || "dengeli"};
  const QUESTIONS = [
    ["hitap", "Sana nasıl hitap edeyim?",
     [["sen", "sen"], ["siz", "siz"]]],
    ["emoji", "Emoji kullanımı?",
     [["az", "az"], ["orta", "orta"], ["çok", "çok"]]],
    ["uzunluk", "Cevap uzunluğu?",
     [["kısa", "kısa"], ["dengeli", "dengeli"], ["detaylı", "detaylı"]]]];
  wizHost.innerHTML =
    `<div class="readonly-note" style="margin:6px 0 4px">` +
    `Kişilik sihirbazı — 3 hızlı seçim, tutarlı bir set uygular ` +
    `ve uygun ruh modunu önerir.</div>` +
    QUESTIONS.map(([k, q, opts]) =>
      `<div class="wiz-row"><span class="wiz-q">${q}</span>` +
      opts.map(([v, lbl]) =>
        `<button class="wiz-opt${cur[k] === v ? " on" : ""}" ` +
        `data-wk="${k}" data-wv="${v}">${lbl}</button>`).join("") +
      `</div>`).join("") +
    `<div class="wiz-row"><span class="wiz-q"></span>` +
    `<span id="wiz-sug" style="font-size:11px;color:var(--text-dim)"></span>` +
    `<button id="wiz-apply" class="btn-primary" ` +
    `style="font-size:11px;margin-left:auto">Uygula</button>` +
    `<button id="wiz-cancel" style="font-size:11px">Vazgeç</button></div>`;
  const get = k => wizHost.querySelector(
    `.wiz-opt.on[data-wk="${k}"]`)?.dataset.wv || cur[k];
  const sug = () => {
    const ton = personaVal("ses_tonu") || "ciddi";
    const per = suggestPersonality(get("hitap"), get("emoji"),
                                    get("uzunluk"), ton);
    const el = wizHost.querySelector("#wiz-sug");
    if (el) el.textContent =
      `önerilen ruh modu: ${per}` +
      (per === (appSettings?.chat?.personality || "normal")
        ? " (zaten seçili)" : " — uygulanacak");
  };
  wizHost.querySelectorAll(".wiz-opt").forEach(b =>
    b.onclick = () => {
      wizHost.querySelectorAll(
        `.wiz-opt[data-wk="${b.dataset.wk}"]`).forEach(x =>
        x.classList.toggle("on", x === b));
      sug();
    });
  sug();
  wizHost.querySelector("#wiz-cancel").onclick = () => {
    wizHost.innerHTML = "";
  };
  wizHost.querySelector("#wiz-apply").onclick = async () => {
    const body = {hitap: get("hitap"), emoji: get("emoji"),
                  uzunluk: get("uzunluk")};
    const ton = personaVal("ses_tonu") || "ciddi";
    const per = suggestPersonality(body.hitap, body.emoji,
                                    body.uzunluk, ton);
    const r1 = await api("/api/settings/persona", {method: "PUT",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify(body)});
    const err1 = apiErr(r1);
    if (err1) { toast("Persona uygulanamadı: " + err1); return; }
    const r2 = await api("/api/settings/chat", {method: "PUT",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({personality: per})});
    const err2 = apiErr(r2);
    Object.assign(appSettings.persona || (appSettings.persona = {}),
                  body);
    if (appSettings.chat) appSettings.chat.personality = per;
    wizHost.innerHTML = "";
    toast(err2 ? `Persona kaydedildi; ruh modu reddedildi: ${err2}`
               : `✓ Kişilik uygulandı — ruh modu: ${per}`);
    renderAyarlar();
  };
}

function applyThemeAndScale() {
  const u = appSettings?.ui || {};
  // Gece teması — 20:00–07:00 arası auto_theme seçiliyse o tema
  // uygulanır; u.theme (gündüz teması) hiç ezilmez, gece bitince
  // kendiliğinden geri döner. Tema geçişi her iki yönde de çalışır.
  let theme = u.theme;
  const at = u.auto_theme;
  // Elle tema seçimi (toggle/kart) bu oturumda gece temasını ezer —
  // aksi halde 20:00-07:00 arası her tıklama dark'a zorlanır ve
  // değişiklik "çalışmıyor" gibi görünür. Bayrak oturumla sınırlı;
  // yeniden başlatmada auto_theme yeniden devreye girer.
  if (at && at !== "kapalı" && !window._themeManual) {
    const h = new Date().getHours();
    if (h >= 20 || h < 7) theme = at;
  }
  if (theme) document.documentElement.dataset.theme = theme;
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
