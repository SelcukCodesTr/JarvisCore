// Marjio web arayuzu — index.html'den bolunen modul.
// Klasik script: ust seviye let/const/fonksiyonlar dosyalar
// arasinda global kapsamda paylasilir; yukleme sirasi onemli.

// kind → ikon/renk (öğrenilen kayıt rozetleri)
const _PF_KIND = {
  ad: ["👤", "#8ab4f8"], rol: ["💼", "#8ab4f8"],
  fact: ["🧠", "#a8d8a8"], tercih: ["⭐", "#e8c07a"],
  duzeltme: ["✏️", "#e0a050"], not: ["📝", "#a8d8a8"],
  tool_used: ["🔧", "#9aa0a6"], difficulty: ["⚠️", "#e0a050"],
  url: ["🔗", "#9aa0a6"], default: ["•", "#9aa0a6"]};

async function renderProfil() {
  if (activeSec !== "profil") return;   // geç kalan render paneli ezmesin
  const p = $("#panel");
  const g = panelStart();
  p.innerHTML = '<div class="panel-section">Yükleniyor…</div>';
  try {
    const [d, pr, ch, ups] = await Promise.all([
      api("/api/persona"),
      api("/api/procedures").catch(() => ({items: []})),
      api("/api/character").catch(() => null),
      api("/api/userprofile").catch(() => null)]);
    if (!panelAlive(g)) return;
    const j = d.marjio || {};
    const up = j.uptime_seconds != null
      ? (j.uptime_seconds > 3600
          ? `${Math.floor(j.uptime_seconds / 3600)}sa ${Math.floor(j.uptime_seconds % 3600 / 60)}dk`
          : `${Math.floor(j.uptime_seconds / 60)}dk`)
      : "?";
    const first = (j.first_activity_ts || j.born_ts)
      ? new Date((j.first_activity_ts || j.born_ts) * 1000)
          .toLocaleDateString("tr-TR") : "?";
    const t = j.tests || {};
    const fmtDur = ts => ts ? new Date(ts * 1000).toLocaleDateString("tr-TR") : "—";
    const entryRow = e => {
      const [ic, col] = _PF_KIND[e.kind] || _PF_KIND.default;
      const dim = (e.confidence || 0) < 0.5 ? "opacity:.55;" : "";
      return `<div class="mem-row" data-eid="${e.id}" style="display:flex;gap:6px;align-items:flex-start;${dim}">
      <span style="flex:1"><span style="color:${col}">${ic}</span> ${escapeHtml(e.text)}
        <br><small style="color:var(--text-dim)">${e.kind} · ${fmtDur(e.ts)} · güven %${Math.round((e.confidence||0)*100)}${e.seen>1?` · ×${e.seen}`:""}</small></span>
      <button class="pf-edit" data-id="${e.id}" title="Düzelt"
        style="background:none;border:none;color:var(--text-dim);cursor:pointer">✎</button>
      <button class="pf-del" data-id="${e.id}" title="Unut"
        style="background:none;border:none;color:var(--text-dim);cursor:pointer">✕</button></div>`;
    };
    // scope filtresi — world kayıtları yalnızca Dünya bölümünde (A1)
    const marjioLearned = (d.learned || []).filter(e => e.scope === "marjio");
    const userEntries = (d.user?.entries || []);
    const worldEntries = (d.learned || []).filter(e => e.scope === "world");
    const upf = d.userprofile || ups || {};
    const lim = window._pfAll ? 9999 : 15;
    const plim = window._pfProcAll ? 9999 : 15;
    const hiddenN = total => total - Math.min(total, lim);
    const moreBtn = (total, label) => total > lim
      ? `<button class="pf-more" data-n="${total}"
          style="margin-top:6px;width:100%;font-size:11.5px">${label} — tümünü göster (+${hiddenN(total)})</button>` : "";
    // kind'a göre grupla — "Senin hakkında" düz duvar değil
    const KIND_ORDER = ["ad", "rol", "fact", "tercih", "not", "duzeltme"];
    const KIND_LBL = {ad: "Kimlik", rol: "Rol", fact: "Olgu",
                      tercih: "Tercih", not: "Not", duzeltme: "Düzeltme"};
    const byKind = {};
    userEntries.forEach(e => { (byKind[e.kind] = byKind[e.kind] || []).push(e); });
    let userShown = 0;
    const userHtml = KIND_ORDER.filter(k => byKind[k]?.length)
      .map(k => {
        const arr = byKind[k];
        const take = arr.slice(0, Math.max(0, lim - userShown));
        userShown += take.length;
        const rest = arr.length - take.length;
        return `<div style="font-size:11px;color:var(--text-dim);font-weight:600;
          margin:8px 0 2px">${KIND_LBL[k] || k} (${arr.length})</div>` +
          take.map(entryRow).join("") +
          (rest > 0 ? `<small style="color:var(--text-dim)">+${rest} daha — tümünü göster ile açılır</small>` : "");
      }).join("") +
      Object.keys(byKind).filter(k => !KIND_ORDER.includes(k))
        .map(k => {
          const rest = Math.max(0, lim - userShown);
          userShown += Math.min(byKind[k].length, rest);
          return byKind[k].slice(0, rest).map(entryRow).join("");
        })
        .join("");
    // Karakter kartı — seviye/XP/form (B6)
    const chCard = ch ? (() => {
      const pct = Math.round((ch.progress ?? 0) * 100);
      const formCol = ch.form >= 70 ? "#4c4" : ch.form >= 40 ? "#e0a050" : "#e05c5c";
      const gates = (ch.gates || []).filter(x => x.locked).length;
      return `<div class="kv"><span>Karakter</span><b>${escapeHtml(ch.level || "?")}
        · ${ch.xp ?? 0} XP${ch.next_level ? ` → ${escapeHtml(ch.next_level)} ${ch.next_xp ?? ""}` : " · maks"}</b></div>
        <div style="height:5px;background:var(--bg-2);border-radius:3px;margin:3px 0 6px;overflow:hidden">
          <div style="width:${pct}%;height:100%;background:var(--accent)"></div></div>
        <div class="kv"><span>Form</span><b style="color:${formCol}">${ch.form ?? "?"}/100
          ${ch.day_xp != null ? ` · bugün ${ch.day_xp}/${ch.day_cap ?? "?"} XP` : ""}</b></div>
        ${gates ? `<div class="kv"><span>Seviye kilitleri</span><b>${gates} özellik henüz kapalı</b></div>` : ""}
        ${(ch.achievements || []).length ? `<div class="kv"><span>Başarımlar</span><b>${ch.achievements.length} rozet</b></div>` : ""}`;
    })() : "";
    // Kullanıcı profili özeti — ilgi alanları + üslup (B7)
    const upCard = upf.messages ? `
      <div class="kv"><span>İzlenen mesaj</span><b>${upf.messages}</b></div>
      ${(upf.top_keywords || []).length ? `<div class="kv" style="align-items:flex-start"><span>Yoğun konular</span>
        <b style="display:flex;gap:4px;flex-wrap:wrap;justify-content:flex-end">${upf.top_keywords.slice(0, 8).map(([w, c]) =>
          `<span class="chip" title="${c} kez">${escapeHtml(w)}</span>`).join("")}</b></div>` : ""}
      ${upf.style_votes && Object.keys(upf.style_votes).length ? `<div class="kv" style="align-items:flex-start"><span>Üslup eğilimleri</span>
        <b>${Object.entries(upf.style_votes).sort((a,b)=>b[1]-a[1]).slice(0,4).map(([k,v]) =>
          `${escapeHtml(k)} ×${v}`).join(" · ")}</b></div>` : ""}
      ${upf.style_avg ? `<div class="kv"><span>Ortalama üslup</span><b>~${upf.style_avg.len} kr · ${upf.style_avg.emoji} emoji · ${upf.style_avg.questions} soru/mesaj</b></div>` : ""}
      ${(upf.routines || []).length ? `<div class="kv" style="align-items:flex-start"><span>Rutin konular</span>
        <b style="font-size:11px">${upf.routines.slice(0, 3).map(escapeHtml).join("<br>")}</b></div>` : ""}
      <div style="margin-top:6px"><button id="up-reset" style="font-size:11px">🗑 Öğrenilen kullanıcı profilini sıfırla</button></div>` : "";
    const procItems = pr.items || [];
    const procHidden = Math.max(0, procItems.length - Math.min(procItems.length, plim));
    p.innerHTML = `
      <div class="panel-section"><input id="pf-q" placeholder="Öğrenilenlerde ara…"
        style="width:100%;margin-bottom:8px;font-size:12.5px"></div>
      <div class="panel-section"><h3>🤖 Marjio</h3>
        <div class="kv"><span>Sürüm</span><b>${escapeHtml(j.version || "?")} · ${escapeHtml(j.active_model || "model yok")}</b></div>
        <div class="kv"><span>Çalışma süresi</span><b>${up}</b></div>
        <div class="kv"><span>İlk aktivite</span><b>${first}</b></div>
        <div class="kv"><span>Kod tabanı</span><b>${(j.loc || 0).toLocaleString("tr-TR")} satır${j.loc_peak && j.loc_peak > j.loc ? ` · zirve ${(j.loc_peak).toLocaleString("tr-TR")}` : ""}</b></div>
        <div class="kv"><span>Kod üretimi</span><b>+${(j.code_stats?.added || 0).toLocaleString("tr-TR")} yazılan · −${(j.code_stats?.removed || 0).toLocaleString("tr-TR")} silinen</b></div>
        <div class="kv"><span>Testler</span><b>${t.runs ? `${t.passed}/${t.total} ✓ (${t.failed}✗, ${t.runs} koşu)` : "kayıt yok"}</b></div>
        ${chCard}
        <div class="kv"><span>Öğrendikleri</span><b>${d.counts?.marjio || 0} kayit</b></div>
        <div class="kv"><span>Dünya bilgisi</span><b>${d.counts?.world || 0} kaynak</b></div>
      </div>
      <div class="panel-section"><details class="pf-fold" open>
        <summary><h3 style="display:inline">🧠 Marjio'in öğrendikleri</h3></summary>
        <div class="pf-list">
        ${marjioLearned.slice(0, lim).map(entryRow).join("") ||
          '<small style="color:var(--text-dim)">Henüz kayıt yok — sohbet ettikçe dolar.</small>'}
        </div>${moreBtn(marjioLearned.length, "Marjio'in öğrendikleri")}</details>
      </div>
      <div class="panel-section"><details class="pf-fold" open>
        <summary><h3 style="display:inline">👤 Senin hakkında</h3></summary>
        ${upCard}
        <div class="pf-list">
        ${userHtml ||
          '<small style="color:var(--text-dim)">Henüz profil yok — "bunu hatırla …" yaz veya tercihlerini belirt.</small>'}
        </div>${moreBtn(userEntries.length, "Senin hakkında")}
        <div class="readonly-note">Düzeltmelerin ("yanlış", "olmaz") da
          öğrenme sinyali olarak kaydedilir; ✎ ile metni elle de
          düzeltebilirsin.</div></details>
      </div>
      <div class="panel-section"><details class="pf-fold">
        <summary><h3 style="display:inline">🌍 Dünya bilgisi</h3></summary>
        <div class="pf-list">
        ${worldEntries.slice(0, lim).map(entryRow).join("") ||
          '<small style="color:var(--text-dim)">Ziyaret edilen kaynaklar burada birikir.</small>'}
        </div>${moreBtn(worldEntries.length, "Dünya bilgisi")}</details>
      </div>
      <div class="panel-section"><details class="pf-fold">
        <summary><h3 style="display:inline">🧬 Prosedürel bellek</h3>
          <small style="color:var(--text-dim)"> — başarılı iş şablonları (${procItems.length})</small></summary>
        <div class="pf-list">
        ${procItems.slice(0, plim).map(pc => {
          const steps = (pc.steps || pc.plan || []).slice(0, 4)
            .map(s => escapeHtml(String(s).slice(0, 60))).join(" → ");
          return `<div class="mem-row" style="display:flex;gap:6px;align-items:flex-start">
            <span style="flex:1"><b>${escapeHtml(pc.title || "?")}</b>
              <br><small style="color:var(--text-dim)">${pc.uses || 0}× başarılı${steps ? ` · ${steps}` : ""}</small></span>
            <button class="pf-proc-del" data-id="${pc.id}" title="Sil"
              style="background:none;border:none;color:var(--text-dim);cursor:pointer">✕</button></div>`;
        }).join("") ||
          '<small style="color:var(--text-dim)">Henüz şablon yok — çok adımlı başarılı işler birikince burada görünür.</small>'}
        </div>${procHidden ? `<button class="pf-proc-more"
          style="margin-top:6px;width:100%;font-size:11.5px">Tümünü göster (+${procHidden})</button>` : ""}</details>
      </div>
      <div class="panel-section"><button id="pf-export" style="font-size:12px">
        ⬇ Profil yedeği (JSON)</button>
        <small style="color:var(--text-dim);display:block;margin-top:4px">
        Öğrenilenler + kullanıcı profili + karakter durumu tek dosya.</small></div>`;
    p.querySelectorAll(".pf-del").forEach(b => b.onclick = async () => {
      const row = b.closest(".mem-row");
      const txt = (row?.querySelector("span")?.textContent || "").slice(0, 60);
      if (!await uiConfirm(`"${txt}…" unutulsun mu?`, {danger: true})) return;
      await api(`/api/persona/${b.dataset.id}`, {method: "DELETE"});
      renderProfil();
    });
    // ✎ düzeltme — öğrenilen kaydın metnini düzenle (C9)
    p.querySelectorAll(".pf-edit").forEach(b => b.onclick = async () => {
      const row = b.closest(".mem-row");
      const cur = (row?.querySelector("span")?.childNodes[1]?.textContent
                   || "").trim();
      const v = prompt("Kaydı düzelt:", cur);
      if (v === null || !v.trim() || v.trim() === cur) return;
      const r = await api(`/api/persona/${b.dataset.id}`, {method: "PUT",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({text: v.trim()})});
      const err = apiErr(r);
      if (err) toast("Düzeltilemedi: " + err);
      renderProfil();
    });
    // arama — ilk karakterde tüm listeyi aç, sonra istemcide filtrele (A3)
    $("#pf-q").oninput = e => {
      const q = e.target.value.trim().toLowerCase();
      if (q && !window._pfAll) {
        window._pfAll = true; window._pfProcAll = true;
        renderProfil().then(() => {
          const el = $("#pf-q");
          if (el) { el.value = q; el.focus();
            el.dispatchEvent(new Event("input")); }
        });
        return;
      }
      p.querySelectorAll(".pf-list .mem-row").forEach(r => {
        r.style.display = !q || r.textContent.toLowerCase().includes(q)
          ? "" : "none";
      });
    };
    p.querySelectorAll(".pf-more").forEach(b => b.onclick = () => {
      window._pfAll = true;
      renderProfil();
    });
    const ppm = p.querySelector(".pf-proc-more");
    if (ppm) ppm.onclick = () => {
      window._pfProcAll = true;
      renderProfil();
    };
    // userprofile sıfırlama (C kontrolü)
    const urs = $("#up-reset");
    if (urs) urs.onclick = async () => {
      if (!await uiConfirm("Öğrenilen kullanıcı profili (ilgi alanları, " +
          "tercihler, üslup istatistikleri) sıfırlansın mı?",
          {danger: true})) return;
      const r = await api("/api/userprofile/reset", {method: "POST"});
      const err = apiErr(r);
      if (err) toast("Sıfırlanamadı: " + err);
      else toast("Kullanıcı profili sıfırlandı");
      renderProfil();
    };
    // profil yedeği — öğrenilenler + userprofile + karakter (C10)
    const pfe = $("#pf-export");
    if (pfe) pfe.onclick = async () => {
      try {
        const blob = new Blob([JSON.stringify({
          exported_at: new Date().toISOString(),
          persona: d, userprofile: upf, character: ch,
        }, null, 2)], {type: "application/json"});
        const a = document.createElement("a");
        a.href = URL.createObjectURL(blob);
        a.download = "marjio-profil-" +
          new Date().toISOString().slice(0, 10) + ".json";
        a.click();
        URL.revokeObjectURL(a.href);
        toast("Profil yedeği indirildi");
      } catch (e) { toast("Dışa aktarılamadı: " + e); }
    };
    p.querySelectorAll(".pf-proc-del").forEach(b => b.onclick = async () => {
      if (!await uiConfirm("Bu prosedür şablonu silinsin mi?",
                           {danger: true})) return;
      await api(`/api/procedures/${b.dataset.id}`, {method: "DELETE"});
      renderProfil();
    });
  } catch (e) { if (panelAlive(g)) p.innerHTML = "Profil alınamadı: " + e; }
}
// ---------- bildirimler: hatırlatmalar + bildirim akışı ----------
async function renderBildirimler() {
  if (activeSec !== "bildirimler") return;   // geç kalan render paneli ezmesin
  const p = $("#panel");
  const g = panelStart();
  window._editRid = null;
  p.innerHTML = '<div class="panel-section">Yükleniyor…</div>';
  try {
    const [rem, notif] = await Promise.all([
      api("/api/reminders"), api("/api/notifications")]);
    if (!panelAlive(g)) return;
    const esc = escapeHtml;
    const schDesc = r => {
      const s = r.schedule || {};
      const t = s.time || "";
      if (s.briefing) return `her gün ${t} — brifing`;
      if (s.weather) return `her gün ${t} — 🌦 hava + hatırlatma`;
      if (s.action === "agent") return `${t} — 🤖 ajan: ${(s.prompt || r.text || "").slice(0, 50)}`;
      if (s.action === "video") return `${t} — 🎬 video: ${(s.prompt || "").slice(0, 50)}`;
      if (s.action === "chain") return `${t} — 📊 zincir brifingi`;
      if (s.action === "content") return `${t} — 📰 içerik: ${(s.topic || r.text || "").slice(0, 50)}`;
      if (s.type === "daily") return `her gün ${t}`;
      if (s.type === "weekly") return `haftalık ${t} · günler: ${(s.days||[]).join(",")}`;
      if (s.type === "yearly") return `her yıl ${s.month}-${s.day} ${t}`;
      if (s.type === "once") return `tek sefer ${s.date} ${t}`;
      if (s.type === "special") return `${s.label || s.special} ${t} (özel gün)`;
      return JSON.stringify(s);
    };
    window._remMap = {};
    (rem.reminders || []).forEach(r => { window._remMap[r.id] = r; });
    const _REM_ICON = {agent: "🤖", video: "🎬", chain: "📊",
                       content: "📰", briefing: "☀️", weather: "🌦"};
    const _remIcon = r => {
      const s = r.schedule || {};
      if (s.action && _REM_ICON[s.action]) return _REM_ICON[s.action];
      if (s.briefing) return "☀️";
      if (s.weather) return "🌦";
      return "⏰";
    };
    // sıradaki ateşlemeye göre sırala — en yakın üstte, pasifler sonda
    const _remSorted = [...(rem.reminders || [])].sort((a, b) => {
      const fa = a.enabled === false ? Infinity
        : (a.next_fire ? new Date(a.next_fire).getTime() : Infinity);
      const fb = b.enabled === false ? Infinity
        : (b.next_fire ? new Date(b.next_fire).getTime() : Infinity);
      return fa - fb;
    });
    const remQ = (window._remQ || "").toLowerCase();
    const remRows = _remSorted.filter(r => !remQ ||
      (r.text || "").toLowerCase().includes(remQ) ||
      schDesc(r).toLowerCase().includes(remQ)).map(r => `
      <div class="mem-row" data-rid="${r.id}" style="display:flex;gap:6px;align-items:center">
        <span style="flex:1">${r.enabled === false ? "⏸" : _remIcon(r)} ${esc(r.text)}
          <br><small style="color:var(--text-dim)">${esc(schDesc(r))} · sonraki: ${r.next_fire ? new Date(r.next_fire).toLocaleString("tr-TR") : "—"}</small></span>
        ${(r.schedule||{}).action === "agent" ? `<button class="nt-run" data-id="${r.id}" title="Şimdi çalıştır"
          style="background:none;border:1px solid var(--border);border-radius:4px;padding:2px 6px;cursor:pointer">▶</button>` : ""}
        <button class="nt-toggle" data-id="${r.id}" data-en="${r.enabled === false ? 1 : 0}"
          style="background:none;border:1px solid var(--border);border-radius:4px;padding:2px 6px;cursor:pointer">${r.enabled === false ? "▶" : "⏸"}</button>
        <button class="nt-del" data-id="${r.id}"
          style="background:none;border:none;color:var(--text-dim);cursor:pointer">✕</button>
      </div>`).join("");
    const notLimit = (window._notifLimit = window._notifLimit || 5);
    // kind → ikon + vurgu rengi; approval/agent gibi "önemli" türler
    // soluk arka plana sahip değil, kenar çizgisiyle ayrışır
    const _NT_KIND = {
      reminder:  ["⏰", "var(--accent,#7aa2f7)"],
      agent:     ["🤖", "#bb9af7"],
      approval:  ["🔐", "#f7768e"],
      briefing:  ["☀️", "#e0af68"],
      condition: ["⚙️", "#7dcfff"],
      checkpoint:["⏸", "#9ece6a"],
      system:    ["🔧", "#565f89"],
      info:      ["🔔", "#565f89"],
      test:      ["🧪", "#565f89"],
      social:    ["📣", "#73daca"],
      video:     ["🎬", "#bb9af7"],
    };
    const _notKind = k => _NT_KIND[k] || ["🔔", "#565f89"];
    const _notQ = (window._notQ || "").toLowerCase();
    const _notKindF = window._notKindF || "";
    const _not24 = Date.now() / 1000 - 86400;
    const _dayKinds = {};
    (notif.notifications || []).forEach(n => {
      if ((n.ts || 0) >= _not24) {
        const k = n.kind || "info";
        _dayKinds[k] = (_dayKinds[k] || 0) + 1;
      }
    });
    const _dayTotal = Object.values(_dayKinds).reduce((a, b) => a + b, 0);
    const _daySummary = _dayTotal ?
      `son 24s: ${_dayTotal} bildirim` +
      Object.entries(_dayKinds).slice(0, 6).map(([k, c]) =>
        ` · ${_notKind(k)[0]}${c}`).join("") : "";
    const notRows = (notif.notifications || []).slice(0, notLimit)
      .filter(n => (!_notKindF || (n.kind || "info") === _notKindF) &&
        (!_notQ ||
         `${n.title || ""} ${n.body || ""}`.toLowerCase().includes(_notQ)))
      .map(n => {
      if (n.id) (window._notifMap = window._notifMap || {})[n.id] = n;
      const [ki, kc] = _notKind(n.kind);
      const important = ["approval", "agent"].includes(n.kind);
      return `
      <div class="mem-row nt-row" data-nid="${n.id || ""}" data-kind="${esc(n.kind || "")}" style="cursor:pointer;${n.read ? "opacity:.55" : ""};border-left:3px solid ${kc};padding-left:6px${important && !n.read ? ";background:rgba(247,118,142,.06)" : ""}">
        <b style="flex:1">${n.read ? "" : "🔵 "}${ki} ${esc(n.title || "Bildirim")}</b>
        ${n.id ? `<button class="nt-del" data-nid="${n.id}" title="Bildirimi sil"
          style="background:none;border:none;color:var(--text-dim);cursor:pointer;font-size:11px">✕</button>` : ""}
        <div class="nt-body" style="display:none;margin-top:4px">
          <small style="color:var(--text-dim);white-space:pre-wrap">${esc(n.body || "")}</small>
          <br><small style="color:var(--text-dim)">${new Date(n.ts*1000).toLocaleString("tr-TR")}${n.kind ? ` · ${esc(n.kind)}` : ""}</small>
          ${n.kind === "reminder" ? `<br><button class="nt-goto" style="margin-top:4px;font-size:11px">💬 Sohbete git</button>` : ""}
        </div>
      </div>`;
    }).join("");
    const notTotal = (notif.notifications || []).length;
    const upcoming = (rem.special_days || []).filter(e => {
      const d = new Date(e.date); const t = new Date(); t.setHours(0,0,0,0);
      const diff = (d - t) / 86400000;
      return diff >= 0 && diff <= 60;
    }).slice(0, 8).map(e => {
      const _DK = {resmi: "🏛 resmi", dini: "🌙 dini",
                   milli: "🇹🇷 milli", ozel: "✨ özel",
                   hareketli: "📅 hareketli"};
      return `<div class="kv"><span>${new Date(e.date).toLocaleDateString("tr-TR")}</span><b>${esc(e.name)} <small>(${esc(_DK[e.kind] || e.kind || "")})</small></b></div>`;
    }).join("");
    p.innerHTML = `
      <div class="panel-section"><h3>⏰ Hatırlatmalar & Otomasyon</h3>
        <div class="readonly-note">Sohbetten "her sabah 8'de özet gönder",
          "Cuma 18:00'de hatırlat" diyebilirsin — onay butonuyla kurulur.
          Ya da: <code>/hatirlat metin | brifing 08:00</code></div>
        <div style="display:flex;gap:6px;margin:8px 0;flex-wrap:wrap">
          <input id="nr-text" placeholder="Hatırlatma metni" style="flex:2;min-width:140px">
          <select id="nr-type" style="flex:1">
            <option value="daily">Her gün</option>
            <option value="weekly">Haftalık</option>
            <option value="yearly">Yıllık</option>
            <option value="once">Tek sefer</option>
            <option value="special">Özel gün</option>
            <option value="briefing">Brifing</option>
            <option value="weather">🌦 Hava</option>
            <option value="video">🎬 Video</option>
            <option value="agent">🤖 Ajan görevi</option>
          </select>
          <input id="nr-time" type="time" value="09:00" style="width:112px;min-width:112px">
          <input id="nr-extra" placeholder="ek (gün/tarih/özel)" style="flex:1;min-width:110px">
          <button id="nr-add" class="btn-primary">Ekle</button>
          <button id="nr-cancel" style="display:none">Vazgeç</button>
        </div>
        ${(rem.reminders || []).length > 3 ? `<input id="nr-q" placeholder="🔎 hatırlatma ara…" value="${esc(window._remQ || "")}" style="width:100%;margin-bottom:6px;font-size:12px">` : ""}
        ${remRows || '<small style="color:var(--text-dim)">Henüz hatırlatma yok.</small>'}
      </div>
      <div class="panel-section"><h3>🔔 Son Bildirimler <small style="color:var(--text-dim);font-weight:normal">${esc(_daySummary)}</small></h3>
        <div style="display:flex;gap:6px;margin-bottom:6px;flex-wrap:wrap">
          ${notif.unread ? `<button id="nr-read" style="flex:1">${notif.unread} okunmamış — tümünü okundu işaretle</button>` : ""}
          ${(notif.notifications || []).some(n => n.read) ? `<button id="nt-clear-read" style="flex:1">🧹 yalnız okunmuşları sil</button>` : ""}
          ${(notif.notifications || []).length ? `<button id="nt-clear" style="flex:1">🧹 tümünü temizle</button>` : ""}
          <button id="nt-test" title="Test bildirimi gönder" style="flex:0 0 auto">🔔 test</button>
        </div>
        ${(notif.notifications || []).length > 5 ? `<div style="display:flex;gap:6px;margin-bottom:6px">
          <input id="nt-q" placeholder="🔎 bildirim ara…" value="${esc(window._notQ || "")}" style="flex:2;min-width:120px;font-size:12px">
          <select id="nt-kind" style="flex:1">
            <option value="">tüm türler</option>
            ${[...new Set((notif.notifications || []).map(n => n.kind || "info"))].sort().map(k =>
              `<option value="${esc(k)}"${k === _notKindF ? " selected" : ""}>${_notKind(k)[0]} ${esc(k)}</option>`).join("")}
          </select>
        </div>` : ""}
        ${notRows || '<small style="color:var(--text-dim)">Bildirim yok.</small>'}
        ${notTotal > notLimit ? `<button id="nt-more" style="margin-top:6px;width:100%;font-size:11.5px">Daha fazlasını göster (${notTotal - notLimit})</button>` : ""}
      </div>
      <div class="panel-section"><h3>📅 Önümüzdeki özel günler (60 gün)</h3>
        ${upcoming || '<small style="color:var(--text-dim)">Yaklaşan gün yok.</small>'}
      </div>`;
    $("#nr-add").onclick = async () => {
      const text = $("#nr-text").value.trim();
      if (!text) return;
      const type = $("#nr-type").value, time = $("#nr-time").value;
      const extra = $("#nr-extra").value.trim();
      const editId = window._editRid || null;
      const body = {text, type, time,
        enabled: editId ? (window._remMap[editId]?.enabled !== false) : true};
      if (type === "weekly" && extra) {
        body.days = extra.split(/[,\s]+/).map(t =>
          ({"pzt":0,"sal":1,"çar":2,"car":2,"per":3,"cum":4,"cts":5,"paz":6}[t.toLowerCase()] ?? parseInt(t))).filter(n => !isNaN(n));
      }
      if (type === "yearly" && /^\d{1,2}-\d{1,2}$/.test(extra)) {
        const [m, d] = extra.split("-"); body.month = +m; body.day = +d;
      }
      if (type === "once" && extra) body.date = extra;
      if (type === "special" && extra) body.special = extra;
      if (type === "video") { body.action = "video"; if (extra) body.prompt = extra; }
      if (type === "agent") {
        body.type = "daily"; body.action = "agent";
        const curP = editId ? window._remMap[editId]?.schedule?.prompt : null;
        body.prompt = extra || curP || text;
      }
      // Formun temsil etmediği eylemler (chain, content vb.) — PUT
      // managed-key merge'i action'ı düşürür; sessizce kaybolmasın
      const _curAct = editId ? window._remMap[editId]?.schedule?.action : null;
      if (_curAct && !body.action && !["agent", "video"].includes(_curAct)) {
        body.action = _curAct;
        const _curPr = window._remMap[editId]?.schedule?.prompt;
        if (_curPr) body.prompt = _curPr;
      }
      const url = editId ? `/api/reminders/${editId}` : "/api/reminders";
      const r = await api(url, {method: editId ? "PUT" : "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify(body)});
      if (r.ok) {
        toast(editId ? "✏️ Hatırlatma güncellendi" : "⏰ Hatırlatma eklendi");
        window._editRid = null;
        const b = $("#nr-add"); b.textContent = "Ekle"; delete b.dataset.edit;
        const c = $("#nr-cancel"); if (c) c.style.display = "none";
        $("#nr-text").value = ""; $("#nr-extra").value = "";
        renderBildirimler();
      }
      else toast("Hata: " + JSON.stringify(r.detail || r));
    };
    // düzenleme iptali — formu ekleme moduna döndürür
    const nrc = $("#nr-cancel");
    if (nrc) nrc.onclick = () => {
      window._editRid = null;
      const b = $("#nr-add"); b.textContent = "Ekle"; delete b.dataset.edit;
      nrc.style.display = "none";
    };
    // arama filtreleri — satırları yerinde gizler, yeniden çizmez
    // (odak/imleç korunur)
    const rq = $("#nr-q");
    if (rq) rq.oninput = () => {
      window._remQ = rq.value;
      const q = rq.value.trim().toLowerCase();
      p.querySelectorAll(".mem-row[data-rid]").forEach(row => {
        row.style.display = !q || row.textContent.toLowerCase().includes(q)
          ? "" : "none";
      });
    };
    const nq = $("#nt-q"), nk = $("#nt-kind");
    const _filtNot = () => {
      const q = (nq ? nq.value : "").trim().toLowerCase();
      const k = nk ? nk.value : "";
      window._notQ = q; window._notKindF = k;
      p.querySelectorAll(".nt-row").forEach(row => {
        const okK = !k || row.dataset.kind === k;
        const okQ = !q || row.textContent.toLowerCase().includes(q);
        row.style.display = okK && okQ ? "" : "none";
      });
    };
    if (nq) nq.oninput = _filtNot;
    if (nk) nk.onchange = _filtNot;
    const rd = $("#nr-read");
    if (rd) rd.onclick = async () => {
      await api("/api/notifications/read", {method: "POST"});
      updateNotifBadge(); renderBildirimler();
    };
    const nc = $("#nt-clear");
    if (nc) nc.onclick = async () => {
      if (!await uiConfirm("Tüm bildirimler silinsin mi?", {danger: true})) return;
      const r = await api("/api/notifications/clear?read_only=false",
                          {method: "POST"});
      toast(`🧹 ${r.removed || 0} bildirim silindi`);
      updateNotifBadge(); renderBildirimler();
    };
    // yalnız okunmuşları temizle — okunmamışlar korunur
    const ncr = $("#nt-clear-read");
    if (ncr) ncr.onclick = async () => {
      const r = await api("/api/notifications/clear?read_only=true",
                          {method: "POST"});
      toast(`🧹 ${r.removed || 0} okunmuş bildirim silindi`);
      updateNotifBadge(); renderBildirimler();
    };
    // test bildirimi — sistemin canlılığını kullanıcı doğrular
    const ntt = $("#nt-test");
    if (ntt) ntt.onclick = async () => {
      const r = await api("/api/test-notify", {method: "POST"});
      toast(r.ok === false ? "❌ Test bildirimi gönderilemedi"
                           : "🔔 Test bildirimi gönderildi");
      updateNotifBadge(); renderBildirimler();
    };
    // S19/F4 — hatırlatıcı ve bildirim silme aynı sınıfı kullanıyordu;
    // ikinci handler birincinin üstüne yazıyordu. Tek handler, veri
    // özniteliğine göre doğru uca gider.
    p.querySelectorAll(".nt-del").forEach(b => b.onclick = async e => {
      e.stopPropagation();
      const nid = b.dataset.nid, rid = b.dataset.id;
      if (!nid && !rid) return;
      const path = nid ? `/api/notifications/${encodeURIComponent(nid)}`
                       : `/api/reminders/${encodeURIComponent(rid)}`;
      const r = await api(path, {method: "DELETE"});
      const err = apiErr(r);
      if (err) { toast("❌ " + escapeHtml(err)); return; }
      if (nid) updateNotifBadge();
      renderBildirimler();
    });
    p.querySelectorAll(".nt-toggle").forEach(b => b.onclick = async () => {
      await api(`/api/reminders/${b.dataset.id}/toggle?enabled=${b.dataset.en}`,
                {method: "POST"});
      renderBildirimler();
    });
    p.querySelectorAll(".nt-run").forEach(b => b.onclick = async e => {
      e.stopPropagation();
      const r = await api(`/api/routines/${b.dataset.id}/run`, {method: "POST"});
      const err = apiErr(r);
      toast(err ? "❌ " + escapeHtml(err) : "▶ Rutin başlatıldı — sonuç bildirimle düşer");
    });
    // sağ tık: düzenle / aç-kapat / sil
    p.querySelectorAll(".mem-row[data-rid]").forEach(row =>
      row.addEventListener("contextmenu", e => {
        e.preventDefault();
        const r = window._remMap[row.dataset.rid];
        if (!r) return;
        ctxMenu(e.clientX, e.clientY, [
          {icon: "✏️", label: "Düzenle", fn: () => remEdit(r)},
          {icon: r.enabled === false ? "▶" : "⏸",
           label: r.enabled === false ? "Aç" : "Kapat",
           fn: async () => {
             await api(`/api/reminders/${r.id}/toggle?enabled=${r.enabled === false ? 1 : 0}`, {method: "POST"});
             renderBildirimler();
           }},
          {sep: true},
          {icon: "🗑", label: "Sil", danger: true, fn: async () => {
            if (await uiConfirm(`"${r.text}" silinsin mi?`, {danger:true})) {
              await api(`/api/reminders/${r.id}`, {method: "DELETE"});
              renderBildirimler();
            }
          }},
        ]);
      }));
    // bildirim satırı: tıkla → okunmamışsa okundu + içerik açılır/kapanır
    p.querySelectorAll(".nt-row").forEach(r => r.onclick = async e => {
      if (e.target.closest(".nt-goto") || e.target.closest(".nt-del")) return;
      const body = r.querySelector(".nt-body");
      if (body) body.style.display =
        body.style.display === "none" ? "" : "none";
      const nid = r.dataset.nid;
      const n = nid && (window._notifMap || {})[nid];
      if (nid && n && !n.read) {
        n.read = true;
        r.style.opacity = ".55";
        const b = r.querySelector("b");
        if (b) b.innerHTML = b.innerHTML.replace("🔵 ", "");
        api(`/api/notifications/${nid}/read?read=1`, {method: "POST"})
          .then(updateNotifBadge).catch(() => {});
      }
    });
    // J4 — bildirimden bağlama git: hatırlatma → sohbet
    p.querySelectorAll(".nt-goto").forEach(b => b.onclick = e => {
      e.stopPropagation();
      openSection("chat");
    });
    // bildirim sağ tık menüsü: kopyala / okundu / yol aç / onaylar / sil
    p.querySelectorAll(".nt-row").forEach(row =>
      row.addEventListener("contextmenu", e => {
        e.preventDefault();
        const nid = row.dataset.nid;
        const n = nid && (window._notifMap || {})[nid];
        if (!n) return;
        const items = [];
        const full = `${n.title || ""}\n${n.body || ""}`;
        items.push({icon: "📋", label: "Bildirimi kopyala",
          fn: () => navigator.clipboard?.writeText(full).catch(() => {})});
        items.push({icon: n.read ? "↩" : "✓",
          label: n.read ? "Okunmadı işaretle" : "Okundu işaretle",
          fn: async () => {
            await api(`/api/notifications/${nid}/read?read=${n.read ? 0 : 1}`,
                      {method: "POST"});
            updateNotifBadge(); renderBildirimler();
          }});
        // gövdedeki Windows yollarını bul → Gezgini'nde aç
        const paths = [...new Set(
          (full.match(/(?:[A-Za-z]:\\|\\\\)[^\s"'`<>|*?]+/g) || [])
            .map(s => s.replace(/[.,;:)\]]+$/, "")))].slice(0, 3);
        paths.forEach(pth => items.push({
          icon: "📁",
          label: `Yolu aç: …${pth.slice(-38)}`,
          fn: async () => {
            const r = await api("/api/fs/open", {method: "POST",
              headers: {"Content-Type": "application/json"},
              body: JSON.stringify({path: pth})});
            if (r.detail) toast("Açılamadı: " + r.detail);
          }}));
        if (paths.length) items.push({sep: true});
        if (n.kind === "approval") {
          items.push({icon: "🔐", label: "Onayları göster (Sohbet)",
            fn: () => openSection("chat")});
          // Onay tipli bildirimden doğrudan onay/red — tüm bekleyenleri
          // etkiler, o yüzden önce onay dialogu.
          items.push({icon: "✅", label: "Tüm bekleyenleri onayla",
            fn: async () => {
              if (!await uiConfirm("Tüm bekleyen işlemler onaylanıp çalıştırılsın mı?")) return;
              const r = await api("/api/approve", {method: "POST"});
              toast(r.reply || "Onaylandı");
              updateNotifBadge(); renderBildirimler();
            }});
          items.push({icon: "❌", label: "Tüm bekleyenleri reddet", danger: true,
            fn: async () => {
              if (!await uiConfirm("Tüm bekleyen işlemler reddedilsin mi?", {danger: true})) return;
              const r = await api("/api/reject", {method: "POST"});
              toast(r.reply || "Reddedildi");
              updateNotifBadge(); renderBildirimler();
            }});
        }
        items.push({sep: true},
          {icon: "🗑", label: "Bildirimi sil", danger: true, fn: async () => {
            await api(`/api/notifications/${nid}`, {method: "DELETE"});
            updateNotifBadge(); renderBildirimler();
          }});
        ctxMenu(e.clientX, e.clientY, items);
      }));
    const nm = $("#nt-more");
    if (nm) nm.onclick = () => {
      window._notifLimit = notTotal;
      renderBildirimler();
    };
  } catch (e) { if (panelAlive(g)) p.innerHTML = "Bildirimler alınamadı: " + e; }
}

// hatırlatma düzenleme — üstteki ekleme formunu doldurur, Kaydet PUT yapar
function remEdit(r) {
  window._editRid = r.id;
  const s = r.schedule || {};
  $("#nr-text").value = r.text || "";
  let type = s.type || "daily";
  if (s.briefing) type = "briefing";
  else if (s.weather) type = "weather";
  else if (s.action === "video") type = "video";
  else if (s.action === "agent") type = "agent";
  // chain/content gibi formda karşılığı olmayan eylemler type'a
  // yansıtılmaz; Kaydet'te action korunur (nr-add taşıma mantığı)
  $("#nr-type").value = type;
  $("#nr-time").value = s.time || "09:00";
  let extra = "";
  if (s.days && s.days.length) extra = s.days.join(",");
  else if (s.month && s.day) extra = `${s.month}-${s.day}`;
  else if (s.date) extra = s.date;
  else if (s.special) extra = s.label || s.special;
  else if (s.prompt) extra = s.prompt;
  $("#nr-extra").value = extra;
  const b = $("#nr-add");
  b.textContent = "Kaydet"; b.dataset.edit = "1";
  const c = $("#nr-cancel"); if (c) c.style.display = "";
  $("#nr-text").scrollIntoView({behavior: "smooth", block: "center"});
  $("#nr-text").focus();
  toast(s.action && !["agent", "video"].includes(s.action)
    ? `✏️ Düzenleme modu — "${s.action}" eylemi korunarak kaydedilir`
    : "✏️ Düzenleme modu — alanları değiştirip <b>Kaydet</b>'e bas");
}

// genel detay modalı — sağ tık "Detaylar" için
function detailModal(title, html) {
  hideCtxMenu();
  const ov = document.createElement("div");
  ov.style.cssText = "position:fixed;inset:0;background:rgba(0,0,0,.55);" +
    "display:flex;align-items:center;justify-content:center;z-index:500";
  ov.innerHTML = `<div style="background:var(--bg-panel);border:1px solid var(--border);border-radius:12px;padding:16px;width:min(520px,92vw);max-height:80vh;overflow:auto">
    <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:10px">
      <b style="font-size:14px">${escapeHtml(title)}</b>
      <button class="dm-x" style="background:none;border:none;color:var(--text-dim);cursor:pointer;font-size:16px">✕</button></div>
    <div style="font-size:12.5px;line-height:1.55">${html}</div></div>`;
  document.body.appendChild(ov);
  ov.onclick = e => { if (e.target === ov || e.target.classList.contains("dm-x")) ov.remove(); };
}

// ---------- botlar & snapshot'lar ----------
async function renderBotlar() {
  if (activeSec !== "botlar") return;   // geç kalan render paneli ezmesin
  const p = $("#panel");
  const g = panelStart();
  p.innerHTML = '<div class="panel-section">Yükleniyor…</div>';
  try {
    const [bd, sd, bkp, rds] = await Promise.all([api("/api/bots"),
      api("/api/snapshots"), api("/api/backups"), api("/api/restores")]);
    if (!panelAlive(g)) return;
    const esc = escapeHtml;
    const botRows = (bd.bots || []).map(b => {
      const chats = b.chat_ids && b.chat_ids.length ? b.chat_ids : [b.chat_id];
      return `
      <div class="mem-row" style="display:flex;gap:6px;align-items:center;flex-wrap:wrap">
        <span style="flex:1;min-width:180px">${b.enabled === false ? "⏸" : "🤖"} ${esc(b.name)}
          <br><small style="color:var(--text-dim)">chat'ler: ${chats.map(c => esc(c)).join(", ")}</small></span>
        <button class="bt-chat" data-id="${b.id}" title="chat_id ekle"
          style="background:none;border:1px solid var(--border);border-radius:4px;padding:2px 6px;cursor:pointer">＋chat</button>
        <button class="bt-test" data-id="${b.id}" title="Test mesajı gönder"
          style="background:none;border:1px solid var(--border);border-radius:4px;padding:2px 6px;cursor:pointer">📨</button>
        <button class="bt-toggle" data-id="${b.id}" data-en="${b.enabled === false ? 1 : 0}"
          style="background:none;border:1px solid var(--border);border-radius:4px;padding:2px 6px;cursor:pointer">${b.enabled === false ? "▶" : "⏸"}</button>
        <button class="bt-del" data-id="${b.id}"
          style="background:none;border:none;color:var(--text-dim);cursor:pointer">✕</button>
      </div>`;
    }).join("");
    const snapRows = (sd.snapshots || []).map(s => `
      <div class="mem-row" style="display:flex;gap:6px;align-items:center;flex-wrap:wrap">
        <span style="flex:1;min-width:160px">📸 ${esc(s.name)}
          <br><small style="color:var(--text-dim)">${new Date((s.created_at || 0) * 1000).toLocaleString("tr-TR")}</small></span>
        <button class="sn-res" data-id="${s.id}"
          style="background:none;border:1px solid var(--accent);color:var(--accent);border-radius:4px;padding:2px 8px;cursor:pointer;font-size:11px;white-space:nowrap;flex-shrink:0">Geri Yükle</button>
        <button class="sn-del" data-id="${s.id}"
          style="background:none;border:none;color:var(--text-dim);cursor:pointer;flex-shrink:0">✕</button>
      </div>`).join("");
    p.innerHTML = `
      <div class="panel-section"><h3>🤖 Bot Köprüsü (Telegram)</h3>
        <div class="readonly-note">Bot token'ı BotFather'dan alınır.
          <b>Polling modunda çalışır</b> — Telegram webhook'u gerekmez,
          sunucu yeniden başlayınca da dinler. (Telegram'da webhook
          tanımlıysa önce <code>deleteWebhook</code> ile kaldır.)</div>
        <div style="display:flex;gap:6px;margin:8px 0;flex-wrap:wrap">
          <input id="bt-name" placeholder="ad" style="width:80px">
          <input id="bt-token" placeholder="bot token" style="flex:2;min-width:140px">
          <input id="bt-chat" placeholder="chat_id" style="flex:1;min-width:90px">
          <button id="bt-add" class="btn-primary">Ekle</button>
        </div>
        ${botRows || '<small style="color:var(--text-dim)">Kayıtlı bot yok.</small>'}
      </div>
      <div class="panel-section"><h3>📸 Durum Snapshot'ları</h3>
        <div class="readonly-note">Ayarlar + aktif model + politika modu
          anlık kaydedilir; geri yükleme onay ister.</div>
        <div style="display:flex;gap:6px;margin:8px 0">
          <input id="sn-name" placeholder="snapshot adı (opsiyonel)" style="flex:1">
          <button id="sn-add" class="btn-primary">Şimdi Al</button>
        </div>
        ${snapRows || '<small style="color:var(--text-dim)">Snapshot yok.</small>'}
      </div>
      <div class="panel-section"><h3>💾 data/ Yedekleme</h3>
        <div class="readonly-note">Tüm kullanıcı verisi zip olarak
          <code>data/backups/</code> altına alınır. Geri yükleme mevcut
          veriye DOKUNMAZ — ayrı klasöre açar, siz taşırsınız.</div>
        <div style="display:flex;gap:6px;margin:8px 0">
          <button id="bk-new" class="btn-primary">Şimdi Yedekle</button>
        </div>
        ${(bkp.backups || []).map(b => `
          <div class="mem-row" style="display:flex;gap:6px;align-items:center">
            <span style="flex:1">${esc(b.name)}
              <br><small style="color:var(--text-dim)">${b.size_mb} MB · ${new Date(b.created * 1000).toLocaleString("tr-TR")}</small></span>
            <a href="/api/backups/${encodeURIComponent(b.name)}/download"
              style="border:1px solid var(--border);border-radius:4px;padding:2px 8px;font-size:11px;text-decoration:none;color:var(--text)">İndir</a>
            <button class="bk-res" data-name="${esc(b.name)}"
              style="background:none;border:1px solid var(--accent);color:var(--accent);border-radius:4px;padding:2px 8px;cursor:pointer;font-size:11px">Geri Yükle</button>
          </div>`).join("") || '<small style="color:var(--text-dim)">Yedek yok.</small>'}
      </div>
      <div class="panel-section"><h3>♻️ Geri Yükleme Klasörleri</h3>
        <div class="readonly-note">"Geri Yükle" ile açılan klasörleri
          mevcut <code>data/</code> ile karşılaştırır; seçtiklerinizi
          uygulayabilirsiniz (önce otomatik yedek alınır).</div>
        ${(rds.restores || []).map(r => `
          <div class="mem-row" style="display:flex;gap:6px;align-items:center">
            <span style="flex:1">📂 ${esc(r.name)}
              <br><small style="color:var(--text-dim)">${r.files} dosya · ${new Date(r.created * 1000).toLocaleString("tr-TR")}</small></span>
            <button class="rs-diff" data-name="${esc(r.name)}"
              style="background:none;border:1px solid var(--accent);color:var(--accent);border-radius:4px;padding:2px 8px;cursor:pointer;font-size:11px">Karşılaştır</button>
          </div>`).join("") || '<small style="color:var(--text-dim)">Açılmış geri yükleme klasörü yok.</small>'}
      </div>`;
    $("#bt-add").onclick = async () => {
      const name = $("#bt-name").value.trim() || "bot";
      const token = $("#bt-token").value.trim();
      const chat_id = $("#bt-chat").value.trim();
      if (!token || !chat_id) { toast("Token ve chat_id gerekli"); return; }
      const r = await api("/api/bots", {method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({name, token, chat_id})});
      if (r.ok !== false) { toast("🤖 Bot eklendi"); renderBotlar(); }
      else toast("Hata: " + JSON.stringify(r.detail || r));
    };
    $("#sn-add").onclick = async () => {
      const r = await api("/api/snapshots", {method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({name: $("#sn-name").value.trim()})});
      if (r.ok !== false) { toast("📸 Snapshot alındı"); renderBotlar(); }
      else toast("Hata: " + JSON.stringify(r.detail || r));
    };
    p.querySelectorAll(".bt-del").forEach(b => b.onclick = async () => {
      await api(`/api/bots/${b.dataset.id}`, {method: "DELETE"});
      renderBotlar();
    });
    p.querySelectorAll(".bt-toggle").forEach(b => b.onclick = async () => {
      await api(`/api/bots/${b.dataset.id}/toggle?enabled=${b.dataset.en}`,
                {method: "POST"});
      renderBotlar();
    });
    p.querySelectorAll(".bt-chat").forEach(b => b.onclick = async () => {
      const cid = prompt("Eklenecek chat_id (ikinci cihaz/grup):");
      if (!cid || !cid.trim()) return;
      const r = await api(`/api/bots/${b.dataset.id}/chats`, {method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({chat_id: cid.trim()})});
      if (r.ok !== false) { toast("chat_id eklendi"); renderBotlar(); }
      else toast("Eklenemedi: " + JSON.stringify(r.detail || r));
    });
    p.querySelectorAll(".bt-test").forEach(b => b.onclick = async () => {
      b.disabled = true;
      const r = await api(`/api/bots/${b.dataset.id}/test`, {method: "POST"});
      toast(r.ok ? "📨 Test mesajı gönderildi" : "Test başarısız");
      b.disabled = false;
    });
    p.querySelectorAll(".sn-del").forEach(b => b.onclick = async () => {
      await api(`/api/snapshots/${b.dataset.id}`, {method: "DELETE"});
      renderBotlar();
    });
    p.querySelectorAll(".sn-res").forEach(b => b.onclick = async () => {
      // önce diff — neyin değişeceğini göster
      let diffTxt = "";
      try {
        const df = await api(`/api/snapshots/${b.dataset.id}/diff`);
        if (df.unchanged) {
          toast("📸 Zaten güncel — değişiklik yok");
          return;
        }
        const parts = [];
        for (const [g, ch] of Object.entries(df.settings || {})) {
          const keys = Object.keys(ch);
          parts.push(`${g}: ${keys.slice(0, 3).join(", ")}${keys.length > 3 ? "…" : ""} (${keys.length} ayar)`);
        }
        for (const o of df.other || []) parts.push(o);
        diffTxt = `\n\nDeğişecekler:\n• ${parts.slice(0, 8).join("\n• ")}${parts.length > 8 ? `\n• … +${parts.length - 8} grup` : ""}`;
      } catch (e) {}
      if (!await uiConfirm("Snapshot geri yüklensin mi? Ayarlar, aktif model ve politika modu üzerine yazılır." + diffTxt, {danger:true})) return;
      const r = await api(`/api/snapshots/${b.dataset.id}/restore`, {method: "POST"});
      toast(r.ok ? `📸 Geri yüklendi: ${r.restored}` : "Hata");
      renderBotlar();
    });
    $("#bk-new")?.addEventListener("click", async () => {
      const r = await api("/api/backup", {method: "POST"});
      toast(r.ok ? `💾 Yedek: ${r.file} (${r.files} dosya)` : "Yedek hatası");
      renderBotlar();
    });
    p.querySelectorAll(".bk-res").forEach(b => b.onclick = async () => {
      if (!await uiConfirm("Yedek ayrı klasöre açılacak (mevcut veriye dokunulmaz). Devam?")) return;
      const r = await api(`/api/backups/${encodeURIComponent(b.dataset.name)}/restore`, {method: "POST"});
      toast(r.ok ? `💾 ${r.files} dosya → ${r.restored_to}` : "Hata");
    });
    p.querySelectorAll(".rs-diff").forEach(b => b.onclick = () =>
      restoreCompare(b.dataset.name));
  } catch (e) { if (panelAlive(g)) p.innerHTML = "Botlar/snapshot alınamadı: " + e; }
}

// geri yükleme sihirbazı — diff modalı + seçili dosyaları uygula
async function restoreCompare(name) {
  const d = await api(`/api/restores/${encodeURIComponent(name)}/diff`);
  const files = d.files || [];
  if (!files.length) { toast("Klasörde dosya yok"); return; }
  const badge = {yeni: "🆕 yeni", farklı: "✏️ farklı", aynı: "· aynı"};
  const rows = files.map((f, i) => `
    <label style="display:flex;gap:6px;align-items:center;padding:2px 0;font-size:12px;cursor:pointer">
      <input type="checkbox" class="rs-chk" data-i="${i}" ${f.status === "aynı" ? "" : "checked"}>
      <span style="flex:1;word-break:break-all">${escapeHtml(f.path)}
        <small style="color:var(--text-dim)">${Math.round((f.size || 0) / 1024)} KB${f.cur_size ? " · mevcut " + Math.round(f.cur_size / 1024) + " KB" : ""}</small></span>
      <span style="color:var(--text-dim);font-size:11px">${badge[f.status] || f.status}</span>
    </label>`).join("");
  const ov = document.createElement("div");
  ov.style.cssText = "position:fixed;inset:0;background:rgba(0,0,0,.55);" +
    "display:flex;align-items:center;justify-content:center;z-index:500";
  ov.innerHTML = `<div style="background:var(--bg-panel);border:1px solid var(--border);border-radius:12px;padding:16px;width:min(640px,94vw);max-height:82vh;display:flex;flex-direction:column">
    <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px">
      <b style="font-size:14px">♻️ ${escapeHtml(name)} — karşılaştırma</b>
      <button class="rs-x" style="background:none;border:none;color:var(--text-dim);cursor:pointer;font-size:16px">✕</button></div>
    <div class="rs-list" style="overflow:auto;flex:1;margin-bottom:10px">${rows}</div>
    <div style="display:flex;gap:8px;align-items:center">
      <button class="rs-all" style="background:none;border:1px solid var(--border);border-radius:4px;padding:3px 10px;cursor:pointer;font-size:12px">Tümünü seç</button>
      <button class="rs-none" style="background:none;border:1px solid var(--border);border-radius:4px;padding:3px 10px;cursor:pointer;font-size:12px">Hiçbirini</button>
      <span style="flex:1"></span>
      <button class="rs-go" class="btn-primary" style="background:var(--accent);color:#fff;border:none;border-radius:6px;padding:5px 14px;cursor:pointer;font-size:12px">Seçilenleri Uygula</button>
    </div>
    <div class="readonly-note" style="margin-top:8px">Uygulama öncesi otomatik yedek alınır; seçilmeyen dosyalara dokunulmaz.</div>
  </div>`;
  document.body.appendChild(ov);
  const close = () => ov.remove();
  ov.querySelector(".rs-x").onclick = close;
  ov.onclick = e => { if (e.target === ov) close(); };
  ov.querySelector(".rs-all").onclick = () =>
    ov.querySelectorAll(".rs-chk").forEach(c => c.checked = true);
  ov.querySelector(".rs-none").onclick = () =>
    ov.querySelectorAll(".rs-chk").forEach(c => c.checked = false);
  ov.querySelector(".rs-go").onclick = async () => {
    const paths = [...ov.querySelectorAll(".rs-chk:checked")]
      .map(c => files[+c.dataset.i].path);
    if (!paths.length) { toast("Dosya seçilmedi"); return; }
    if (!await uiConfirm(`${paths.length} dosya data/ üzerine kopyalanacak. Devam?`, {danger: true})) return;
    const r = await api(`/api/restores/${encodeURIComponent(name)}/apply`,
      {method: "POST", headers: {"Content-Type": "application/json"},
       body: JSON.stringify({paths})});
    toast(r.ok ? `♻️ ${r.copied.length} dosya uygulandı${r.skipped.length ? ` (${r.skipped.length} atlandı)` : ""}` : "Hata");
    close();
  };
}

// ---------- sosyal medya hesapları + paylaşım ----------
const SOCIAL_META = {
  instagram: {name: "Instagram", icon: "📸",
    hint: "Business/Creator hesap + bağlı Facebook Sayfası şart.",
    guide: [
      "Instagram uygulaması → Profil →_profesyonel hesaba geç_ (Business/Creator)",
      "Facebook'ta sayfanı bağla (hesap ayarları → Hesap türü)",
      "developers.facebook.com → Uygulama oluştur → Instagram Graph API ekle",
      "Graph API Explorer'da `instagram_basic` + `instagram_content_publish` + `pages_*` izinleriyle token üret",
      "Kısa ömürlü token'ı uzun ömürlüye çevir (60 gün) — ig_user_id'yi `/me/accounts` veya sayfa token'ıyla öğren",
    ]},
  youtube: {name: "YouTube", icon: "▶️",
    hint: "Google Cloud projesi + YouTube Data API v3.",
    guide: [
      "console.cloud.google.com → 'Proje oluştur' → APIs & Services → Library → 'YouTube Data API v3' → Etkinleştir",
      "APIs & Services → OAuth consent screen → External → uygulama adı yaz → 'Test kullanıcıları'na kendi Gmail'ini ekle (doğrulama gerekmez, kişisel kanal için yeterli)",
      "APIs & Services → Credentials → 'Create Credentials' → OAuth client ID → Desktop app → Client ID + Secret'i kopyala",
      "developers.google.com/oauthplayground → ⚙ dişli → 'Use your own OAuth credentials' → client bilgilerini yapıştır → youtube.upload + youtube.readonly kutularını işaretle → Authorize → Exchange → refresh_token'ı kopyala",
      "refresh_token + client_id + client_secret'i aşağıdaki kutulara yapıştır → Kaydet (otomatik test edilir)",
    ]},
  tiktok: {name: "TikTok", icon: "🎵",
    hint: "Varsayılan UPLOAD = taslak (audit'siz). Public için audit gerek.",
    guide: [
      "developers.tiktok.com → Login Kit + Content Posting API ürünlerini ekle",
      "OAuth 2.0 ile access_token + open_id al (token ~24 saat — yenileme ayrı iş)",
      "post_mode=upload → video kullanıcının TikTok uygulamasına taslak düşer",
      "post_mode=direct + privacy=public → Content Posting API audit onayı gerekir",
    ]},
};
const SOCIAL_FIELDS = {
  instagram: [
    {k: "ig_user_id", label: "IG User ID", req: 1},
    {k: "access_token", label: "Access Token (uzun ömürlü)", req: 1, secret: 1},
    {k: "profile_url", label: "Profil URL"},
  ],
  youtube: [
    {k: "refresh_token", label: "Refresh Token", req: 1, secret: 1},
    {k: "client_id", label: "Client ID", req: 1},
    {k: "client_secret", label: "Client Secret", req: 1, secret: 1},
    {k: "access_token", label: "Access Token (opsiyonel)", secret: 1},
    {k: "profile_url", label: "Kanal URL"},
  ],
  tiktok: [
    {k: "access_token", label: "Access Token", req: 1, secret: 1},
    {k: "open_id", label: "Open ID", req: 1},
    {k: "post_mode", label: "Gönderim modu",
     opts: [["upload", "UPLOAD — taslak (audit'siz)"],
            ["direct", "DIRECT — public (audit gerekir)"]]},
    {k: "privacy", label: "Gizlilik",
     opts: [["private", "SELF_ONLY (özel)"],
            ["friends", "Arkadaşlar"],
            ["public", "Herkese açık"]]},
    {k: "profile_url", label: "Profil URL"},
  ],
};

async function renderSosyal() {
  if (activeSec !== "sosyal") return;   // geç kalan render paneli ezmesin
  const p = $("#panel");
  const g = panelStart();
  p.innerHTML = '<div class="panel-section">Yükleniyor…</div>';
  try {
    const [st, accs, jr, dr] = await Promise.all([
      api("/api/social/status"), api("/api/social/accounts"),
      api("/api/journal?limit=400"),
      api("/api/social/drafts?status=taslak")]);
    if (!panelAlive(g)) return;
    const esc = escapeHtml;
    const pub = accs.accounts || accs || {};
    const today = (st.posts_today) || {};
    const posts = (jr.entries || []).filter(e => e.kind === "social")
      .slice(-8).reverse();
    const cards = Object.entries(SOCIAL_META).map(([pid, m]) => {
      const a = (st.accounts || {})[pid] || {};
      const info = pub[pid] || {};
      const fields = (SOCIAL_FIELDS[pid] || []).map(f => {
        const cur = info[f.k] || "";
        let ctrl;
        if (f.opts) {
          ctrl = `<select data-p="${pid}" data-k="${f.k}" style="flex:1;min-width:0;font-size:12px">` +
            `<option value="">— varsayılan —</option>` +
            f.opts.map(([v, l]) =>
              `<option value="${v}" ${String(cur) === v ? "selected" : ""}>${l}</option>`).join("") +
            `</select>`;
        } else {
          ctrl = `<input type="${f.secret ? "password" : "text"}" ` +
            `data-p="${pid}" data-k="${f.k}" value="${esc(cur)}" ` +
            `placeholder="${f.req ? "zorunlu" : "opsiyonel"}" ` +
            `autocomplete="off" style="flex:1;min-width:0;font-size:12px">`;
        }
        return `<div class="set-row" style="margin:3px 0">
          <div class="sl"><b style="font-size:11.5px">${f.label}${f.req ? " *" : ""}</b></div>${ctrl}</div>`;
      }).join("");
      const lim = (a.limits || {});
      const limTxt = lim.daily_upload_quota
        ? `günlük kota ~${lim.daily_upload_quota}`
        : lim.formats ? `format: ${(lim.formats || []).join(", ")}` : "";
      return `<div class="panel-section" style="border-left:3px solid ${a.configured ? "var(--ok, #4caf50)" : "var(--warn, #e0a050)"}">
        <h3>${m.icon} ${m.name}
          ${a.configured
            ? '<span style="color:var(--ok,#4caf50);font-size:12px">● bağlı</span>'
            : '<span style="color:var(--warn,#e0a050);font-size:12px">● bağlanmadı</span>'}
          <span style="float:right;font-size:11px;color:var(--text-dim)">bugün: ${today[pid] || 0}</span></h3>
        ${info.profile_url ? `<div style="margin:2px 0 6px"><a href="${esc(info.profile_url)}" target="_blank" rel="noopener" style="font-size:12px">${esc(info.profile_url)}</a></div>` : ""}
        <details style="margin-bottom:6px"><summary style="font-size:11px;color:var(--text-dim);cursor:pointer">Nasıl bağlanır?</summary>
          <ol style="font-size:11.5px;margin:4px 0 4px 18px">${(m.guide || []).map(g => `<li>${esc(g)}</li>`).join("")}</ol></details>
        <div class="readonly-note" style="margin-bottom:6px">${esc(m.hint)}${limTxt ? " · " + esc(limTxt) : ""}</div>
        ${fields}
        <div style="display:flex;gap:6px;margin-top:6px">
          <button class="sm-save btn-primary" data-p="${pid}" style="flex:1;font-size:11.5px">Kaydet</button>
          <button class="sm-test" data-p="${pid}" style="font-size:11.5px" title="Kayıtlı kimliği doğrula">Test</button>
          ${a.configured || info.profile_url ? `<button class="sm-del" data-p="${pid}" style="font-size:11.5px">Kaldır</button>` : ""}
        </div></div>`;
    }).join("");
    const postRows = posts.map(e => `
      <div class="mem-row"><b>${esc(e.summary || "")}</b>
        <br><small style="color:var(--text-dim)">${new Date((e.ts || 0) * 1000).toLocaleString("tr-TR")}</small></div>`).join("");
    // Taslak stüdyosu — İçerik Hattı'nın ürettiği, henüz
    // paylaşılmamış içerikler; düzenlenip platformlara gönderilir.
    const drafts = (dr.drafts || []).filter(d => d.status === "taslak");
    const draftCards = drafts.map(d => {
      const plats = (d.platforms || []).map(pl =>
        `<span style="font-size:10.5px;background:var(--bg3,#333);border-radius:8px;padding:1px 7px;margin-right:4px">${esc(pl)}</span>`).join("");
      const blocks = Object.entries(d.drafts || {}).map(([pl, dd]) => `
        <div style="margin:6px 0">
          <div style="font-size:11px;font-weight:600;color:var(--text-dim);margin-bottom:2px">${esc(pl)}${dd.note ? ` — <span style="font-weight:400">${esc(dd.note)}</span>` : ""}</div>
          ${dd.title ? `<input class="dr-title" data-d="${d.id}" data-p="${pl}" value="${esc(dd.title)}" placeholder="Başlık" style="width:100%;font-size:12px;margin-bottom:3px">` : ""}
          <textarea class="dr-text" data-d="${d.id}" data-p="${pl}" rows="4" style="width:100%;font-size:12px">${esc(dd.text || "")}</textarea>
        </div>`).join("");
      return `<div class="panel-section" style="border-left:3px solid var(--accent,#6ea8fe)">
        <h3 style="font-size:13px">📝 ${esc(d.topic || "(konusuz)")}
          <span style="float:right;font-size:10.5px;color:var(--text-dim)">${new Date((d.ts || 0) * 1000).toLocaleString("tr-TR")}</span></h3>
        <div style="margin-bottom:6px">${plats}</div>
        ${blocks}
        <div style="display:flex;gap:6px;margin-top:6px">
          <button class="dr-save" data-d="${d.id}" style="font-size:11.5px">Kaydet</button>
          <button class="dr-pub btn-primary" data-d="${d.id}" style="flex:1;font-size:11.5px">📣 Paylaş</button>
          <button class="dr-del" data-d="${d.id}" style="font-size:11.5px">Vazgeç</button>
        </div></div>`;
    }).join("");
    p.innerHTML = `
      <div class="panel-section"><h3>📣 Sosyal Medya</h3>
        <div class="readonly-note">Hesaplar bağlandıktan sonra sohbette
          "şunu Instagram'a at", "bu videoyu YouTube'a yükle" veya
          "içerik hattıyla post üret" diyebilirsin — her paylaşım
          onay ister ve günlüğe yazılır. Token'lar
          <code>data/social/accounts.json</code> altında saklanır.</div></div>
      ${cards}
      ${drafts.length ? `<div class="panel-section"><h3>📝 Taslaklar</h3>${draftCards}</div>` : ""}
      <div class="panel-section"><h3>🕘 Son Paylaşımlar</h3>
        ${postRows || '<small style="color:var(--text-dim)">Henüz paylaşım yok.</small>'}
      </div>`;
    p.querySelectorAll(".sm-save").forEach(b => b.onclick = async () => {
      const pid = b.dataset.p;
      const fields = {};
      p.querySelectorAll(`[data-p="${pid}"][data-k]`).forEach(el => {
        const v = el.value.trim();
        if (v) fields[el.dataset.k] = v;
      });
      if (!Object.keys(fields).length) { toast("Değişiklik yok"); return; }
      const r = await api(`/api/social/accounts/${pid}`, {method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({fields})});
      if (r.ok) { toast(`💾 ${SOCIAL_META[pid].name} kaydedildi`); renderSosyal(); }
      else toast("Hata: " + JSON.stringify(r.detail || r));
    });
    p.querySelectorAll(".sm-test").forEach(b => b.onclick = async () => {
      b.disabled = true; b.textContent = "…";
      const r = await api(`/api/social/accounts/${b.dataset.p}/verify`, {method: "POST"});
      toast(r.ok ? `✅ ${SOCIAL_META[b.dataset.p].name}: ${r.detail}` : `❌ ${r.detail}`);
      b.disabled = false; b.textContent = "Test";
    });
    p.querySelectorAll(".sm-del").forEach(b => b.onclick = async () => {
      if (!await uiConfirm(`${SOCIAL_META[b.dataset.p].name} hesabı kaldırılsın mı?`, {danger: true})) return;
      await api(`/api/social/accounts/${b.dataset.p}`, {method: "DELETE"});
      toast("Kaldırıldı"); renderSosyal();
    });
    // Taslak stüdyosu aksiyonları
    p.querySelectorAll(".dr-save").forEach(b => b.onclick = async () => {
      const did = b.dataset.d;
      const edits = {};
      p.querySelectorAll(`.dr-text[data-d="${did}"], .dr-title[data-d="${did}"]`)
        .forEach(el => {
          const pl = el.dataset.p;
          edits[pl] = edits[pl] || {};
          edits[pl][el.classList.contains("dr-title") ? "title" : "text"] = el.value;
        });
      if (!Object.keys(edits).length) { toast("Değişiklik yok"); return; }
      const r = await api(`/api/social/drafts/${did}/edit`, {method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({edits})});
      if (r.ok) toast("💾 Taslak kaydedildi");
      else toast("Hata: " + JSON.stringify(r.detail || r));
    });
    p.querySelectorAll(".dr-pub").forEach(b => b.onclick = async () => {
      if (!await uiConfirm("Taslak tüm platformlara paylaşılsın mı?", {danger: true})) return;
      b.disabled = true; b.textContent = "…";
      const r = await api(`/api/social/drafts/${b.dataset.d}/publish`, {method: "POST"});
      if (r.requires_approval) toast("⏳ Onay bekliyor — onay akışından onaylayın");
      else if (r.ok) toast("📣 Paylaşıldı");
      else toast("Hata: " + JSON.stringify(r.detail || r.results || r));
      renderSosyal();
    });
    p.querySelectorAll(".dr-del").forEach(b => b.onclick = async () => {
      if (!await uiConfirm("Taslak vazgeçilsin mi?", {danger: true})) return;
      await api(`/api/social/drafts/${b.dataset.d}/discard`, {method: "POST"});
      toast("Vazgeçildi"); renderSosyal();
    });
  } catch (e) { if (panelAlive(g)) p.innerHTML = "Sosyal medya alınamadı: " + e; }
}

async function updateNotifBadge() {
  try {
    const n = await api("/api/notifications?unread=true&limit=1");
    const b = $("#notif-badge");
    if (n.unread > 0) { b.style.display = ""; b.textContent = n.unread; }
    else b.style.display = "none";
  } catch (e) {}
}
async function maybeBriefBanner() {
  try {
    const today = new Date().toISOString().slice(0, 10);
    if (localStorage.getItem("briefDate") === today) return;
    const b = await api("/api/brief");
    if (!b.reply) return;
    localStorage.setItem("briefDate", today);
    const el = document.createElement("div");
    el.className = "brief-banner";
    const head = document.createElement("div");
    head.className = "brief-head";
    head.innerHTML = "☀️ Günün brifingi ";
    const x = document.createElement("button");
    x.textContent = "✕"; x.title = "Kapat";
    x.onclick = () => el.remove();
    head.appendChild(x);
    const body = document.createElement("div");
    body.className = "brief-body";
    body.textContent = b.reply;
    el.append(head, body);
    const msgs = $("#messages");
    if (msgs) msgs.prepend(el);
  } catch (e) { /* sessiz */ }
}
let notifyItems = [];
async function pollNotify() {
  try {
    const [q, c] = await Promise.all([
      api("/api/quarantine"),
      api("/api/tools/candidates?status=pending")]);
    notifyItems = [];
    const qp = (q.items || []).filter(x => x.verdict === "pending").length;
    if (qp) notifyItems.push({icon: "🛡", text: `Karantina: ${qp} onay bekliyor`, go: "karantina"});
    const cp = (c.items || []).length;
    if (cp) notifyItems.push({icon: "🔍", text: `Araç adayları: ${cp} karar bekliyor`, go: "yetenekler"});
    $("#notify-chip").style.display = notifyItems.length ? "" : "none";
    const b = $("#notify-count");
    b.style.display = notifyItems.length ? "" : "none";
    b.textContent = notifyItems.length;
    // rail rozeti — karar bekleyen iş sayısı (karantina + araç adayı)
    const rb = $("#rail-pend");
    if (rb) {
      rb.style.display = notifyItems.length ? "" : "none";
      rb.textContent = notifyItems.length;
    }
  } catch (e) {}
}
function renderNotifyMenu() {
  const m = $("#notify-menu");
  if (!notifyItems.length) {
    m.innerHTML = '<div class="notify-item" style="color:var(--text-dim)">Bekleyen bildirim yok</div>';
  } else {
    m.innerHTML = notifyItems.map((n, i) =>
      `<div class="notify-item" data-i="${i}"><span>${n.icon}</span><span>${escapeHtml(n.text)}</span></div>`).join("");
    m.querySelectorAll(".notify-item").forEach(el =>
      el.onclick = () => { m.classList.remove("open"); openSection(notifyItems[+el.dataset.i].go); });
  }
  m.classList.toggle("open");
}
// S16/F1 — yalnızca gerçekten kayıtlı SECTIONS anahtarları; S27/F13 —
// gizlenen rail bölümleri de palete eklenir (Q4 sözü).
const PAL_SECTIONS = [
  ["chat", "💬 Sohbet"], ["sohbetler", "🗨 Sohbetler"],
  ["durum", "📊 Canlı Durum"], ["modeller", "🧠 Modeller"],
  ["medya", "🎬 Medya"], ["projeler", "📁 Projeler"],
  ["ayarlar", "⚙ Ayarlar"], ["gunluk", "📜 Günlük"],
  ["karantina", "🛡 Karantina"], ["yetenekler", "🧩 Yetenekler"],
  ["profil", "👤 Profil"], ["bildirimler", "🔔 Bildirimler"],
  ["botlar", "🤖 Botlar"], ["sosyal", "📣 Sosyal"],
  ["isler", "🧭 Ajan Çalışmaları"], ["terminal", "⌨️ Terminal"],
];
let palItems = [], palSel = 0;

async function palOpen() {
  $("#palette-ov").classList.add("open");
  const q = $("#palette-q");
  q.value = ""; q.focus();
  // Bölümler kullanım sıklığına göre sıralanır (jc_sec_usage) —
  // kararlı sıralama: eşitlikte özgün PAL_SECTIONS sırası korunur.
  let _usage = {};
  try { _usage = JSON.parse(localStorage.getItem("jc_sec_usage") || "{}"); }
  catch (_) {}
  palItems = PAL_SECTIONS.map(([sec, label]) =>
    ({label, hint: "bölüm", u: _usage[sec] || 0,
      run: () => openSection(sec)}))
    .sort((a, b) => b.u - a.u);
  // Gizlenen bölümler rail'de yok — paletten ulaşılabilir kalır.
  try {
    const hidden = JSON.parse(localStorage.getItem("jc_rail_hidden") || "[]");
    const labels = new Map(PAL_SECTIONS);
    hidden.filter(s => labels.has(s)).forEach(s => palItems.push({
      label: `${labels.get(s)} (gizli)`, hint: "bölüm",
      run: () => openSection(s)}));
  } catch (e) { /* bozuk localStorage — yoksay */ }
  palItems.push({label: "+ Yeni sohbet", hint: "eylem",
    run: () => { openSection("sohbetler"); setTimeout(() => $("#conv-new")?.click(), 300); }});
  // N7/Q2 — ayar şeması + capabilities + yeni eylemler
  if (typeof uxPaletteActions === "function") {
    uxPaletteActions().forEach(a => palItems.push({label: a.title, hint: a.hint, run: a.run}));
  }
  // N7 — ayar şeması + capabilities'den türetilen eylemler
  try {
    const [st, caps] = await Promise.all([api("/api/settings"), api("/api/capabilities")]);
    const schema = st.schema || st.values_schema || {};
    Object.entries(schema).slice(0, 8).forEach(([grp, fields]) => {
      const first = Array.isArray(fields) ? fields[0] : null;
      palItems.push({label: `⚙️ Ayar: ${grp}`, hint: "ayar",
        run: () => { openSection("ayarlar"); setTimeout(() => {
          const el = first && document.querySelector(`[data-key="${first.key}"]`);
          el?.scrollIntoView?.({block: "center"});
        }, 250); }});
    });
    (caps.slash_commands || []).slice(0, 12).forEach(c => {
      const name = typeof c === "string" ? c : (c.cmd || c.name || "");
      if (!name) return;
      palItems.push({label: name, hint: "komut",
        run: () => { openSection("chat"); $("#input").value = name; $("#input").focus(); }});
    });
  } catch (e) { /* palet statik eylemlerle çalışmaya devam eder */ }
  // eylemler
  palItems.push({label: "✉ Mesaja odaklan", hint: "eylem",
    run: () => openSection("chat")});
  palItems.push({label: "🖼 Görsel ekle", hint: "eylem",
    run: () => $("#file-input").click()});
  palItems.push({label: "🌓 Tema değiştir", hint: "eylem",
    run: () => $("#theme-toggle").click()});
  palItems.push({label: "⏳ Bekleyen onaylar", hint: "eylem",
    run: () => openSection("chat")});
  palItems.push({label: "💾 Hemen yedek al", hint: "eylem",
    run: async () => {
      try {
        const r = await api("/api/backup", {method: "POST"});
        toast(r.ok !== false ? "💾 Yedek alındı" : "Yedekleme başarısız");
      } catch (e) { toast("Yedekleme hatası: " + e); }
    }});
  palItems.push({label: "🔄 Sayfayı yenile", hint: "eylem",
    run: () => location.reload()});
  palItems.push({label: "🔔 Son bildirimler", hint: "eylem",
    run: () => alert(toastHistory.length
      ? toastHistory.slice(-10).map((n, i) =>
          `${i + 1}. ${new Date(n.ts).toLocaleTimeString("tr-TR")} — ${n.t}`).join("\n")
      : "Henüz bildirim yok")});
  for (const [mv, ml] of [["yasak", "🔒 Mod: Yasak"],
                          ["kisitli", "🟡 Mod: Kısıtlı"],
                          ["serbest", "🟢 Mod: Serbest"]])
    palItems.push({label: ml, hint: "mod",
      run: async () => {
        await api("/api/policy/mode", {method: "POST",
          headers: {"Content-Type": "application/json"},
          body: JSON.stringify({mode: mv})});
        $("#mode-select").value = mv;
        refreshStatus();
      }});
  // modeller — aktif model değiştirme
  try {
    const md = await api("/api/models");
    const cur = md.active_model;
    for (const m of (md.models || md.items || [])) {
      if (!m.enabled) continue;
      palItems.push({label: `🤖 ${m.name}${m.name === cur ? " (aktif)" : ""}`,
        hint: "model",
        run: async () => {
          await api("/api/models/active", {method: "POST",
            headers: {"Content-Type": "application/json"},
            body: JSON.stringify({model_id: m.id})});
          toast("🤖 Aktif model: " + m.name);
          refreshStatus();
        }});
    }
  } catch (e) {}
  // projeler — hızlı geçiş (Ctrl+1..9'un palet karşılığı)
  try {
    const pr = await api("/api/projects");
    for (const p of (pr.projects || []).filter(x => !x.archived).slice(0, 12))
      palItems.push({label: `📁 ${p.name}`, hint: "proje",
        run: () => {
          const sel = $("#project-select");
          if (sel) {
            sel.value = p.id;
            sel.dispatchEvent(new Event("change"));
          }
          if (typeof updateProjChip === "function") updateProjChip();
          toast("📁 Proje: " + p.name);
        }});
  } catch (e) {}
  // son ajan çalışmaları — runs paneline atlama
  try {
    const ar = await api("/api/agentruns?limit=8");
    for (const r of (ar.runs || []))
      palItems.push({label: `🧭 ${(r.message || "").slice(0, 50)}`,
        hint: "run:" + (r.status || ""),
        run: () => openSection("isler")});
  } catch (e) {}
  // kısayol referansı
  for (const [k, d] of [["Ctrl+K", "Komut paleti"], ["Alt+1..9", "Panel geçişi"],
                       ["Ctrl+1..9", "Proje geçişi"], ["Enter", "Mesaj gönder"],
                       ["Shift+Enter", "Alt satır"], ["Tab", "Komut tamamla"],
                       ["?", "Kısayol yardımı"], ["Esc", "Menüyü kapat"],
                       ["Ctrl+F5", "Sayfayı yenile"]])
    palItems.push({label: `${k} — ${d}`, hint: "kısayol", run: () => {}});
  try {
    const d = await api("/api/conversations");
    for (const c of (d.items || []))
      palItems.push({label: "🗨 " + c.title, hint: "sohbet",
        run: () => openConversation(c.id)});
  } catch (e) {}
  palSel = 0; palRender("");
}
function palClose() { $("#palette-ov").classList.remove("open"); }
function palRender(filter) {
  const f = filter.toLowerCase();
  const shown = palItems.map((it, i) => ({it, i}))
    .filter(x => !f || x.it.label.toLowerCase().includes(f));
  const list = $("#palette-list");
  list.innerHTML = "";
  shown.forEach((x, k) => {
    const el = document.createElement("div");
    el.className = "pal-item" + (k === palSel ? " sel" : "");
    el.innerHTML = `<span>${escapeHtml(x.it.label)}</span><small>${x.it.hint}</small>`;
    el.onclick = () => { palClose(); x.it.run(); };
    list.appendChild(el);
  });
  palItems._shown = shown;
}
let csIndex = -1, csMatches = [];
let _csArchTimer = null, _csArchSeq = 0;
function csRun(dir) {
  const q = ($("#conv-search-q").value || "").toLowerCase().trim();
  if (!q) {
    csMatches = []; $("#conv-search-n").textContent = "";
    _csArchClose(); return;
  }
  csMatches = [...messages.querySelectorAll(".msg")]
    .filter(m => (m.dataset.full || "").toLowerCase().includes(q));
  csIndex = csMatches.length ? (csIndex + dir + csMatches.length) % csMatches.length : -1;
  $("#conv-search-n").textContent = csMatches.length
    ? `${csIndex + 1}/${csMatches.length}` : "eşleşme yok";
  if (csIndex >= 0) {
    const el = csMatches[csIndex];
    el.scrollIntoView({behavior: "smooth", block: "center"});
    el.style.outline = "2px solid var(--accent-warm)";
    setTimeout(() => el.style.outline = "", 1200);
  }
  _csArchSearch(q);
}
// Konuşma-içi arama tamamlayıcısı — DOM yalnızca yüklü mesajları tarar;
// aktif sohbette FTS5 arşivi TÜM geçmişi tarar (sayfalama öncesi dahil).
function _csArchClose() {
  const box = $("#conv-search-arch");
  if (box) { box.classList.remove("open"); box.innerHTML = ""; }
}
function _csArchSearch(q) {
  const box = $("#conv-search-arch");
  if (!box) return;
  clearTimeout(_csArchTimer);
  if (q.length < 3 || !activeConvId) { _csArchClose(); return; }
  _csArchTimer = setTimeout(async () => {
    const seq = ++_csArchSeq;
    try {
      const r = await api("/api/archive/search?q=" +
        encodeURIComponent(q) + "&limit=5&conversation_id=" +
        encodeURIComponent(activeConvId));
      if (seq !== _csArchSeq) return;   // daha yeni sorgu var
      const items = r.items || [];
      box.innerHTML = items.map((m, i) =>
        `<div class="cs-arch-item" data-i="${i}">` +
        `<span style="color:var(--accent)">${escapeHtml((m.content || "").slice(0, 110))}</span>` +
        `<small style="color:var(--text-dim)"> · ${m.role} · ` +
        `${new Date(m.ts * 1000).toLocaleDateString("tr-TR")}</small></div>`
      ).join("") || '<div class="cs-arch-item"><small style="color:var(--text-dim)">Arşivde de sonuç yok</small></div>';
      box.classList.add("open");
      box.querySelectorAll(".cs-arch-item[data-i]").forEach(el =>
        el.onclick = () => {
          const m = items[+el.dataset.i];
          const needle = (m.content || "").slice(0, 40).toLowerCase();
          const hit = [...messages.querySelectorAll(".msg")]
            .find(x => (x.dataset.full || "").toLowerCase()
              .includes(needle));
          _csArchClose();
          if (hit) {
            hit.scrollIntoView({behavior: "smooth", block: "center"});
            hit.style.outline = "2px solid var(--accent-warm)";
            setTimeout(() => hit.style.outline = "", 1500);
          } else {
            toast("Bu mesaj yüklü değil — '↑ Daha eski mesajlar' ile getirin");
          }
        });
    } catch (e) { /* sessiz */ }
  }, 400);
}
let termHistory = JSON.parse(localStorage.getItem("jc_term_hist") || "[]");
let termBusy = false;

function renderTerminal() {
  if (activeSec !== "terminal") return;   // geç kalan render paneli ezmesin
  const p = $("#panel");
  const _scrollKeep = p.scrollTop;
  p.innerHTML = `
    <div class="panel-section"><h3>Terminal</h3>
      <div class="readonly-note">Komutlar RUN_COMMAND politika kapısından geçer;
        kısıtlı modda onay istenir. Silme komutları engellenir —
        <code>delete_path</code> kullanın.</div>
      <div id="term-out" style="max-height:50vh;overflow-y:auto;
        background:var(--bg);border:1px solid var(--border);
        border-radius:8px;padding:8px;font-family:var(--mono,monospace);
        font-size:12px;white-space:pre-wrap;word-break:break-all"></div>
      <div style="display:flex;gap:6px;margin-top:8px">
        <input id="term-in" placeholder="komut yazın… (Enter)"
          style="flex:1;padding:7px 9px;border-radius:8px;
          border:1px solid var(--border);background:var(--bg);
          color:var(--text);font-family:var(--mono,monospace);font-size:12px"
          ${termBusy ? "disabled" : ""}>
        <button id="term-run" class="btn-primary"
          style="padding:7px 12px" ${termBusy ? "disabled" : ""}>▶</button>
        <button id="term-clear" class="btn-ghost"
          style="padding:7px 10px">✕</button>
      </div>
    </div>`;
  requestAnimationFrame(() => { p.scrollTop = _scrollKeep; });
  const out = $("#term-out");
  termHistory.slice(-80).forEach(e => {
    const d = document.createElement("div");
    d.innerHTML = e.ok
      ? `<span style="color:var(--accent)">❯ ${escapeHtml(e.cmd)}</span>\n${escapeHtml(e.out)}`
      : `<span style="color:var(--danger,#e06c75)">❯ ${escapeHtml(e.cmd)}</span>\n${escapeHtml(e.out || e.err || "hata")}`;
    out.appendChild(d);
  });
  out.scrollTop = out.scrollHeight;
  const inp = $("#term-in");
  const run = async () => {
    const cmd = inp.value.trim();
    if (!cmd || termBusy) return;
    termBusy = true; inp.disabled = true; $("#term-run").disabled = true;
    inp.value = "";
    const d = document.createElement("div");
    d.innerHTML = `<span style="color:var(--accent)">❯ ${escapeHtml(cmd)}</span>\n<span style="color:var(--text-dim)">çalışıyor…</span>`;
    out.appendChild(d); out.scrollTop = out.scrollHeight;
    try {
      const r = await api("/api/tools/call", {
        method: "POST", headers: {"Content-Type": "application/json"},
        body: JSON.stringify({tool: "run_command", command: cmd}),
      });
      const data = r.data || {};
      termHistory.push({cmd, ok: !!r.ok,
        out: (data.output || data.error || JSON.stringify(r)).slice(0, 8000),
        err: data.error});
      localStorage.setItem("jc_term_hist",
        JSON.stringify(termHistory.slice(-200)));
      d.innerHTML = r.ok
        ? `<span style="color:var(--accent)">❯ ${escapeHtml(cmd)}</span>\n${escapeHtml(data.output || "(çıktı yok)")}${data.returncode ? `\n<span style="color:var(--danger,#e06c75)">[exit ${data.returncode}]</span>` : ""}`
        : `<span style="color:var(--danger,#e06c75)">❯ ${escapeHtml(cmd)}</span>\n${escapeHtml(data.error || "komut reddedildi/onay gerekli")}`;
    } catch (e) {
      d.innerHTML = `<span style="color:var(--danger,#e06c75)">❯ ${escapeHtml(cmd)}</span>\n${escapeHtml(String(e))}`;
    }
    termBusy = false; inp.disabled = false;
    $("#term-run").disabled = false; inp.focus();
    out.scrollTop = out.scrollHeight;
  };
  inp.onkeydown = e => { if (e.key === "Enter") run(); };
  $("#term-run").onclick = run;
  $("#term-clear").onclick = () => {
    termHistory = []; localStorage.removeItem("jc_term_hist");
    out.innerHTML = ""; inp.focus();
  };
  setTimeout(() => inp.focus(), 50);
}

// ---------- giriş ekranı ----------
async function loadProactive() {
  try {
    const r = await api("/api/proactive");
    const strip = $("#pro-strip"), tx = $("#pro-text");
    const lines = (r.lines || []).filter(Boolean);
    const today = new Date().toISOString().slice(0, 10);
    if (!lines.length || localStorage.getItem("pro-dismiss") === today) {
      strip.style.display = "none";
      return;
    }
    strip.style.display = "flex";
    tx.textContent = lines.join("   ·   ");
  } catch (_) {}
}

// ---------- ajan çalışmaları (zaman çizelgesi) ----------
const RUN_ICON = {running: "🔄", done: "✅", failed: "❌",
                  interrupted: "⏸", resumed: "↻"};

async function renderIsler() {
  if (activeSec !== "isler") return;   // geç kalan render paneli ezmesin
  const p = $("#panel");
  const g = panelStart();
  p.innerHTML = '<div class="panel-section">Yükleniyor…</div>';
  // Otonomi özeti — onay kalıpları + otonomi günlüğü + son testler.
  // Üç istek bağımsız; biri patlarsa bölüm kısmi çizilir.
  const [autonomyD, patternsD, testsD, traceD] = await Promise.allSettled([
    api("/api/autonomy-log?limit=12"),
    api("/api/approval-patterns"),
    api("/api/testwatch?limit=5"),
    api("/api/trace-stats"),
  ]);
  if (!panelAlive(g)) return;
  const esc = escapeHtml;
  const autonomy = autonomyD.status === "fulfilled" ? autonomyD.value : null;
  const patterns = patternsD.status === "fulfilled" ? patternsD.value : null;
  const tests = testsD.status === "fulfilled" ? testsD.value : null;
  const trace = traceD.status === "fulfilled" ? traceD.value : null;
  let autHtml = "";
  if (autonomy || patterns || tests || trace) {
    const patLines = [];
    if (patterns) {
      patLines.push(`<div><b>${patterns.patterns || 0}</b> onay kalıbı · ` +
        `<b>${patterns.trusted || 0}</b> güvenilir ` +
        `(otomatik-geçiş adayı) · oturum güveni: ` +
        `${patterns.session_trust ? "🟢 açık" : "⚪ kapalı"}</div>`);
      for (const [key, v] of (patterns.items || []).slice(0, 4))
        patLines.push(`<div style="color:var(--text-dim)">· ${esc(key)} — ` +
          `${v.a ?? 0} onay / ${v.r ?? 0} red</div>`);
    }
    const autLines = ((autonomy?.entries) || []).slice(-6).map(e =>
      `<div style="color:var(--text-dim)">· ${esc((e.summary || e.kind || "").slice(0, 90))}</div>`).join("");
    const testLines = ((tests?.runs) || []).map(r => {
      const when = r.ts ? new Date(r.ts * 1000).toLocaleString("tr-TR",
        {day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit"}) : "";
      return `<div>· ${r.ok ? "✅" : "❌"} ${esc((r.summary || "?").slice(0, 90))} <small style="color:var(--text-dim)">${when} · ${esc(r.root || "")}</small></div>`;
    }).join("");
    const traceLine = trace && trace.turns ?
      `<div style="margin-top:4px"><b>Karar izi</b> — son ${trace.turns} tur: ` +
      (trace.routes || []).map(([k, v]) => `${k}×${v}`).join(" · ") +
      ` — sağlık 🟢${trace.health?.ok || 0} 🟡${trace.health?.warn || 0} 🔴${trace.health?.bad || 0}</div>` : "";
    autHtml = `<div class="panel-section"><h3>🤖 Otonomi</h3>
      <div class="readonly-note">Sistemin kendi kararları — otomatik
        onaylar, sağlık uyarıları, arka plan testleri.</div>
      ${patLines.join("")}${autLines}${testLines ||
        '<div style="color:var(--text-dim)">Henüz otomatik test kaydı yok.</div>'}
      ${traceLine}
    </div>`;
  }
  try {
    const d = await api("/api/agentruns?limit=200");
    if (!panelAlive(g)) return;
    const esc = escapeHtml;
    const fmtDur = ms => ms == null ? "" :
      ms >= 60000 ? `${(ms / 60000).toFixed(1)} dk` : `${(ms / 1000).toFixed(0)} sn`;
    const allRuns = d.runs || [];
    const lim = window._runsAll ? allRuns.length : 25;
    const shown = allRuns.slice(0, lim);
    const rows = shown.map(r => {
      const dur = (r.ended_at && r.created_at)
        ? fmtDur((r.ended_at - r.created_at) * 1000) : "";
      const when = r.created_at
        ? new Date(r.created_at * 1000).toLocaleString("tr-TR",
            {day: "2-digit", month: "2-digit", hour: "2-digit",
             minute: "2-digit"}) : "";
      return `
      <div class="mem-row ir-row" data-rid="${esc(r.id)}" style="cursor:pointer">
        <span style="flex:1">${RUN_ICON[r.status] || "•"} ${esc((r.message || "").slice(0, 90))}
          <br><small style="color:var(--text-dim)">${esc(r.model || "")}
          ${dur ? " · " + dur : ""} · ${when}
          ${(r.progress || []).length ? " · " + r.progress.length + " adım" : ""}</small></span>
      </div>`;
    }).join("");
    const runsMoreHtml = allRuns.length > shown.length
      ? `<button id="ir-more" style="margin-top:8px;width:100%;font-size:12px">
           Daha fazla göster (${allRuns.length - shown.length} kayıt)</button>` : "";
    p.innerHTML = autHtml + `
      <div class="panel-section"><h3>🧭 Ajan Çalışmaları</h3>
        <div class="readonly-note">Her ajan turunun adım zaman
          çizelgesi — hangi araç ne kadar sürdü. Satıra tıkla.</div>
        ${rows || '<small style="color:var(--text-dim)">Kayıt yok.</small>'}
        ${runsMoreHtml}
      </div>`;
    const irm = $("#ir-more");
    if (irm) irm.onclick = () => { window._runsAll = true; renderIsler(); };
    p.querySelectorAll(".ir-row").forEach(el =>
      el.onclick = () => islerDetail(el.dataset.rid));
  } catch (e) {
    if (panelAlive(g)) p.innerHTML = "Çalışmalar alınamadı: " + e;
  }
}

async function islerDetail(rid) {
  const d = await api(`/api/agentruns/${encodeURIComponent(rid)}`);
  const tl = d.timeline || {};
  const steps = tl.steps || [];
  const maxMs = Math.max(1, ...steps.map(s => s.duration_ms || 0));
  const esc = escapeHtml;
  const statusTxt = {done: "✅ bitti", failed: "❌ hata",
                     running: "🔄 sürüyor", interrupted: "⏸ kesildi",
                     resumed: "↻ sürdürüldü"}[d.status] || d.status;
  const rows = steps.map(s => {
    const w = Math.max(2, Math.round((s.duration_ms || 0) / maxMs * 100));
    const stColor = {done: "var(--accent)", failed: "var(--danger)",
                     skipped: "var(--text-dim)",
                     cancelled: "var(--text-dim)"}[s.status]
                   || "var(--accent)";
    return `<div style="margin:5px 0">
      <div style="display:flex;gap:6px;font-size:12px">
        <span style="flex:1">${esc(s.label || s.tool || "adım")}
          <small style="color:var(--text-dim)">${esc(s.tool || "")}</small></span>
        <span style="color:var(--text-dim)">${fmtMs(s.duration_ms)}</span>
      </div>
      <div style="background:var(--bg-input,#1a1a1a);border-radius:3px;height:6px;margin-top:2px">
        <div style="width:${w}%;background:${stColor};height:100%;border-radius:3px"></div>
      </div>
      ${s.detail ? `<div style="font-size:11px;color:var(--text-dim);margin-top:1px">${esc(String(s.detail).slice(0, 160))}</div>` : ""}
    </div>`;
  }).join("");
  detailModal(`🧭 ${esc((d.message || "").slice(0, 60))}`,
    `<div style="margin-bottom:8px;color:var(--text-dim);font-size:12px">
      ${statusTxt} · ${steps.length} adım · toplam ${fmtMs(tl.elapsed_ms)}
      ${d.error ? `<br>⚠ ${esc(d.error)}` : ""}</div>
     <div style="max-height:55vh;overflow:auto">${rows || "Adım kaydı yok."}</div>`);
}

function fmtMs(ms) {
  if (ms == null) return "—";
  return ms >= 60000 ? `${(ms / 60000).toFixed(1)} dk`
                    : `${(ms / 1000).toFixed(1)} sn`;
}
