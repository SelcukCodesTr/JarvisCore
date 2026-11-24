// JarvisCore web arayuzu — index.html'den bolunen modul.
// Klasik script: ust seviye let/const/fonksiyonlar dosyalar
// arasinda global kapsamda paylasilir; yukleme sirasi onemli.

const GROUP_LABELS = {
  models: "Modeller", media: "Medya", policy: "Güvenlik & Politika",
  ui: "Arayüz", system: "Sistem", paths: "Yollar", chat: "Sohbet",
  takvim: "Takvim", kosullar: "Koşullar", ekip: "Ekip",
};

async function renderAyarlar() {
  const p = $("#panel");
  const g = panelStart();
  p.innerHTML = '<div class="panel-section">Yükleniyor…</div>';
  try {
    const s = await api("/api/settings");
    appSettings = s.values;
    let html = '<input id="set-q" placeholder="Ayarda ara…" ' +
      'style="width:100%;margin-bottom:8px;font-size:13px">' +
      '<div id="set-chips" style="display:flex;gap:5px;flex-wrap:wrap;margin-bottom:10px">' +
      `<button class="set-chip set-chip-on" data-g="" style="font-size:11px;padding:2px 10px;border-radius:10px">Tümü</button>` +
      Object.keys(s.schema).map(g =>
        `<button class="set-chip" data-g="${g}" style="font-size:11px;padding:2px 10px;border-radius:10px">${GROUP_LABELS[g] || g}</button>`).join("") +
      `<button class="set-chip" data-g="history" style="font-size:11px;padding:2px 10px;border-radius:10px">Geçmiş</button>` +
      `<button class="set-chip" data-g="profiles" style="font-size:11px;padding:2px 10px;border-radius:10px">Profiller</button>` +
      '</div>' +
      '<div class="readonly-note">⚠ Finansal sistem engeli bu listede ' +
      'yoktur — değiştirilemez. Tehlikeli ayarlar anında uygulanır ve günlüğe yazılır.</div>';
    for (const [grp, specs] of Object.entries(s.schema)) {
      const vals = s.values[grp] || {};
      html += `<div class="set-group" id="setgrp-${grp}"><h4>${GROUP_LABELS[grp] || grp}</h4>`;
      for (const sp of specs) {
        const v = vals[sp.key];
        const restart = sp.restart ? ' <span class="set-badge">↻ restart</span>' : "";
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
            opts.map(o => `<option value="${o}" ${String(o) === String(v) ? "selected" : ""}>${o}</option>`).join("") +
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
            `data-g="${grp}" data-k="${sp.key}" value="${v ?? ""}" ` +
            (sp.min != null ? `min="${sp.min}" ` : "") +
            (sp.max != null ? `max="${sp.max}" ` : "") +
            (sp.type === "float" ? 'step="0.1"' : 'step="1"') + `>`;
        }
        html += `<div class="set-row${sp.type === "list" ? " list-row" : ""}">
          <div class="sl"><b>${sp.label}</b>${restart}
            ${sp.help ? `<small>${sp.help}</small>` : ""}</div>${ctrl}
          <button class="set-reset" data-g="${grp}" data-k="${sp.key}"
            data-def='${JSON.stringify(sp.default ?? "")}'
            title="Varsayılana dön">↺</button></div>`;
      }
      html += `</div>`;
    }
    // değişiklik geçmişi — günlüğeki 'settings' kayıtları
    try {
      const j = await api("/api/journal?limit=300");
      const hist = (j.entries || []).filter(e => e.kind === "settings")
        .slice(-12).reverse();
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
      </div>
      <small style="color:var(--text-dim)">Anlık görüntü bu tarayıcıda saklanır;
      yükleme tüm grupları değiştirir ve günlüğe yazılır.</small></div>`;
    if (!panelAlive(g)) return;
    p.innerHTML = html;
    applyThemeAndScale();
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
    // sekme görünümü: çip tıklayınca yalnızca o grubu göster
    let setTab = "";
    const applySetTab = () => {
      $$(".set-group").forEach(g => {
        g.style.display = (!setTab || g.id === "setgrp-" + setTab) ? "" : "none";
      });
    };
    $$("#set-chips .set-chip").forEach(b => b.onclick = () => {
      setTab = b.dataset.g;
      $$("#set-chips .set-chip").forEach(x =>
        x.classList.toggle("set-chip-on", x === b));
      applySetTab();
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
    // varsayılana dön
    p.querySelectorAll(".set-reset").forEach(b => b.onclick = async () => {
      const def = JSON.parse(b.dataset.def);
      await api(`/api/settings/${b.dataset.g}`, {
        method: "PUT", headers: {"Content-Type": "application/json"},
        body: JSON.stringify({[b.dataset.k]: def})});
      renderAyarlar();
    });
    // ayar arama: satır bazlı filtreleme
    $("#set-q").oninput = e => {
      const f = e.target.value.toLowerCase();
      $$(".set-row").forEach(row => {
        row.style.display = !f || row.textContent.toLowerCase().includes(f) ? "" : "none";
      });
      $$(".set-group").forEach(g => {
        const anyVisible = [...g.querySelectorAll(".set-row")]
          .some(r => r.style.display !== "none");
        g.style.display = anyVisible || !f ? "" : "none";
      });
      if (f) {
        // arama aktifken tüm grupları göster (sekme filtresini geçici kaldır)
        $$(".set-group").forEach(g => { g.style.display = ""; });
      } else {
        applySetTab();
      }
    };
    p.querySelectorAll("[data-g]").forEach(el => {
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
              alert("JSON hatası: " + e.message);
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
            alert("Kaydedildi.\n\n" + r.restart_notes.join("\n"));
          applyThemeAndScale();
        } else {
          alert("Reddedildi: " + JSON.stringify(r.errors || r.detail || r));
          renderAyarlar();
        }
      };
    });
  } catch (e) { if (panelAlive(g)) p.innerHTML = "Ayarlar alınamadı: " + e; }
}

function applyThemeAndScale() {
  const u = appSettings?.ui || {};
  if (u.theme) document.documentElement.dataset.theme = u.theme;
  else delete document.documentElement.dataset.theme;
  document.body.style.setProperty("--font-scale", u.font_scale || 1);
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
    if (appSettings.ui?.os_notifications && "Notification" in window &&
        Notification.permission === "default") {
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
    <small>Yeni görünüm hazır — sayfayı yenileyin.</small>
    <div style="margin-top:8px;display:flex;gap:8px">
      <button id="ui-reload" class="primary" style="padding:4px 12px">Yenile</button>
      <button id="ui-close" style="padding:4px 12px">Daha sonra</button>
    </div>`;
  $("#toast-stack").appendChild(_updateToast);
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
