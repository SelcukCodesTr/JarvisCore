// Marjio — Faz N/P/Q arayüz davranışları (klasik script, global kapsam).
// 99-init.js bu modülün init fonksiyonlarını açılışta çağırır.

// ---------- P1 — ilk çalıştırma sihirbazı ----------
let _wizStep = 0;
async function initWizard(close, always) {
  const land = $("#landing");
  const body = $("#wizard-body"), steps = $("#wizard-steps");
  if (!body || !land) return;
  const setStep = n => {
    _wizStep = n;
    steps?.querySelectorAll("i").forEach((el, i) => el.classList.toggle("on", i <= n));
  };
  const finish = async () => {
    land.classList.remove("show");
    $("#land-actions").style.display = "flex";
    try { await api("/api/first-run/done", {method: "POST"}); } catch (e) { /* yerel bayraq */ }
    localStorage.setItem("jc_land_seen", "1");
    close();
  };
  const modelStep = async () => {
    setStep(1);
    let opts = [];
    try {
      const [s, ms] = await Promise.all([api("/api/status"), api("/api/models")]);
      // S17/F2 — /api/models gerçek şeması inventory[] + size_bytes;
      // min_vram_mb diye bir alan yok, VRAM ihtiyacını boyuttan tahmin et.
      const freeMb = Number(s.resources?.vram_free_mb) || 0;
      const hwVramGb = Number(ms.hardware?.gpu?.vram_gb) || 0;
      const models = (ms.inventory || ms.models || ms.items || [])
        .filter(m => m && m.enabled !== false).slice(0, 6);
      opts = models.map(m => {
        const gb = (Number(m.size_bytes) || 0) / 1e9;
        const needGb = gb * 1.2 + 1;   // KV cache + çalışma alanı payı
        const fit = freeMb ? freeMb / 1024 >= needGb
          : hwVramGb ? hwVramGb >= needGb : false;
        return {id: m.id || m.name,
          label: `${m.name || m.id}${gb ? ` · ~${Math.round(gb)}GB` : ""}` +
            `${fit ? " · sığar" : ""}`, fit};
      }).sort((a, b) => Number(b.fit) - Number(a.fit));
    } catch (e) { /* model listesi yoksa adımı geç */ }
    body.innerHTML = `<div class="land-logo" style="font-size:30px">🧠</div>
      <div style="font-size:14px">Boş VRAM’e göre bir model önerelim</div>
      <div style="display:flex;gap:8px;flex-wrap:wrap;justify-content:center" id="wiz-models"></div>
      <button class="wizard-opt" id="wiz-skip-model">Şimdilik geç</button>`;
    const host = $("#wiz-models");
    (opts.length ? opts : [{id: "", label: "Öneri bulunamadı — Ayarlar’dan seç", fit: false}])
      .forEach(o => {
        const b = document.createElement("button");
        b.className = "wizard-opt"; b.textContent = (o.fit ? "✨ " : "") + o.label;
        b.onclick = async () => {
          if (o.id) {
            try {
              const r = await api("/api/models/active", {method: "POST",
                headers: {"Content-Type": "application/json"},
                body: JSON.stringify({model_id: o.id})});
              const err = apiErr(r);
              if (err) toast("Model seçilemedi: " + err);
            } catch (e) { toast("Model seçilemedi: " + e.message); }
          }
          profileStep();
        };
        host.appendChild(b);
      });
    $("#wiz-skip-model").onclick = profileStep;
  };
  const profileStep = () => {
    setStep(2);
    body.innerHTML = `<div class="land-logo" style="font-size:30px">👤</div>
      <div style="font-size:14px">Seni tanıyalım — adın ve rolün</div>
      <input id="wiz-name" class="wizard-opt" style="width:90%;text-align:center"
        placeholder="Adın (örn. Kullanici)" maxlength="80">
      <input id="wiz-role" class="wizard-opt" style="width:90%;text-align:center"
        placeholder="Rolün (örn. yazılımcı, öğretmen)" maxlength="120">
      <div style="font-size:12px;color:var(--text-dim)">Üslubum:</div>
      <div style="display:flex;gap:8px;flex-wrap:wrap;justify-content:center">
        <button class="wizard-opt" data-tone="samimi">🤝 Samimi</button>
        <button class="wizard-opt" data-tone="resmi">🎩 Resmi</button>
        <button class="wizard-opt" data-tone="kisa">⚡ Kısa-net</button>
        <button class="wizard-opt" data-tone="detayli">📖 Detaylı</button>
      </div>
      <button class="wizard-opt" id="wiz-prof-skip">Geç</button>`;
    let tone = "";
    body.querySelectorAll("[data-tone]").forEach(b => b.onclick = () => {
      tone = b.dataset.tone;
      body.querySelectorAll("[data-tone]").forEach(x =>
        x.style.borderColor = x === b ? "var(--accent)" : "");
    });
    const go = () => {
      const name = ($("#wiz-name")?.value || "").trim();
      const role = ($("#wiz-role")?.value || "").trim();
      api("/api/onboarding/profile", {method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({name, role, tone})}).catch(() => {});
      taskStep();
    };
    $("#wiz-prof-skip") && ($("#wiz-prof-skip").onclick = taskStep);
    const nameEl = $("#wiz-name");
    if (nameEl) nameEl.addEventListener("keydown", e => {
      if (e.key === "Enter") go();
    });
    // Enter ile de ilerle — role alanında Enter submit etsin
    const roleEl = $("#wiz-role");
    if (roleEl) roleEl.addEventListener("keydown", e => {
      if (e.key === "Enter") go();
    });
    // Devam butonu: tone seçimlerinden biri de doğrudan devam eder
    body.querySelectorAll("[data-tone]").forEach(b => {
      const orig = b.onclick;
      b.onclick = () => { orig(); setTimeout(go, 350); };
    });
    // İsimsiz hızlı geçiş için body'ye tıklanabilir alan yok;
    // kullanıcı Enter'a basar ya da tone seçer. Ayrıca skip var.
    const hint = document.createElement("div");
    hint.style.cssText = "font-size:11px;color:var(--text-dim)";
    hint.textContent = "Enter veya üslup seçimiyle devam";
    body.appendChild(hint);
    setTimeout(() => nameEl && nameEl.focus(), 50);
  };
  const taskStep = () => {
    setStep(2);
    body.innerHTML = `<div class="land-logo" style="font-size:30px">🚀</div>
      <div style="font-size:14px">İlk görevini seç</div>
      <div style="display:flex;gap:8px;flex-wrap:wrap;justify-content:center">
        <button class="wizard-opt" data-task="Bugün ne yapalım?">📅 Günün özeti</button>
        <button class="wizard-opt" data-task="Bana kısa bir Python betiği yaz.">💻 Kod yaz</button>
        <button class="wizard-opt" data-task="Yarın sabah 09:00 için hatırlatıcı kur.">⏰ Hatırlatıcı</button>
      </div>`;
    body.querySelectorAll("[data-task]").forEach(b => b.onclick = () => {
      $("#input").value = b.dataset.task; finish(); $("#input").focus();
    });
  };
  $("#wiz-mic-yes").onclick = async () => {
    try {
      const s = await navigator.mediaDevices.getUserMedia({audio: true});
      s.getTracks().forEach(t => t.stop());
      localStorage.setItem("jc_mic_ok", "1");
    } catch (e) { toast("Mikrofon izni verilmedi — daha sonra Ayarlar’dan açabilirsin."); }
    modelStep();
  };
  $("#wiz-mic-no").onclick = modelStep;
  // Mikrofon izni daha önce verildiyse izin adımını atla —
  // sihirbaz yeniden açılsa bile tarayıcı sormaz (2.3.1).
  if (localStorage.getItem("jc_mic_ok") === "1") modelStep();
}

// ---------- P3 + N4 — boş durumlar ve ilk görev chip'leri ----------
function starterChips(host, items, autoSend) {
  if (!host) return;
  host.innerHTML = "";
  const wrap = document.createElement("div");
  wrap.className = "msg-sugg";
  items.forEach(([label, text]) => {
    const b = document.createElement("button");
    b.className = "sugg-chip"; b.textContent = label;
    b.onclick = () => {
      $("#input").value = text;
      if (autoSend && typeof send === "function") send();
      else $("#input").focus();
    };
    wrap.appendChild(b);
  });
  host.appendChild(wrap);
}
function renderEmptyStates() {
  const firstMsg = messages?.querySelector(".msg");
  if (!firstMsg && typeof activeConvId !== "undefined" && !activeConvId) {
    const host = document.createElement("div");
    host.className = "empty-state";
    host.innerHTML = `<h4>Ne yapmak istersin?</h4>
      <p>Birkaç öneriyle başlayabilirsin.</p>`;
    const chips = document.createElement("div");
    host.appendChild(chips); messages?.appendChild(host);
    starterChips(chips, [
      ["📅 Günün özeti", "Bugün ne yapalım?"],
      ["💻 Kod yaz", "Bana kısa bir Python betiği yaz."],
      ["⏰ Hatırlatıcı kur", "Yarın sabah 09:00 için hatırlatıcı kur."],
    ], false);
  }
}

// N4 — panel boşsa "ilk yapılacak 3 şey" kartı (tek tık aksiyon)
function injectEmptyState(sec) {
  const p = $("#panel");
  if (!p || p.querySelector(".empty-state")) return;
  const text = p.textContent || "";
  const plans = {
    medya: ["İlk görselini üret", "İlk sesini kaydet", "Medya durumunu gör"],
    gunluk: ["Bugün ne yapalım?", "Son işleri göster", "Yedek al"],
    projeler: ["Yeni proje aç", "Proje klasörü seç", "Görev ekle"],
  };
  if (!plans[sec]) return;
  const emptyMarkers = ["İş yok", "Kuyruk boş", "Henüz proje yok",
                        "Kayıt yok", "proje yok", "görüntü yok"];
  if (!emptyMarkers.some(m => text.includes(m))) {
    // panelde içerik var — yine de öneri isteyebilir; yalnızca çok kısa
    // metinli panellere ekle
    if (text.trim().length > 220) return;
  }
  const card = document.createElement("div");
  card.className = "empty-state";
  card.innerHTML = `<h4>İlk yapılacak 3 şey</h4><p>${escapeHtml(sec)} paneline başla</p>`;
  const acts = document.createElement("div");
  acts.className = "empty-acts";
  const cmds = {
    "İlk görselini üret": "Bana bir görsel üret: yıldızlı gece manzarası",
    "İlk sesini kaydet": "Sesli komut modunu aç",
    "Medya durumunu gör": "/durum",
    "Bugün ne yapalım?": "Bugün ne yapalım?",
    "Son işleri göster": "/gunluk",
    "Yedek al": "/yedekle",
    "Yeni proje aç": "/proje",
    "Proje klasörü seç": "/durum",
    "Görev ekle": "Bu projeye bir görev ekle",
  };
  plans[sec].forEach(label => {
    const b = document.createElement("button");
    b.textContent = label;
    b.onclick = () => {
      // S25/F11 — "tek tık" gerçekten tek tık: doldur + gönder.
      const t = cmds[label] || label;
      closePanel(); openSection("chat");
      $("#input").value = t;
      $("#input").focus();
      if (typeof send === "function") send();
    };
    acts.appendChild(b);
  });
  card.appendChild(acts);
  p.appendChild(card);
}

// ---------- N5 — seçili metin + mesaj aksiyonları ----------
let _selectedCtx = null;
function attachMessageActions(el, index) {
  if (!el || el.querySelector(".msg-actions")) return;
  const bar = document.createElement("div");
  bar.className = "msg-actions";
  [["özetle", "özetle"], ["kısalt", "kısalt"],
   ["açıkla", "açıkla"], ["kodla", "kodla"]].forEach(([label, verb]) => {
    const b = document.createElement("button");
    b.textContent = label;
    b.onclick = () => {
      const full = el.dataset.full || el.querySelector(".msg-text")?.textContent || "";
      const sel = window.getSelection()?.toString() || "";
      const src = sel && full.includes(sel) ? sel : full;
      // aidx tıklama anında okunur — renderMsgEl addMsg'den sonra basar
      _selectedCtx = {text: src.slice(0, 2000),
        index: el.dataset.aidx !== undefined
          ? +el.dataset.aidx : index};
      $("#composer-ctx")?.classList.add("on");
      $("#composer-ctx").textContent = "📌 " + src.slice(0, 60);
      const q = $("#input");
      q.value = `${verb} şunu: `;
      q.focus();
    };
    bar.appendChild(b);
  });
  el.appendChild(bar);
}
function clearComposerCtx() {
  _selectedCtx = null;
  $("#composer-ctx")?.classList.remove("on");
}

// ---------- N6 — sesli mod görsel durum makinesi ----------
function setVoiceState(state) {
  const box = $("#voice-status"), txt = $("#voice-status-text");
  if (!box) return;
  if (!state) { box.classList.remove("on"); return; }
  box.classList.add("on");
  const map = {
    listening: "🎙️ dinliyorum…",
    transcribing: "📝 yazıya dökülüyor…",
    answering: "🤖 cevaplanıyor…",
    idle: "💤 sessizlik",
  };
  txt.textContent = map[state] || state;
  box.classList.toggle("silence", state === "idle");
}

// ---------- Q1/Q2 — sürüm rozeti + sürüm notları ----------
async function initVersionBadge() {
  const b = $("#version-badge");
  if (!b) return;
  try {
    const v = await api("/api/version");
    b.textContent = "v" + v.version;
    b.title = `Sürüm ${v.version}\nBuild ${v.build}\nUI ${v.ui}\n(tıkla: yenilikler)`;
    b.onclick = async () => {
      let md = "";
      try {
        // Sürüm notu dosyası minor bazlı (docs/releases/vX.Y.md) —
        // önce kendi minor'u, yoksa v2.0'a düş.
        const minor = "v" + String(v.version).split(".").slice(0, 2).join(".");
        for (const tag of [minor, "v2.0"]) {
          const r = await fetch(`/api/releases/${tag}`);
          if (r.ok) { md = await r.text(); break; }
        }
      } catch (e) { /* dosya yok */ }
      const host = $("#messages");
      if (!host || !md) return;
      const card = document.createElement("div");
      card.className = "release-card";
      card.innerHTML = `<b>🆕 v${escapeHtml(v.version)} yenilikleri</b>` +
        `<pre style="white-space:pre-wrap;max-height:260px;overflow:auto">` +
        escapeHtml(md.slice(0, 4000)) + `</pre>`;
      host.appendChild(card);
      if (stickBottom) host.scrollTop = host.scrollHeight;
      try { await api("/api/releases/seen", {method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({version: v.version})}); } catch (e) { /* yoksay */ }
    };
  } catch (e) { /* sürüm bilgisi alınamadı */ }
  // S4 — "bir kez göster" artık sunucu bayrağıyla da garanti;
  // localStorage yalnızca çevrimdışı/ilk yanıt öncesi fallback.
  try {
    const ver = String(v.version || "");
    let serverSeen = false;
    try {
      const sr = await api("/api/releases/seen");
      serverSeen = !!sr.seen && (!sr.version || sr.version === ver);
    } catch (e) { /* sunucu bayrağı yok — localStorage'a düş */ }
    const localKey = "jc_seen_release_" + ver;
    const legacy = localStorage.getItem("jc_seen_release");
    if (!serverSeen && !localStorage.getItem(localKey) && !legacy) {
      localStorage.setItem(localKey, "1");
      b.click();
    } else if (!serverSeen) {
      // Eski cihaz bayrağı varsa sunucuya da yaz ki diğer
      // tarayıcılar tekrar görmesin.
      api("/api/releases/seen", {method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({version: ver})}).catch(() => {});
    }
  } catch (e) { /* yoksay */ }
}

// ---------- Q6 — kısayol overlay'i ----------
const SHORTCUT_GROUPS = [
  ["Genel", [["Ctrl+K", "Komut paleti"], ["?", "Bu yardım"],
             ["Esc", "Açık paneli kapat"], ["Ctrl+.", "Çalışan işi durdur"]]],
  ["Paneller", [["Alt+1..9", "Panel değiştir"], ["Ctrl+1..9", "Proje değiştir"],
                ["Ctrl+F", "Sohbet içi ara"]]],
  ["Sohbet", [["Enter", "Gönder"], ["Shift+Enter", "Satır sonu"],
              ["Tab", "Tamamla / öneri"], ["↑", "Son mesajı düzenle"]]],
  ["Ses", [["🎤", "Sesli komut"], ["🔁", "Sürekli sesli sohbet"]]],
];
function openShortcuts() {
  const ov = $("#shortcut-ov"), host = $("#shortcut-list");
  if (!ov || !host) return;
  if (!host.childElementCount) {
    host.innerHTML = SHORTCUT_GROUPS.map(([g, rows]) =>
      `<div class="shortcut-group"><h4>${escapeHtml(g)}</h4>` +
      rows.map(([k, d]) => `<div class="shortcut-row"><span>${escapeHtml(d)}</span>` +
        `<kbd>${escapeHtml(k)}</kbd></div>`).join("") + `</div>`).join("");
  }
  ov.classList.add("open");
}
function closeShortcuts() { $("#shortcut-ov")?.classList.remove("open"); }
function initShortcuts() {
  $("#shortcut-x")?.addEventListener("click", closeShortcuts);
  $("#shortcut-ov")?.addEventListener("click", e => {
    if (e.target.id === "shortcut-ov") closeShortcuts();
  });
}

// ---------- Q4 — panel/rail düzeni (localStorage) ----------
const RAIL_KEY = "jc_rail_order", RAIL_HIDE = "jc_rail_hidden";
// Alt+1..9 ipuçları — rail butonlarının title'ına sıra numarasını
// ekler; rail sürüklendiğinde harita değişir, tooltip güncel kalır.
function refreshRailHints() {
  const rail = $("#rail");
  if (!rail) return;
  [...rail.querySelectorAll(".rail-btn[data-sec]")].forEach((b, i) => {
    const base = b.dataset.tip || (b.dataset.tip = b.title || "");
    b.title = base + (i < 9 ? ` · Alt+${i + 1}` : "");
  });
}

function initRailLayout() {
  const rail = $("#rail");
  if (!rail) return;
  const order = JSON.parse(localStorage.getItem(RAIL_KEY) || "[]");
  const hidden = new Set(JSON.parse(localStorage.getItem(RAIL_HIDE) || "[]"));
  const btns = [...rail.querySelectorAll(".rail-btn[data-sec]")];
  order.forEach(sec => {
    const b = btns.find(x => x.dataset.sec === sec);
    if (b) rail.insertBefore(b, rail.querySelector(".rail-spacer"));
  });
  btns.forEach(b => {
    b.draggable = true;
    b.classList.toggle("hidden", hidden.has(b.dataset.sec));
    b.addEventListener("dragstart", () => b.classList.add("dragging"));
    b.addEventListener("dragend", () => {
      b.classList.remove("dragging");
      const cur = [...rail.querySelectorAll(".rail-btn[data-sec]")]
        .map(x => x.dataset.sec);
      localStorage.setItem(RAIL_KEY, JSON.stringify(cur));
      refreshRailHints();
    });
    b.addEventListener("dragover", e => { e.preventDefault(); b.classList.add("drop-target"); });
    b.addEventListener("dragleave", () => b.classList.remove("drop-target"));
    b.addEventListener("drop", e => {
      e.preventDefault(); b.classList.remove("drop-target");
      const src = rail.querySelector(".dragging");
      if (src && src !== b) b.parentNode.insertBefore(src, b);
    });
    b.addEventListener("contextmenu", e => {
      e.preventDefault();
      if (hidden.has(b.dataset.sec)) { hidden.delete(b.dataset.sec); b.classList.remove("hidden"); }
      else { hidden.add(b.dataset.sec); b.classList.add("hidden"); }
      localStorage.setItem(RAIL_HIDE, JSON.stringify([...hidden]));
      toast(hidden.has(b.dataset.sec) ? "Bölüm gizlendi" : "Bölüm geri getirildi");
    });
  });
}

// ---------- Q3 — tema stüdyosu (canlı önizleme) ----------
function applyThemePreset(name, density, font) {
  document.documentElement.dataset.theme = name;
  document.body.classList.toggle("density-compact", density === "kompakt");
  document.body.dataset.font = font || "system";
  document.body.style.fontFamily = font === "mono"
    ? 'ui-monospace, "Cascadia Code", Consolas, monospace' : "";
}

// ---------- P6 — birleşik brifing kartı ----------
function _updBriefStamp() {
  const ts = +(localStorage.getItem("jc_brief_updated") || 0);
  if (!ts) return;
  const txt = new Date(ts).toLocaleTimeString("tr-TR",
    {hour: "2-digit", minute: "2-digit"});
  const h4 = document.querySelector("#brief-card-host .brief-card h4");
  if (!h4) return;
  let s = h4.querySelector(".brief-upd");
  if (!s) {
    s = document.createElement("small");
    s.className = "brief-upd";
    s.style.cssText = "color:var(--text-dim);font-weight:400";
    const sp = h4.querySelector("span");
    h4.insertBefore(document.createTextNode(" "), sp);
    h4.insertBefore(s, sp);
  }
  s.textContent = `· güncellendi ${txt}`;
}

function _bindBriefCells(grid) {
  if (!grid) return;
  grid.querySelectorAll('.brief-cell[data-act="pending"]')
    .forEach(c => { c.onclick = e => { e.stopPropagation(); showPendingPanel(); }; });
}

// Onay bekleyenleri listeleyen kayan panel — brifingdeki ⏳ hücresi
// ve gerektiğinde başka çağıranlar için ortak görünüm.
async function showPendingPanel() {
  let p;
  try { p = await api("/api/pending"); } catch (e) { return; }
  if (!p.count) { toast("Onay bekleyen işlem yok"); return; }
  const old = $("#pending-panel");
  if (old) old.remove();
  const panel = document.createElement("div");
  panel.id = "pending-panel";
  panel.style.cssText = "position:fixed;top:64px;right:16px;width:360px;" +
    "max-height:72vh;overflow:auto;z-index:9999;font-size:12px;" +
    "background:var(--bg-panel);border:1px solid var(--accent);" +
    "border-radius:10px;padding:12px 14px;box-shadow:0 10px 34px rgba(0,0,0,.45)";
  const esc = s => escapeHtml(String(s ?? ""));
  const item = it => {
    const row = document.createElement("div");
    row.style.cssText = "border-top:1px solid var(--border);padding:8px 0";
    row.innerHTML =
      `<div style="font-weight:600">${esc(it.desc || it.tool || "işlem")}</div>` +
      `<div style="color:var(--text-dim);font-size:11px;margin-top:2px">` +
      `${esc(it.reason || "")}${it.risk ? " · risk: " + esc(it.risk) : ""}` +
      `${it.rule ? " · " + esc(it.rule) : ""}</div>` +
      `<div style="display:flex;gap:6px;margin-top:6px">` +
      `<button class="pp-ok" style="flex:1">✓ Onayla</button>` +
      `<button class="pp-no" style="flex:1">✕ Reddet</button></div>`;
    row.querySelector(".pp-ok").onclick = async () => {
      const r = await api(`/api/pending/${it.idx}/approve`, {method: "POST"});
      toast("Onaylandı"); row.remove(); refreshPendingPanelCount();
    };
    row.querySelector(".pp-no").onclick = async () => {
      const r = await api(`/api/pending/${it.idx}/reject`, {method: "POST"});
      toast("Reddedildi"); row.remove(); refreshPendingPanelCount();
    };
    return row;
  };
  const head = document.createElement("div");
  head.style.cssText = "display:flex;justify-content:space-between;align-items:center;margin-bottom:4px";
  head.innerHTML = `<b>⏳ ${p.count} onay bekliyor</b>`;
  const x = document.createElement("button");
  x.textContent = "✕"; x.style.cssText = "background:none;border:none;color:var(--text-dim);cursor:pointer;font-size:14px";
  x.onclick = () => panel.remove();
  head.appendChild(x);
  panel.appendChild(head);
  (p.pending || []).forEach(it => panel.appendChild(item(it)));
  const all = document.createElement("div");
  all.style.cssText = "display:flex;gap:8px;margin-top:10px;border-top:1px solid var(--border);padding-top:8px";
  const okAll = document.createElement("button");
  okAll.className = "btn-primary"; okAll.style.flex = "1";
  okAll.textContent = "Tümünü onayla";
  okAll.onclick = async () => {
    const r = await api("/api/approve", {method: "POST"});
    toast(r.reply || "Onaylandı"); panel.remove(); renderBriefCard(true);
  };
  const noAll = document.createElement("button");
  noAll.style.flex = "1"; noAll.textContent = "Tümünü reddet";
  noAll.onclick = async () => {
    const r = await api("/api/reject", {method: "POST"});
    toast(r.reply || "Reddedildi"); panel.remove(); renderBriefCard(true);
  };
  all.append(okAll, noAll);
  panel.appendChild(all);
  document.body.appendChild(panel);
}

async function refreshPendingPanelCount() {
  // panel hâlâ açıksa içeriğini tazele
  if ($("#pending-panel")) showPendingPanel();
  renderBriefCard(true);
}
let _briefTimer = null;
async function renderBriefCard(force) {
  const host = $("#brief-card-host");
  if (!host) return;
  // 10 dk'da bir tazele — eski hâli günde bir render edip tüm gün
  // bayat veri gösteriyordu ("anlık işlemleri görmüyor" şikâyeti).
  const ts = +(localStorage.getItem("jc_brief_ts") || 0);
  if (!force && Date.now() - ts < 10 * 60 * 1000) return;
  try {
    const [brief, pro] = await Promise.all([api("/api/brief"), api("/api/proactive")]);
    const items = pro.items || [];
    const weather = items.find(i => /hava/i.test(i.text || ""));
    const reminders = items.filter(i => /hatırlat|bugün|program/i.test(i.text || ""));
    const pending = items.filter(i => i.action === "pending");
    const cells = [
      ["🌤️ Hava", weather?.text || "—"],
      ["📅 Bugün", reminders.slice(0, 3).map(i => i.text).join(" · ") || "Program yok"],
      ["⏳ Onay", pending.length ? `${pending.length} bekleyen` : "Yok", "pending"],
      ["📰 Son 24 saat", (brief.reply || brief.summary || "—").slice(0, 160)],
    ];
    const collapsed = localStorage.getItem("jc_brief_collapsed") === "1";
    const html = cells.map(([k, v, act]) =>
      `<div class="brief-cell"${act === "pending" ? ' data-act="pending" style="cursor:pointer" title="Onay bekleyenleri göster"' : ""}>` +
      `<b>${escapeHtml(k)}</b>${escapeHtml(v || "—")}</div>`
    ).join("");
    // Kart varsa sadece hücreleri tazele — başlık/katlama durumunu bozma
    const grid = $("#brief-grid");
    if (grid && host.querySelector(".brief-card")) {
      grid.innerHTML = html;
      localStorage.setItem("jc_brief_ts", String(Date.now()));
      localStorage.setItem("jc_brief_updated", String(Date.now()));
      _bindBriefCells(grid);
      _updBriefStamp();
      // handler'ı her tazelemede yeniden bağla — DOM yeniden kurulmuş
      // olabilir, eski onclick sessizce ölmüş olabilir.
      const rb = $("#brief-refresh");
      if (rb && !rb.dataset.bound) {
        rb.dataset.bound = "1";
        rb.onclick = e => {
          e.stopPropagation();
          rb.textContent = "…";
          renderBriefCard(true).finally(() => { rb.textContent = "↻"; });
        };
      }
      return;
    }
    const updTs = +(localStorage.getItem("jc_brief_updated") || 0);
    const updTxt = updTs
      ? new Date(updTs).toLocaleTimeString("tr-TR",
          {hour: "2-digit", minute: "2-digit"}) : "";
    host.innerHTML = `<div class="brief-card"><h4 style="display:flex;justify-content:space-between;align-items:center;cursor:pointer" id="brief-toggle">` +
      `☀️ Günlük brifing` +
      (updTxt ? ` <small class="brief-upd" style="color:var(--text-dim);font-weight:400">· güncellendi ${updTxt}</small>` : "") +
      ` <span style="display:flex;gap:8px;align-items:center">` +
      `<button id="brief-refresh" title="Brifingi yenile" ` +
      `style="background:none;border:none;color:var(--text-dim);font-size:13px;cursor:pointer;padding:0 2px">↻</button>` +
      `<span id="brief-chev" style="color:var(--text-dim);font-size:11px">${collapsed ? "▸" : "▾"}</span></span></h4>` +
      `<div class="brief-grid" id="brief-grid" style="${collapsed ? "display:none" : ""}">${html}</div></div>`;
    _bindBriefCells($("#brief-grid"));
    $("#brief-toggle").onclick = () => {
      const g = $("#brief-grid");
      const nowCollapsed = g.style.display === "none";
      g.style.display = nowCollapsed ? "" : "none";
      $("#brief-chev").textContent = nowCollapsed ? "▾" : "▸";
      localStorage.setItem("jc_brief_collapsed", nowCollapsed ? "0" : "1");
    };
    const rb = $("#brief-refresh");
    rb.onclick = e => {
      e.stopPropagation();
      rb.textContent = "…";
      renderBriefCard(true)
        .then(() => toast("☀️ Brifing güncellendi"))
        .catch(() => toast("⚠ Brifing alınamadı"))
        .finally(() => { rb.textContent = "↻"; });
    };
    localStorage.setItem("jc_brief_ts", String(Date.now()));
    localStorage.setItem("jc_brief_updated", String(Date.now()));
    localStorage.setItem("jc_brief_day", new Date().toDateString());
    _updBriefStamp();
    if (!_briefTimer) {
      _briefTimer = setInterval(() => renderBriefCard(true), 10 * 60 * 1000);
    }
  } catch (e) { /* brifing yoksa kart gösterilmez */ }
}

// ---------- N7 — palet eylemleri ----------
function uxPaletteActions() {
  return [
    {title: "⏰ Hatırlatıcı kur", hint: "görev", run: () => {
      openSection("bildirimler");
      setTimeout(() => $("#nr-text")?.focus(), 80);
    }},
    {title: "💾 Yedek al", hint: "yedekleme", run: async () => {
      try { const r = await api("/api/backup", {method: "POST"});
        toast("Yedek alındı: " + (r.file || r.path || "tamam")); }
      catch (e) { toast("Yedek alınamadı"); }
    }},
    {title: "⌨️ Kısayollar", hint: "kısayol", run: openShortcuts},
    {title: "🆕 Yenilikler", hint: "sürüm", run: () => $("#version-badge")?.click()},
    {title: "🧠 Rail'i kullanıma göre sırala", hint: "nav", run: () => {
      // jc_sec_usage sayacına göre en çok açılan bölümler üste;
      // jc_rail_order'a yazılır → sürükle-bırak düzeni de korunur.
      let usage = {};
      try { usage = JSON.parse(localStorage.getItem("jc_sec_usage") || "{}"); }
      catch (_) {}
      const rail = $("#rail");
      if (!rail) return;
      const btns = [...rail.querySelectorAll(".rail-btn[data-sec]")];
      btns.sort((a, b) =>
        (usage[b.dataset.sec] || 0) - (usage[a.dataset.sec] || 0));
      btns.forEach(b =>
        rail.insertBefore(b, rail.querySelector(".rail-spacer")));
      localStorage.setItem("jc_rail_order",
        JSON.stringify(btns.map(b => b.dataset.sec)));
      refreshRailHints();
      toast("🧠 Rail kullanım sıklığına göre sıralandı");
    }},
  ];
}

// ---------- P5 — yedekleme hatırlatıcısı ----------
async function renderBackupReminder() {
  const host = $("#brief-card-host");
  if (!host) return;
  try {
    const s = await api("/api/first-run");
    if (!s.need_backup_reminder) return;
    if (localStorage.getItem("jc_backup_reminder_day") === new Date().toDateString()) return;
    api("/api/first-run/backup/suggested", {method: "POST"}).catch(() => {});
    const card = document.createElement("div");
    card.className = "brief-card";
    card.innerHTML = `<b>💾 Verini yedekle</b><div style="margin:6px 0;font-size:12px;color:var(--text-dim)">İlk gün ` +
      `data/ klasörünün bir yedeğini almanı öneririm.</div>`;
    const row = document.createElement("div");
    row.className = "empty-acts"; row.style.justifyContent = "flex-start";
    const now = document.createElement("button");
    now.textContent = "Şimdi yedek al";
    now.onclick = async () => {
      try { await api("/api/backup", {method: "POST"}); toast("💾 Yedek alındı"); }
      catch (e) { toast("Yedekleme başarısız"); }
      card.remove();
    };
    const later = document.createElement("button");
    later.textContent = "Sonra";
    later.onclick = () => {
      api("/api/first-run/backup/dismissed", {method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({interval_days: 30})}).catch(() => {});
      card.remove();
    };
    row.append(now, later); card.appendChild(row);
    host.appendChild(card);
    localStorage.setItem("jc_backup_reminder_day", new Date().toDateString());
  } catch (e) { /* sunucu yoksa kart gösterilmez */ }
}

function initUX() {
  initShortcuts();
  initVersionBadge();
  initRailLayout();
  refreshRailHints();
  renderBriefCard();
  renderBackupReminder();
  $("#stream-stop")?.addEventListener("click", async () => {
    if (!activeStream) return;
    if (activeStream.stream_id) {
      try { await api("/api/chat/stop", {method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({stream_id: activeStream.stream_id})}); }
      catch (e) { /* yoksay */ }
    }
    activeStream.abort.abort();
    toast("⏹ İş durduruldu");
  });
}
