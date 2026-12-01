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
      ? (j.uptime_seconds >= 3600
          ? `${Math.floor(j.uptime_seconds / 3600)}sa ${Math.floor(j.uptime_seconds % 3600 / 60)}dk`
          : j.uptime_seconds >= 60
            ? `${Math.floor(j.uptime_seconds / 60)}dk`
            : `${Math.floor(j.uptime_seconds)}sn`)
      : "?";
    const first = (j.first_activity_ts || j.born_ts)
      ? new Date((j.first_activity_ts || j.born_ts) * 1000)
          .toLocaleDateString("tr-TR") : "?";
    const t = j.tests || {};
    // Testler — son koşu + tam-süit sağlığı. Mini/hedefli koşular
    // sayılmaz; kırmızı = yalnız tam süitte fail olan koşular,
    // yeşil seri = üst üste yeşil tam-süit sayısı.
    const tl = t.last;
    const suiteTxt = t.full_runs
      ? ` · ${t.full_runs} tam süit` +
        (t.green_streak ? ` · ${t.green_streak} yeşil seri`
                        : ` · ${t.full_red || 0} kırmızı`)
      : "";
    const testTxt = tl && tl.total != null
      ? `son koşu ${tl.passed}/${tl.total} ✓${tl.failed ? ` (${tl.failed}✗)` : ""}` +
        `${tl.ts ? " · " + new Date(tl.ts * 1000).toLocaleString("tr-TR",
          {day: "2-digit", month: "2-digit", hour: "2-digit",
           minute: "2-digit"}) : ""}` +
        suiteTxt
      : (t.runs ? `${t.passed}/${t.total} ✓ (${t.failed}✗, ${t.runs} koşu)`
                : "kayıt yok");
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
      const achAll = ch.achievements || [];
      const achUp = achAll.filter(a => a.unlocked);
      const achLast = [...achUp].sort((a, b) => (b.ts || 0) - (a.ts || 0))
        .slice(0, 3).map(a => a.name).filter(Boolean);
      const xpCap = ch.day_cap && ch.day_xp >= ch.day_cap;
      return `<div class="kv"><span>Karakter</span><b>${escapeHtml(ch.level || "?")}
        · ${ch.xp ?? 0}${ch.next_xp ? `/${ch.next_xp}` : ""} XP${ch.next_level ? ` → ${escapeHtml(ch.next_level)} (%${pct})` : " · maks"}</b></div>
        <div style="height:5px;background:var(--bg-2);border-radius:3px;margin:3px 0 6px;overflow:hidden">
          <div style="width:${pct}%;height:100%;background:var(--accent)"></div></div>
        <div class="kv"><span>Form</span><b style="color:${formCol}">${ch.form ?? "?"}/100
          ${ch.day_xp != null ? ` · bugün ${ch.day_xp}/${ch.day_cap ?? "?"} XP${xpCap ? " (tavan)" : ""}` : ""}</b></div>
        ${gates ? `<div class="kv"><span>Seviye kilitleri</span><b>${gates} özellik henüz kapalı</b></div>` : ""}
        ${achAll.length ? `<div class="kv" style="align-items:flex-start"><span>Başarımlar</span>
          <b>${achUp.length}/${achAll.length} rozet${achLast.length ? `<br><small style="color:var(--text-dim);font-weight:400">${achLast.map(escapeHtml).join(" · ")}</small>` : ""}</b></div>` : ""}`;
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
        <div class="kv"><span>Son açılış</span><b>${up}</b></div>
        <div class="kv"><span>İlk aktivite</span><b>${first}</b></div>
        <div class="kv"><span>Kod tabanı</span><b>${(j.loc || 0).toLocaleString("tr-TR")} satır${j.loc_peak && j.loc_peak > j.loc ? ` · zirve ${(j.loc_peak).toLocaleString("tr-TR")}` : ""}</b></div>
        <div class="kv"><span>Kod üretimi</span><b>+${(j.code_stats?.added || 0).toLocaleString("tr-TR")} yazılan · −${(j.code_stats?.removed || 0).toLocaleString("tr-TR")} silinen</b></div>
        <div class="kv"><span>Testler</span><b>${testTxt}</b></div>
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
// ---------- bildirimler: kind haritası + satır yardımcıları ----------
const _NT_KIND = {
  reminder:  ["⏰", "#7aa2f7"], agent:     ["🤖", "#bb9af7"],
  approval:  ["🔐", "#f7768e"], briefing:  ["☀️", "#e0af68"],
  condition: ["⚙️", "#7dcfff"], checkpoint:["⏸", "#9ece6a"],
  system:    ["🔧", "#565f89"], info:      ["🔔", "#565f89"],
  test:      ["🧪", "#565f89"], social:    ["📣", "#73daca"],
  video:     ["🎬", "#bb9af7"], media:     ["🎬", "#bb9af7"],
  security:  ["🛡", "#f7768e"], watch:     ["📁", "#7dcfff"],
};
const _notKindMeta = k => _NT_KIND[k] || ["🔔", "#565f89"];
// önem skoru: 2 = kritik (onay/ajan/güvenlik/hata kalıbı),
// 1 = dikkat (aksiyon doğuran türler), 0 = ikincil
const _notImp = n => {
  const k = n.kind || "info";
  const txt = `${n.title || ""} ${n.body || ""}`;
  if (["approval", "agent", "security"].includes(k) ||
      /hata|başarısız|failed|error|kırıldı|reddedildi/i.test(txt))
    return 2;
  if (["reminder", "condition", "checkpoint", "briefing",
       "media", "video", "social"].includes(k)) return 1;
  return 0;
};
// benzer-bildirim gruplama anahtarı — aynı kind + başlık kalıbı
// (rakamlar normalize) ardışık gelirse tek satırda katlanır
const _notStem = n => `${n.kind || "info"}|` +
  String(n.title || "").replace(/\d+/g, "#")
    .replace(/\s+/g, " ").trim().slice(0, 60).toLowerCase();
// göreli zaman — "2sa 14dk sonra" / "3g önce" / "dün"
function _notRel(iso) {
  if (!iso) return "";
  const diff = new Date(iso).getTime() - Date.now();
  const abs = Math.abs(diff), fut = diff > 0;
  const d = Math.floor(abs / 86400000);
  const h = Math.floor((abs % 86400000) / 3600000);
  const m = Math.floor((abs % 3600000) / 60000);
  let s;
  if (d >= 1) s = `${d}g${h ? ` ${h}sa` : ""}`;
  else if (h >= 1) s = `${h}sa${m ? ` ${m}dk` : ""}`;
  else s = `${Math.max(1, m)}dk`;
  return fut ? `${s} sonra` : `${s} önce`;
}
// son 24s bildirim saatlik grafiği — journal saat grafiğiyle aynı
// 'saat önce' bucket düzeni (index 0 = içinde bulunulan saat)
function _notGraphHtml(h) {
  if (!h || !h.buckets || !h.buckets.length) return "";
  const max = Math.max(1, ...h.buckets);
  const bars = h.buckets.slice().reverse().map((c, i) => {
    const ago = h.buckets.length - 1 - i;
    const hh = Math.max(c ? 3 : 1, Math.round(36 * c / max));
    const col = ago === 0 ? "var(--accent)" : "var(--border)";
    return `<div title="${ago === 0 ? "bu saat" : ago + "s önce"}: ${c} bildirim" ` +
      `style="flex:1;display:flex;flex-direction:column;justify-content:flex-end;height:36px">` +
      `<div style="height:${hh}px;background:${col};border-radius:1px 1px 0 0"></div></div>`;
  }).join("");
  return `<div style="display:flex;gap:1px;align-items:flex-end;margin:6px 0 2px" title="Son 24 saat — soldan sağa">${bars}</div>` +
    `<small style="color:var(--text-dim)">${h.total || 0} bildirim / 24s · ${h.unread || 0} okunmamış</small>`;
}
// hatırlatma satırı simgesi — eylem/tür bazlı
const _REM_ICON = {agent: "🤖", video: "🎬", chain: "📊",
                   content: "📰", briefing: "☀️", weather: "🌦"};
const _remIcon = r => {
  const s = r.schedule || {};
  if (s.action && _REM_ICON[s.action]) return _REM_ICON[s.action];
  if (s.briefing) return "☀️";
  if (s.weather) return "🌦";
  return "⏰";
};
// tek bildirim satırı HTML'i — gruplama ve bağlama ortak
function _notRowHtml(n, esc) {
  if (n.id) (window._notifMap = window._notifMap || {})[n.id] = n;
  const [ki, kc] = _notKindMeta(n.kind);
  const imp = _notImp(n);
  const important = ["approval", "agent"].includes(n.kind);
  const star = imp === 2 ? "🔴" : imp === 1 ? "★" : "";
  // başlık zaten aynı ikonla başlıyorsa kind ikonunu ekleme —
  // "🛡 🛡 Watch…" çiftleme oluyordu
  const _titleRaw = String(n.title || "").trimStart();
  const kiPrefix = _titleRaw.startsWith(ki) ? "" : ki + " ";
  return `
  <div class="mem-row nt-row" data-nid="${n.id || ""}" data-kind="${esc(n.kind || "")}" data-imp="${imp}" style="${n.read ? "opacity:.55" : ""};border-left:3px solid ${kc};padding-left:6px${important && !n.read ? ";background:rgba(247,118,142,.06)" : ""}">
    <b>${n.read ? "" : "🔵 "}${star ? star + " " : ""}${kiPrefix}${esc(n.title || "Bildirim")}</b>
    ${n.id ? `<button class="nt-del" data-nid="${n.id}" title="Bildirimi sil"
      style="background:none;border:none;color:var(--text-dim);cursor:pointer;font-size:11px">✕</button>` : ""}
    <div class="nt-body" style="display:none;margin-top:4px">
      <small style="color:var(--text-dim);white-space:pre-wrap">${esc(n.body || "")}</small>
      <br><small style="color:var(--text-dim)">${new Date(n.ts*1000).toLocaleString("tr-TR")}${n.kind ? ` · ${esc(n.kind)}` : ""}${n.muted ? " · 🔕 susturulmuş" : ""}</small>
      ${n.kind === "reminder" ? `<br><button class="nt-goto" style="margin-top:4px;font-size:11px">💬 Sohbete git</button>` : ""}
    </div>
  </div>`;
}
// ardışık aynı-kalıp bildirimleri tek satırda katla (seri iş
// bildirim selini önler); grup açılınca üyeler kendi satırlarıyla gelir
function _notListHtml(list, esc) {
  const q = (window._notQ || "").toLowerCase();
  const kf = window._notKindF || "";
  const impf = window._notImpF || "";
  const items = [];
  for (const n of list) {
    const stem = _notStem(n);
    const last = items[items.length - 1];
    if (last && last.grp && last.stem === stem &&
        last.grp.length < 25) {
      last.grp.push(n);
    } else if (last && !last.grp && last.stem === stem) {
      items[items.length - 1] = {stem, grp: [last.n, n]};
    } else {
      items.push({stem, n});
    }
  }
  return items.filter(it => {
    const ns = it.grp || [it.n];
    return ns.some(n =>
      (!kf || (n.kind || "info") === kf) &&
      (!impf || String(_notImp(n)) === impf) &&
      (!q || `${n.title || ""} ${n.body || ""}`
        .toLowerCase().includes(q)));
  }).map(it => {
    if (!it.grp) return _notRowHtml(it.n, esc);
    const first = it.grp[0];
    const [ki, kc] = _notKindMeta(first.kind);
    const latest = it.grp[it.grp.length - 1];
    const members = it.grp.map(n => _notRowHtml(n, esc)).join("");
    const _gTitle = String(first.title || "").trimStart();
    const _gKi = _gTitle.startsWith(ki) ? "" : ki + " ";
    return `
    <div class="mem-row nt-grp" data-stem="${esc(it.stem)}" style="border-left:3px solid ${kc};padding-left:6px;cursor:pointer">
      <b>📦 ${_gKi}${esc(first.title || "Bildirim")} <small style="color:var(--text-dim)">×${it.grp.length} benzer — en yeni: ${new Date(latest.ts*1000).toLocaleString("tr-TR")}</small></b>
      <div class="nt-grp-body" style="display:none;margin-top:4px">${members}</div>
    </div>`;
  }).join("");
}
// bildirim satırlarına olay bağlama — ilk render ve sunucu
// araması sonrası ortak (nt-row/nt-del/nt-goto/contextmenu)
function _bindNotRows(root) {
  root.querySelectorAll(".nt-grp").forEach(g => g.onclick = e => {
    if (e.target.closest(".nt-del") || e.target.closest(".nt-row")) return;
    const body = g.querySelector(".nt-grp-body");
    if (body) body.style.display =
      body.style.display === "none" ? "" : "none";
  });
  root.querySelectorAll(".nt-row").forEach(r => r.onclick = async e => {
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
  root.querySelectorAll(".nt-del").forEach(b => b.onclick = async e => {
    e.stopPropagation();
    const nid = b.dataset.nid;
    if (!nid) return;
    const r = await api(`/api/notifications/${encodeURIComponent(nid)}`,
                        {method: "DELETE"});
    const err = apiErr(r);
    if (err) { toast("❌ " + escapeHtml(err)); return; }
    updateNotifBadge(); renderBildirimler();
  });
  root.querySelectorAll(".nt-goto").forEach(b => b.onclick = e => {
    e.stopPropagation();
    openSection("chat");
  });
  // sağ tık menüsü — kopyala/oku/yol/onay/sustur/onarım/sil
  root.querySelectorAll(".nt-row").forEach(row =>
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
      // hata/başarısız kalıbı → onarım kuyruğuna tek tık
      if (/hata|başarısız|failed|error|kırıldı/i.test(full)) {
        items.push({icon: "🛠", label: "Onarım kuyruğuna at",
          fn: async () => {
            if (!await uiConfirm("Bu bildirim onarım kuyruğuna eklensin mi?\n\nGece vardiyası düzeltmeyi dener; sonuç sabah brifinginde raporlanır.", {okText: "Kuyruğa ekle"})) return;
            const r = await api("/api/repair-queue", {method: "POST",
              headers: {"Content-Type": "application/json"},
              body: JSON.stringify({
                prompt: `Bildirim kaynaklı hata: ${full.slice(0, 300)}`,
                reason: "bildirim sağ tık"})});
            const err = apiErr(r);
            toast(err ? "❌ " + escapeHtml(err)
                      : "✓ Onarım kuyruğunda — sabah brifinginde raporlar");
          }});
      }
      // tür → ilgili panel derin bağlantısı
      const _NT_SEC = {media: "medya", video: "medya",
                       agent: "durum", system: "durum",
                       condition: "durum", checkpoint: "durum",
                       security: "durum", watch: "durum",
                       social: "sosyal", briefing: "bildirimler"};
      const sec = _NT_SEC[n.kind];
      if (sec && sec !== "bildirimler") {
        items.push({icon: "▸", label: `Paneli aç: ${sec}`,
          fn: () => openSection(sec)});
      }
      // başlık kalıbını sustur — tekrar eden gürültülü bildirimler
      const stem = String(n.title || "").replace(/\d+/g, "#")
        .replace(/\s+/g, " ").trim().slice(0, 60);
      items.push({icon: "🔕", label: "Bu başlığı sustur",
        fn: async () => {
          const r = await api("/api/notifications/muted",
                              {method: "POST",
            headers: {"Content-Type": "application/json"},
            body: JSON.stringify({pattern: stem})});
          toast(apiErr(r) ? "Susturulamadı: " + apiErr(r)
                          : "🔕 Başlık kalıbı susturuldu — akışa yazılmaya devam eder");
          renderBildirimler();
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
}

// ---------- bildirimler: hatırlatmalar + bildirim akışı ----------
async function renderBildirimler() {
  if (activeSec !== "bildirimler") return;   // geç kalan render paneli ezmesin
  const p = $("#panel");
  const g = panelStart();
  window._editRid = null;
  p.innerHTML = '<div class="panel-section">Yükleniyor…</div>';
  try {
    const [rem, notif, notifHours, mutedP] = await Promise.all([
      api("/api/reminders"), api("/api/notifications"),
      api("/api/notifications/hours?hours=24").catch(() => null),
      api("/api/notifications/muted").catch(() => ({patterns: []}))]);
    if (!panelAlive(g)) return;
    const esc = escapeHtml;
    // yoklama imzası + tam liste — 60sn poll ve sunucu araması kullanır
    window._notBase = notif.notifications || [];
    window._bildSig = JSON.stringify([
      notif.unread, window._notBase.length,
      window._notBase[0]?.id,
      (rem.reminders || []).map(x =>
        x.id + (x.enabled === false ? "p" : "a") +
        (x.last_fired || 0)).join(","),
      (rem.missed_ids || []).join(",")]);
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
    const _missed = new Set(rem.missed_ids || []);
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
      schDesc(r).toLowerCase().includes(remQ)).map(r => {
      const missed = _missed.has(r.id);
      const neverFired = r.enabled !== false && !r.last_fired &&
        r.created && (Date.now() / 1000 - r.created) > 7 * 86400;
      const _onceDone = (r.schedule || {}).type === "once" &&
        r.last_fired && !r.next_fire;
      const nf = r.next_fire
        ? `${new Date(r.next_fire).toLocaleString("tr-TR")}` +
          ` <small style="color:var(--text-dim)">(${_notRel(r.next_fire)})</small>`
        : (_onceDone ? "— <small style='color:var(--text-dim)'>ateşlendi</small>"
                     : "—");
      return `
      <div class="mem-row" data-rid="${r.id}" style="display:flex;gap:6px;align-items:center${missed ? ";background:rgba(224,92,92,.07)" : ""}">
        <span style="flex:1">${r.enabled === false ? "⏸" : _remIcon(r)} ${esc(r.text)}
          ${missed ? `<span title="Vakti geçti — elle çalıştırılabilir" style="color:#e05c5c">⚠</span>` : ""}
          ${neverFired ? `<span title="7+ gündür hiç ateşlenmedi" style="color:var(--text-dim)">· hiç?</span>` : ""}
          <br><small style="color:var(--text-dim)">${esc(schDesc(r))} · sonraki: ${nf}</small></span>
        ${missed ? `<button class="nr-btn nr-fire nt-fire" data-id="${r.id}" title="Şimdi çalıştır (vakti geçmişti)">⏵</button>` : ""}
        ${(r.schedule||{}).action === "agent" ? `<button class="nr-btn nt-run" data-id="${r.id}" title="Şimdi çalıştır">▶</button>` : ""}
        <button class="nr-btn nt-toggle" data-id="${r.id}" data-en="${r.enabled === false ? 1 : 0}"
          title="${r.enabled === false ? "Aç" : "Kapat"}">${r.enabled === false ? "▶" : "⏸"}</button>
        <button class="nr-btn nr-del nt-del" data-id="${r.id}" title="Sil">✕</button>
      </div>`;
    }).join("");
    const notLimit = (window._notifLimit = window._notifLimit || 5);
    const _notQ = (window._notQ || "").toLowerCase();
    const _notKindF = window._notKindF || "";
    const _notImpF = window._notImpF || "";
    // gösterilen liste: sunucu araması aktifse onun sonucu, değilse
    // ilk `notLimit` kayıt (daha fazlası nt-more ile açılır)
    const _notSource = window._notServer ||
      (notif.notifications || []).slice(0, notLimit);
    const notRows = _notListHtml(_notSource, esc) ||
      '<small style="color:var(--text-dim)">Bu filtreye uyan bildirim yok.</small>';
    const notTotal = (notif.notifications || []).length;
    const _streamTs = (notif.notifications || [])[0]?.ts;
    const _streamAge = _streamTs
      ? `akış ${_notRel(new Date(_streamTs * 1000).toISOString())}` : "";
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
        ` · ${_notKindMeta(k)[0]}${c}`).join("") : "";
    // tekrar eden başlık kalıbı uyarısı — susturma sağ tıkta
    const _stemFreq = {};
    (notif.notifications || []).forEach(n => {
      if ((n.ts || 0) < _not24) return;
      const s = _notStem(n);
      _stemFreq[s] = (_stemFreq[s] || 0) + 1;
    });
    const _hotStem = Object.entries(_stemFreq)
      .filter(([, c]) => c >= 3).sort((a, b) => b[1] - a[1])[0];
    const _repeatHint = _hotStem ?
      `<div class="readonly-note">⚠ "${esc((_hotStem[0].split("|")[1] || "").slice(0, 50))}"
        son 24s'de ${_hotStem[1]} kez — sağ tık → "Bu başlığı sustur"</div>` : "";
    // saatlik akış grafiği + susturulmuş kalıplar + export
    const _notGraph = _notGraphHtml(notifHours);
    const _mutedHtml = (mutedP.patterns || []).length ?
      `<div style="display:flex;gap:4px;flex-wrap:wrap;margin-bottom:6px">` +
      `<small style="color:var(--text-dim);align-self:center">🔕 susturulmuş:</small>` +
      (mutedP.patterns || []).map(pt =>
        `<button class="nt-unmute" data-pat="${esc(pt)}" title="Susturmayı kaldır"
          style="font-size:11px;background:none;border:1px solid var(--border);border-radius:10px;padding:1px 8px;cursor:pointer;color:var(--text-dim)">${esc(pt.length > 28 ? pt.slice(0, 28) + "…" : pt)} ✕</button>`).join("") +
      `</div>` : "";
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
          <select id="nr-tpl" title="Hazır şablon — alanları doldurur"
            style="flex:0 0 auto;max-width:150px">
            <option value="">⚡ şablon…</option>
            <option value="|daily|09:00|">Günlük 09:00</option>
            <option value="|weekly|18:00|4">Haftalık Cuma 18:00</option>
            <option value="|yearly|09:00|">Yıllık 09:00</option>
            <option value="|once|09:00|">Tek sefer 09:00</option>
            <option value="|briefing|08:00|">Brifing 08:00</option>
            <option value="|weather|07:30|">Hava 07:30</option>
          </select>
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
      <div class="panel-section"><h3>🔔 Son Bildirimler
        <small style="color:var(--text-dim);font-weight:normal">${esc(_daySummary)}${_streamAge ? ` · ${esc(_streamAge)}` : ""}</small></h3>
        ${_notGraph}
        ${_mutedHtml}
        ${_repeatHint}
        <div class="nt-hbtns" style="display:flex;gap:6px;margin-bottom:6px;flex-wrap:wrap">
          ${notif.unread ? `<button id="nr-read" title="Tüm okunmamışları okundu işaretle (${notif.unread})" style="flex:1 1 45%">✓ okundu (${notif.unread})</button>` : ""}
          ${(notif.notifications || []).some(n => n.read) ? `<button id="nt-clear-read" title="Yalnızca okunmuş bildirimleri sil" style="flex:1 1 45%">🧹 okunmuşları sil</button>` : ""}
          ${(notif.notifications || []).length ? `<button id="nt-clear" title="Tüm bildirimleri sil" style="flex:1 1 45%">🧹 tümünü temizle</button>` : ""}
          <button id="nt-test" title="Test bildirimi gönder" style="flex:0 0 auto">🔔 test</button>
          <button id="nt-export" title="Tüm akışı JSON indir" style="flex:0 0 auto">⬇</button>
        </div>
        <div style="display:flex;gap:6px;margin-bottom:6px;flex-wrap:wrap">
          <input id="nt-q" placeholder="🔎 bildirim ara (sunucuda)…" value="${esc(window._notQ || "")}" style="flex:2 1 140px;min-width:120px;font-size:12px">
          <select id="nt-kind" style="flex:1 1 120px;min-width:110px">
            <option value="">tüm türler</option>
            ${[...new Set((notif.notifications || []).map(n => n.kind || "info"))].sort().map(k =>
              `<option value="${esc(k)}"${k === _notKindF ? " selected" : ""}>${_notKindMeta(k)[0]} ${esc(k)}</option>`).join("")}
          </select>
          <select id="nt-imp" title="Önem filtresi" style="flex:0 0 auto">
            <option value=""${_notImpF === "" ? " selected" : ""}>tüm önem</option>
            <option value="crit"${_notImpF === "crit" ? " selected" : ""}>🔴 kritik</option>
          </select>
        </div>
        <div id="nt-list">${notRows}</div>
        <button id="nt-back" style="margin-top:6px;width:100%;font-size:11.5px;display:${window._notServer ? "" : "none"}">↩ Tüm akışa dön</button>
        ${!window._notServer && notTotal > notLimit && !_notQ ? `<button id="nt-more" style="margin-top:6px;width:100%;font-size:11.5px">Daha fazlasını göster (${notTotal - notLimit})</button>` : ""}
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
    // hatırlatma araması — satırları yerinde gizler, yeniden çizmez
    const rq = $("#nr-q");
    if (rq) rq.oninput = () => {
      window._remQ = rq.value;
      const q = rq.value.trim().toLowerCase();
      p.querySelectorAll(".mem-row[data-rid]").forEach(row => {
        row.style.display = !q || row.textContent.toLowerCase().includes(q)
          ? "" : "none";
      });
    };
    // bildirim listesi tazeleme — #nt-list'i yeniden kurar,
    // arama/kind/önem filtreleri korunur; odak sadece nt-q'da
    // kalabilir (o da debounce'lu sunucu araması yapar)
    const _notRefresh = () => {
      const lst = $("#nt-list"); if (!lst) return;
      const src = window._notServer ||
        (window._notBase || []).slice(0, window._notifLimit || 5);
      lst.innerHTML = _notListHtml(src, escapeHtml) ||
        '<small style="color:var(--text-dim)">Bu filtreye uyan bildirim yok.</small>';
      _bindNotRows(lst);
    };
    window._notRefresh = _notRefresh;
    // nt-q → sunucuda tam metin arama (300 kayıtlık akışın tamamı);
    // 2 karakterden kısa sorguda istemci tarafı filtre yeterli
    const nq = $("#nt-q"), nk = $("#nt-kind"), ni = $("#nt-imp");
    let _ntQTimer = null;
    if (nq) nq.oninput = () => {
      window._notQ = nq.value;
      clearTimeout(_ntQTimer);
      _ntQTimer = setTimeout(async () => {
        const q = nq.value.trim();
        try {
          window._notServer = q.length >= 2
            ? ((await api(`/api/notifications?q=${encodeURIComponent(q)}&limit=300`))
               .notifications || null)
            : null;
        } catch (_) { window._notServer = null; }
        _notRefresh();
        const bk = $("#nt-back");
        if (bk) bk.style.display = window._notServer ? "" : "none";
      }, 350);
    };
    const _filtNot = () => {
      window._notKindF = nk ? nk.value : "";
      window._notImpF = ni ? ni.value : "";
      _notRefresh();
    };
    if (nk) nk.onchange = _filtNot;
    if (ni) ni.onchange = _filtNot;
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
    // özniteliğine göre doğru uca gider. Bildirim satırlarındaki
    // .nt-del _bindNotRows tarafından bağlanır (sunucu araması
    // sonrası da çalışması için ayrı fonksiyonda).
    p.querySelectorAll(".nt-del[data-id]").forEach(b => b.onclick = async e => {
      e.stopPropagation();
      const rid = b.dataset.id;
      if (!rid) return;
      const r = await api(`/api/reminders/${encodeURIComponent(rid)}`,
                          {method: "DELETE"});
      const err = apiErr(r);
      if (err) { toast("❌ " + escapeHtml(err)); return; }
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
    // kaçan hatırlatıcıyı elle ateşle
    p.querySelectorAll(".nt-fire").forEach(b => b.onclick = async e => {
      e.stopPropagation();
      const r = await api(`/api/reminders/${b.dataset.id}/fire-now`,
                          {method: "POST"});
      const err = apiErr(r);
      toast(err ? "❌ " + escapeHtml(err) : "⏵ Hatırlatıcı ateşlendi");
      renderBildirimler();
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
    // bildirim satırları — tıkla/sağ tık/sil bağlama ortak fonksiyonda
    // (sunucu araması #nt-list'i yeniden kurunca da çalışır)
    _bindNotRows(p);
    // akış export — 300 kayıtlık tamamı JSON
    const nxe = $("#nt-export");
    if (nxe) nxe.onclick = async () => {
      try {
        const d = await api("/api/notifications/export");
        const blob = new Blob([JSON.stringify(d, null, 2)],
                              {type: "application/json"});
        const a = document.createElement("a");
        a.href = URL.createObjectURL(blob);
        a.download = "marjio-bildirimler-" +
          new Date().toISOString().slice(0, 10) + ".json";
        a.click();
        URL.revokeObjectURL(a.href);
        toast("Bildirim akışı indirildi");
      } catch (e) { toast("Dışa aktarılamadı: " + e); }
    };
    // susturulmuş kalıp çipleri — tıkla kaldır
    p.querySelectorAll(".nt-unmute").forEach(b => b.onclick = async () => {
      await api(`/api/notifications/muted/${encodeURIComponent(b.dataset.pat)}`,
                {method: "DELETE"});
      renderBildirimler();
    });
    // sunucu aramasından tüm akışa dön
    const nbk = $("#nt-back");
    if (nbk) nbk.onclick = () => {
      window._notServer = null; window._notQ = "";
      renderBildirimler();
    };
    // hazır şablon — formu doldurur (metin kullanıcıya kalır)
    const ntpl = $("#nr-tpl");
    if (ntpl) ntpl.onchange = () => {
      const v = ntpl.value;
      if (!v) return;
      const [type, time, extra] = v.slice(1).split("|");
      $("#nr-type").value = type;
      $("#nr-time").value = time;
      $("#nr-extra").value = extra || "";
      ntpl.value = "";
      $("#nr-text").focus();
    };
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
  return ov;
}

// ---------- botlar & snapshot'lar ----------
async function renderBotlar() {
  if (activeSec !== "botlar") return;   // geç kalan render paneli ezmesin
  const p = $("#panel");
  const g = panelStart();
  p.innerHTML = '<div class="panel-section">Yükleniyor…</div>';
  try {
    const [bd, sd, bkp, rds, bst, sto, jr] = await Promise.all([
      api("/api/bots"), api("/api/snapshots"), api("/api/backups"),
      api("/api/restores"), api("/api/bots/status"), api("/api/storage"),
      api("/api/journal?limit=300")]);
    if (!panelAlive(g)) return;
    const esc = escapeHtml;
    const _bstMap = {};
    (bst.bots || []).forEach(s => { _bstMap[s.id] = s; });
    const _agoS = ts => {
      if (!ts) return "hiç";
      const d = Date.now() / 1000 - ts;
      if (d < 60) return "az önce";
      if (d < 3600) return `${Math.floor(d / 60)}dk önce`;
      if (d < 86400) return `${Math.floor(d / 3600)}sa önce`;
      return `${Math.floor(d / 86400)}g önce`;
    };
    const _botBadge = b => {
      const s = _bstMap[b.id];
      if (!s) return `<small style="color:var(--text-dim)">durum yok</small>`;
      if (s.last_error) return `<small style="color:#e05c5c" title="${esc(s.last_error)}">🔴 ${esc(s.last_error.slice(0, 40))}</small>`;
      if (s.mode === "webhook") return `<small style="color:#4caf7d" title="Webhook aktif — son güncelleme ${_agoS(s.last_update)}">🟢 webhook · ${_agoS(s.last_update)}</small>`;
      if (!s.poller_alive) return `<small style="color:#e0a05c" title="Polling işçisi çalışmıyor">🟠 poller kapalı</small>`;
      return `<small style="color:#4caf7d" title="Son yoklama ${_agoS(s.last_poll)} · ${s.updates} güncelleme">🟢 dinliyor · son mesaj ${_agoS(s.last_update)}</small>`;
    };
    const botRows = (bd.bots || []).map(b => {
      const chats = b.chat_ids && b.chat_ids.length ? b.chat_ids : [b.chat_id];
      return `
      <div class="mem-row" style="display:flex;gap:6px;align-items:center;flex-wrap:wrap">
        <span style="flex:1;min-width:180px">${b.enabled === false ? "⏸" : "🤖"} ${esc(b.name)}
          <br><small style="color:var(--text-dim)">${_botBadge(b)} · token …${esc(String(b.token || "").slice(-6))} · ${chats.length} sohbet</small></span>
        <button class="bt-chat" data-id="${b.id}" title="chat_id ekle"
          style="background:none;border:1px solid var(--border);border-radius:4px;padding:2px 6px;cursor:pointer">＋chat</button>
        <button class="bt-reset" data-id="${b.id}" title="Birincil sohbetin konuşma bağlamını sıfırla"
          style="background:none;border:1px solid var(--border);border-radius:4px;padding:2px 6px;cursor:pointer">↺</button>
        <button class="bt-test" data-id="${b.id}" title="Test mesajı gönder"
          style="background:none;border:1px solid var(--border);border-radius:4px;padding:2px 6px;cursor:pointer">📨</button>
        <button class="bt-toggle" data-id="${b.id}" data-en="${b.enabled === false ? 1 : 0}"
          style="background:none;border:1px solid var(--border);border-radius:4px;padding:2px 6px;cursor:pointer">${b.enabled === false ? "▶" : "⏸"}</button>
        <button class="bt-del" data-id="${b.id}"
          style="background:none;border:none;color:var(--text-dim);cursor:pointer">✕</button>
        <div style="flex-basis:100%;display:flex;gap:4px;flex-wrap:wrap">
          ${chats.map(c => `
            <span class="mem-row" style="display:inline-flex;gap:4px;align-items:center;padding:2px 6px;font-size:11px">
              💬 ${esc(c)}
              <button class="bt-rchat" data-id="${b.id}" data-cid="${esc(c)}" title="Bu sohbeti whitelist'ten çıkar"
                style="background:none;border:none;color:var(--text-dim);cursor:pointer;padding:0 2px">✕</button>
              <button class="bt-rconv" data-id="${b.id}" data-cid="${esc(c)}" title="Bu sohbetin konuşmasını sıfırla"
                style="background:none;border:none;color:var(--text-dim);cursor:pointer;padding:0 2px">↺</button>
            </span>`).join("")}
        </div>
      </div>`;
    }).join("");
    const _botEvents = (jr.entries || [])
      .filter(e => e.kind === "bot").slice(0, 8);
    const _botLogHtml = _botEvents.length ? `
      <div class="readonly-note" style="margin-top:6px">Son bot olayları:
        ${_botEvents.map(e => `<div style="font-size:11px;padding:1px 0">
          <span style="color:var(--text-dim)">${new Date((e.ts || 0) * 1000).toLocaleTimeString("tr-TR")}</span>
          ${esc(String(e.summary || "").slice(0, 90))}</div>`).join("")}
      </div>` : "";
    const _SN_KEY_TR = {settings: "ayarlar", active_model: "model",
      policy_mode: "politika", bots: "botlar", mcp: "mcp",
      reminders: "hatırlatıcı", customtools: "araçlar"};
    const snapRows = (sd.snapshots || []).map(s => `
      <div class="mem-row sn-row" data-sn="${esc((s.name + " " + (s.note || "")).toLowerCase())}" style="display:flex;gap:6px;align-items:center;flex-wrap:wrap">
        <span style="flex:1;min-width:160px">📸 ${esc(s.name)}
          ${s.note ? `<small style="color:var(--accent)">— ${esc(s.note)}</small>` : ""}
          <br><small style="color:var(--text-dim)">${new Date((s.ts || 0) * 1000).toLocaleString("tr-TR")}
          ${(s.keys || []).map(k => `<span style="border:1px solid var(--border);border-radius:8px;padding:0 5px;font-size:10px">${esc(_SN_KEY_TR[k] || k)}</span>`).join(" ")}</small></span>
        <a class="sn-exp" data-id="${s.id}" href="/api/snapshots/${s.id}/export" title="JSON olarak indir"
          style="border:1px solid var(--border);border-radius:4px;padding:2px 6px;font-size:11px;text-decoration:none;color:var(--text)">⬇</a>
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
          <input id="bt-token" type="password" placeholder="bot token" style="flex:2;min-width:140px">
          <input id="bt-chat" placeholder="chat_id" style="flex:1;min-width:90px">
          <button id="bt-add" class="btn-primary">Ekle</button>
        </div>
        ${botRows || '<small style="color:var(--text-dim)">Kayıtlı bot yok.</small>'}
        ${_botLogHtml}
      </div>
      <div class="panel-section"><h3>📸 Durum Snapshot'ları</h3>
        <div class="readonly-note">Ayarlar + aktif model + politika modu
          anlık kaydedilir; geri yükleme onay ister.</div>
        <div style="display:flex;gap:6px;margin:8px 0;flex-wrap:wrap">
          <input id="sn-name" placeholder="snapshot adı (opsiyonel)" style="flex:1;min-width:110px">
          <input id="sn-note" placeholder="not (opsiyonel)" style="flex:1;min-width:90px">
          <button id="sn-add" class="btn-primary">Şimdi Al</button>
          <button id="sn-kurt" title="Değişiklik öncesi kurtarma noktası"
            style="background:none;border:1px solid var(--border);border-radius:6px;padding:4px 8px;cursor:pointer;font-size:11px">🛡 öncesi</button>
          <label title="Export edilmiş snapshot JSON'unu içe aktar"
            style="border:1px solid var(--border);border-radius:6px;padding:4px 8px;cursor:pointer;font-size:11px">⇪ içe aktar
            <input id="sn-imp" type="file" accept=".json" style="display:none"></label>
        </div>
        <input id="sn-q" placeholder="🔎 snapshot ara…" value="${esc(window._snQ || "")}" style="width:100%;box-sizing:border-box;margin-bottom:6px;font-size:12px">
        ${(sd.snapshots || []).length >= (sd.max || 50) ? `<div class="readonly-note" style="color:#e0a05c">⚠ En fazla ${sd.max || 50} snapshot tutulur — yenisi en eskiyi siler.</div>` : ""}
        ${snapRows || '<small style="color:var(--text-dim)">Snapshot yok.</small>'}
      </div>
      <div class="panel-section"><h3>💾 data/ Yedekleme</h3>
        <div class="readonly-note">Tüm kullanıcı verisi zip olarak
          <code>data/backups/</code> altına alınır. Geri yükleme mevcut
          veriye DOKUNMAZ — ayrı klasöre açar, siz taşırsınız.</div>
        ${(bkp.backups || []).length ? `<div class="readonly-note">Son yedek: ${_agoS((bkp.backups[0].created || 0))} · toplam ${(bkp.backups || []).length}${(sto.backup_fails || 0) >= 2 ? ` · <b style="color:#e05c5c">⚠ ${sto.backup_fails} ardışık hata</b>` : ""}</div>` : ""}
        ${(() => { const tot = (sto.backups_mb || 0) + (sto.restores_mb || 0);
          return tot > 0 ? `<div class="readonly-note" style="font-size:11px">Disk: 💾 ${sto.backups_mb}MB yedek · ♻️ ${sto.restores_mb}MB/${sto.restore_dirs} restore klasörü · 📸 ${sto.snapshots_kb}KB snapshot</div>` : ""; })()}
        <div style="display:flex;gap:6px;margin:8px 0">
          <button id="bk-new" class="btn-primary">Şimdi Yedekle</button>
        </div>
        ${(bkp.backups || []).map(b => `
          <div class="mem-row" style="display:flex;gap:6px;align-items:center">
            <span style="flex:1">${esc(b.name)}
              <br><small style="color:var(--text-dim)">${b.size_mb} MB · ${new Date(b.created * 1000).toLocaleString("tr-TR")}</small></span>
            <a href="/api/backups/${encodeURIComponent(b.name)}/download"
              style="border:1px solid var(--border);border-radius:4px;padding:2px 8px;font-size:11px;text-decoration:none;color:var(--text)">İndir</a>
            <button class="bk-ver" data-name="${esc(b.name)}" title="Zip bütünlüğünü doğrula"
              style="background:none;border:1px solid var(--border);border-radius:4px;padding:2px 6px;cursor:pointer;font-size:11px">🧪</button>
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
              <br><small style="color:var(--text-dim)">${r.files} dosya · ${new Date(r.created * 1000).toLocaleString("tr-TR")}${(() => { const age = Date.now() / 1000 - (r.created || 0);
                return age > 7 * 86400 ? ` · <b style="color:#e0a05c">${Math.floor(age / 86400)}g — eski</b>` : ""; })()}</small></span>
            <button class="rs-diff" data-name="${esc(r.name)}"
              style="background:none;border:1px solid var(--accent);color:var(--accent);border-radius:4px;padding:2px 8px;cursor:pointer;font-size:11px">Karşılaştır</button>
            <button class="rs-del" data-name="${esc(r.name)}" title="Klasörü sil"
              style="background:none;border:none;color:var(--text-dim);cursor:pointer">✕</button>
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
    $("#sn-kurt")?.addEventListener("click", async () => {
      const nm = `kurtarma-${new Date().toLocaleString("tr-TR").replace(/[.:]/g, "-")}`;
      const r = await api("/api/snapshots", {method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({name: nm})});
      toast(r.ok !== false ? `🛡 Kurtarma noktası: ${nm}` : "Hata");
      renderBotlar();
    });
    $("#sn-imp")?.addEventListener("change", async e => {
      const f = e.target.files && e.target.files[0];
      if (!f) return;
      try {
        const j = JSON.parse(await f.text());
        const data = j.data || j;
        const r = await api("/api/snapshots/import", {method: "POST",
          headers: {"Content-Type": "application/json"},
          body: JSON.stringify({name: j.name || f.name.replace(/\.json$/, ""),
                                data})});
        toast(r.ok !== false ? "⇪ Snapshot içe aktarıldı" : "İçe aktarma hatası");
        renderBotlar();
      } catch (err) { toast("Dosya okunamadı: " + err); }
      e.target.value = "";
    });
    $("#sn-add").onclick = async () => {
      const r = await api("/api/snapshots", {method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({name: $("#sn-name").value.trim(),
                              note: $("#sn-note")?.value.trim() || ""})});
      if (r.ok !== false) { toast("📸 Snapshot alındı"); renderBotlar(); }
      else toast("Hata: " + JSON.stringify(r.detail || r));
    };
    $("#sn-q")?.addEventListener("input", e => {
      window._snQ = e.target.value;
      const q = e.target.value.trim().toLowerCase();
      p.querySelectorAll(".sn-row").forEach(r => {
        r.style.display = !q || (r.dataset.sn || "").includes(q)
          ? "flex" : "none";
      });
    });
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
      b.disabled = true; b.textContent = "…";
      const r = await api(`/api/bots/${b.dataset.id}/test?summary=1`, {method: "POST"});
      toast(r.ok ? `📨 Özet gönderildi (${r.chats || "?"} sohbet)` : "Test başarısız");
      b.disabled = false; b.textContent = "📨";
    });
    p.querySelectorAll(".bt-rchat").forEach(b => b.onclick = async () => {
      if (!await uiConfirm(`chat_id ${b.dataset.cid} whitelist'ten çıkarılsın mı?`)) return;
      const r = await api(`/api/bots/${b.dataset.id}/chats/${encodeURIComponent(b.dataset.cid)}`,
                          {method: "DELETE"});
      if (r.ok !== false) { toast("chat_id çıkarıldı"); renderBotlar(); }
      else toast("Çıkarılamadı: " + JSON.stringify(r.detail || r));
    });
    p.querySelectorAll(".bt-rconv").forEach(b => b.onclick = async () => {
      const r = await api(`/api/bots/${b.dataset.id}/reset-chat?chat_id=${encodeURIComponent(b.dataset.cid)}`,
                          {method: "POST"});
      toast(r.ok !== false ? "↺ Sohbet sıfırlandı" : "Sıfırlanamadı");
    });
    p.querySelectorAll(".bt-reset").forEach(b => b.onclick = async () => {
      const r = await api(`/api/bots/${b.dataset.id}/reset-chat`, {method: "POST"});
      toast(r.ok !== false ? "↺ Birincil sohbet sıfırlandı" : "Sıfırlanamadı");
    });
    p.querySelectorAll(".rs-del").forEach(b => b.onclick = async () => {
      if (!await uiConfirm(`${b.dataset.name} klasörü silinsin mi? (geri alınamaz)`)) return;
      const r = await api(`/api/restores/${encodeURIComponent(b.dataset.name)}`,
                          {method: "DELETE"});
      if (r.ok !== false) { toast("Klasör silindi"); renderBotlar(); }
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
    p.querySelectorAll(".bk-ver").forEach(b => b.onclick = async () => {
      b.disabled = true; b.textContent = "…";
      const r = await api(`/api/backups/${encodeURIComponent(b.dataset.name)}/verify`,
                          {method: "POST"});
      toast(r.ok ? `🧪 Sağlam — ${r.files} dosya, ${r.size_mb}MB`
                 : `🧪 Sorun: ${r.error || r.bad_file || "?"}`);
      b.disabled = false; b.textContent = "🧪";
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
      <button class="rs-diff2" style="background:none;border:1px solid var(--border);border-radius:4px;padding:3px 10px;cursor:pointer;font-size:12px">Yalnız yeni+farklı</button>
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
  ov.querySelector(".rs-diff2").onclick = () =>
    ov.querySelectorAll(".rs-chk").forEach((c, i) => {
      c.checked = files[i].status !== "aynı";
    });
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
      "ÖNERİLEN: 'Hesapla bağla' düğmesiyle OAuth — app kimliği Ayarlar → Hesap Bağla'da bir kez kurulur; token'ları elle uğraşmana gerek yok",
      "Instagram uygulaması → Profil →_profesyonel hesaba geç_ (Business/Creator)",
      "Facebook'ta sayfanı bağla (hesap ayarları → Hesap türü)",
      "developers.facebook.com → Uygulama oluştur → Instagram Graph API ekle",
      "Graph API Explorer'da `instagram_basic` + `instagram_content_publish` + `pages_*` izinleriyle token üret",
      "Kısa ömürlü token'ı uzun ömürlüye çevir (60 gün) — ig_user_id'yi `/me/accounts` veya sayfa token'ıyla öğren",
    ]},
  youtube: {name: "YouTube", icon: "▶️",
    hint: "Google Cloud projesi + YouTube Data API v3.",
    guide: [
      "ÖNERİLEN: 'Hesapla bağla' düğmesiyle Google OAuth — tek onayla Gmail + YouTube açılır; app kimliği Ayarlar → Hesap Bağla'da bir kez kurulur (client_id + client_secret gerekli)",
      "console.cloud.google.com → 'Proje oluştur' → APIs & Services → Library → 'YouTube Data API v3' → Etkinleştir",
      "APIs & Services → OAuth consent screen → External → uygulama adı yaz → 'Test kullanıcıları'na kendi Gmail'ini ekle (doğrulama gerekmez, kişisel kanal için yeterli)",
      "APIs & Services → Credentials → 'Create Credentials' → OAuth client ID → Desktop app → Client ID + Secret'i kopyala",
      "developers.google.com/oauthplayground → ⚙ dişli → 'Use your own OAuth credentials' → client bilgilerini yapıştır → youtube.upload + youtube.readonly kutularını işaretle → Authorize → Exchange → refresh_token'ı kopyala",
      "refresh_token + client_id + client_secret'i aşağıdaki kutulara yapıştır → Kaydet (otomatik test edilir)",
    ]},
  tiktok: {name: "TikTok", icon: "🎵",
    hint: "Varsayılan UPLOAD = taslak (audit'siz). Public için audit gerek.",
    guide: [
      "ÖNERİLEN: 'Hesapla bağla' düğmesiyle OAuth — app kimliği Ayarlar → Hesap Bağla'da bir kez kurulur",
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

// Sosyal platform → OAuth sağlayıcısı eşlemesi. YouTube, Google
// OAuth'u üzerinden bağlanır (aynı refresh token YouTube Data API'yi
// de besler); instagram/tiktok kendi sağlayıcı akışını kullanır.
const SM_OAUTH = {instagram: "instagram", youtube: "google",
                  tiktok: "tiktok"};

async function _smOauthConnect(pid) {
  const op = SM_OAUTH[pid];
  if (!op) return;
  const d = await api("/api/oauth/providers");
  const p = (d.providers || []).find(x => x.id === op);
  if (!p) { toast("OAuth sağlayıcısı bulunamadı"); return; }
  if (!p.app_ready) {
    toast(`${p.name} için önce app kimliği gerekli — Ayarlar'a yönlendiriliyorsun`);
    openSection("ayarlar");
    return;
  }
  const scopes = (p.scope_tr || []).map(s => "• " + s).join("\n");
  const ok = await uiConfirm(
    `${p.name} hesabını Marjio'ya bağla.\n\nKapsam:\n${scopes}\n\n` +
    "Yetki yalnızca senin hesabın adına işlem yapmak için kullanılır; " +
    "token'ların bu bilgisayarda DPAPI ile şifrelenir, üçüncü taraflarla " +
    "paylaşılmaz. İstediğin an kaldırabilirsin.",
    {okText: "Onaylıyorum, bağla"});
  if (!ok) return;
  const r = await api(`/api/oauth/${op}/start`, {method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify({open_browser: true})});
  const err = apiErr(r);
  if (err) { toast("❌ " + err); return; }
  toast("🌐 Tarayıcıda onay sayfası açıldı — girişi tamamlayınca panel güncellenir");
  let n = 0;
  const iv = setInterval(async () => {
    n++;
    try {
      const st2 = await api("/api/social/status");
      const cfg = st2 && (st2.accounts || {})[pid]
        && st2.accounts[pid].configured;
      if (cfg) {
        clearInterval(iv);
        renderSosyal();
        toast("✅ " + pid + " bağlandı");
        return;
      }
      if (n > 45) {
        clearInterval(iv);
        // OAuth bitti ama platform hâlâ configured değil → eksik alan
        // (örn. YouTube için client_secret) ihtimali; kullanıcıyı bilgilendir.
        const od2 = await api("/api/oauth/providers").catch(() => null);
        const pp = od2 && (od2.providers || []).find(x => x.id === op);
        if (pp && pp.connected) {
          toast("⚠ " + (pp.name || op) + " bağlandı ama " + pid +
            " için eksik alan var (client_secret?) — Ayarlar'a bak");
        } else {
          toast("Bağlantı zaman aşımına uğradı — tekrar dene");
        }
        renderSosyal();
      }
    } catch (_) { if (n > 45) clearInterval(iv); }
  }, 4000);
}

// Taslak durum filtresi + arka plan paylaşım yoklamaları modül
// seviyesinde — render yeniden çizilse de filtre/yoklama yaşar.
let _SM_DRAFT_F = "taslak";
const _SM_PUB_POLL = {};

const _SM_KIND_OPTS = [["post", "post"], ["reel", "reel"],
                       ["story", "story"], ["short", "short"],
                       ["video", "video"]];

async function renderSosyal() {
  if (activeSec !== "sosyal") return;   // geç kalan render paneli ezmesin
  const p = $("#panel");
  const g = panelStart();
  p.innerHTML = '<div class="panel-section">Yükleniyor…</div>';
  try {
    const [st, accs, jr, dr, od] = await Promise.all([
      api("/api/social/status"), api("/api/social/accounts"),
      api("/api/journal?limit=400"),
      api("/api/social/drafts"),
      api("/api/oauth/providers").catch(() => ({providers: []}))]);
    if (!panelAlive(g)) return;
    const esc = escapeHtml;
    const pub = accs.accounts || accs || {};
    const today = (st.posts_today) || {};
    const limits = (st.limits) || {};
    const tokenAge = (st.token_age) || {};
    const lastPosts = (st.last_posts) || {};
    const charLim = (st.char_limits) || {};
    const posts = (jr.entries || []).filter(e => e.kind === "social")
      .slice(-8).reverse();
    const _ago = ts => {
      const s = Math.max(0, Date.now() / 1000 - (ts || 0));
      if (s < 3600) return Math.max(1, Math.round(s / 60)) + "dk önce";
      if (s < 86400) return Math.round(s / 3600) + "sa önce";
      return Math.round(s / 86400) + "g önce";
    };
    const cards = Object.entries(SOCIAL_META).map(([pid, m]) => {
      const a = (st.accounts || {})[pid] || {};
      const info = pub[pid] || {};
      const ta = tokenAge[pid] || {};
      const lp = lastPosts[pid];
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
      const used = today[pid] || 0, cap = limits[pid] || 0;
      const quota = cap ? `${used}/${cap} bugün` : `bugün: ${used}`;
      const ageTxt = ta.age_days != null
        ? `token ${ta.age_days}g` +
          (ta.ttl_days ? `/${ta.ttl_days}g` : "") : "";
      const lastTxt = lp
        ? `son paylaşım: ${_ago(lp.ts)} ${lp.ok
            ? (lp.url ? `<a href="${esc(lp.url)}" target="_blank" rel="noopener">↗</a>` : "✓")
            : "✗ " + esc((lp.error || "").slice(0, 60))}`
        : "henüz paylaşım yok";
      // OAuth birincil yol — app_ready değilse tıklama Ayarlar'a götürür.
      const op = SM_OAUTH[pid];
      const prov = op
        ? ((od.providers || []).find(x => x.id === op) || null) : null;
      const oauthRow = op ? `
        <div style="display:flex;gap:6px;margin:6px 0;flex-wrap:wrap">
          <button class="sm-oauth" data-p="${pid}" style="flex:1;font-size:12px">🔗 ${a.configured ? "Yeniden bağla" : "Hesapla bağla"}</button>
          ${(a.configured || info.profile_url)
            ? `<button class="sm-del" data-p="${pid}" style="font-size:11.5px">Kaldır</button>` : ""}
        </div>
        <div style="font-size:10.5px;color:var(--text-dim);margin:-2px 0 6px">${prov && prov.app_ready
          ? "Tarayıcıda sağlayıcının kendi giriş/onay sayfası açılır — şifren Marjio'ya gelmez."
          : `⚠ ${esc((prov && prov.name) || op)} app kimliği gerekli — tıklayınca Ayarlar → Hesap Bağla'ya götürür (bir kez kurulur).`}</div>` : "";
      return `<div class="panel-section" style="border-left:3px solid ${a.configured ? "var(--ok, #4caf50)" : "var(--warn, #e0a050)"}">
        <h3>${m.icon} ${m.name}
          ${a.configured
            ? '<span style="color:var(--ok,#4caf50);font-size:12px">● bağlı</span>'
            : '<span style="color:var(--warn,#e0a050);font-size:12px">● bağlanmadı</span>'}
          <span style="float:right;font-size:11px;color:var(--text-dim)">${quota}${ageTxt ? " · " + esc(ageTxt) : ""}</span></h3>
        ${info.profile_url ? `<div style="margin:2px 0 6px"><a href="${esc(info.profile_url)}" target="_blank" rel="noopener" style="font-size:12px">${esc(info.profile_url)}</a></div>` : ""}
        ${ta.warn ? `<div style="font-size:11.5px;color:var(--warn,#e0a050);margin:2px 0">⚠ ${esc(ta.warn)}</div>` : ""}
        <div style="font-size:11px;color:var(--text-dim);margin:2px 0">${lastTxt}</div>
        ${oauthRow}
        <details class="sm-manual"><summary style="font-size:11px;color:var(--text-dim);cursor:pointer">Manuel token girişi (gelişmiş — OAuth önerilir)</summary>
        <details style="margin:4px 0 6px"><summary style="font-size:11px;color:var(--text-dim);cursor:pointer">Nasıl bağlanır?</summary>
          <ol style="font-size:11.5px;margin:4px 0 4px 18px">${(m.guide || []).map(g => `<li>${esc(g)}</li>`).join("")}</ol></details>
        <div class="readonly-note" style="margin-bottom:6px">${esc(m.hint)}${limTxt ? " · " + esc(limTxt) : ""} · token alanlarını boş bırakmak kaydı korur; metin alanlarını boşaltmak temizler.</div>
        ${fields}
        <div style="display:flex;gap:6px;margin-top:6px">
          <button class="sm-save btn-primary" data-p="${pid}" style="flex:1;font-size:11.5px">Kaydet</button>
          <button class="sm-test" data-p="${pid}" style="font-size:11.5px" title="Kayıtlı kimliği doğrula">Test</button>
        </div></details></div>`;
    }).join("");
    const postRows = posts.map(e => `
      <div class="mem-row"><b>${esc(e.summary || "")}</b>
        <br><small style="color:var(--text-dim)">${new Date((e.ts || 0) * 1000).toLocaleString("tr-TR")}</small></div>`).join("");
    // Taslak stüdyosu — durum filtresi + sonuç detayı + sayaçlar.
    const allDrafts = (dr.drafts || []);
    const counts = {taslak: 0, paylaşıldı: 0, "kısmen-paylaşıldı": 0,
                    vazgeçildi: 0};
    allDrafts.forEach(d => { counts[d.status] = (counts[d.status] || 0) + 1; });
    const drafts = allDrafts.filter(d =>
      _SM_DRAFT_F === "tümü" || d.status === _SM_DRAFT_F);
    // Görsel iş durumları — yalnızca bekleyen iş olan taslaklar için
    const imgJobs = [...new Set(drafts
      .filter(d => d.status === "taslak" && d.image && d.image.job_id)
      .map(d => d.image.job_id))];
    const imgSt = {};
    await Promise.all(imgJobs.map(async jid => {
      try { imgSt[jid] = await api(`/api/media/video/${jid}`); }
      catch (_) { imgSt[jid] = null; }
    }));
    const draftCards = drafts.map(d => {
      const plats = (d.platforms || []).map(pl =>
        `<span style="font-size:10.5px;background:var(--bg3,#333);border-radius:8px;padding:1px 7px;margin-right:4px">${esc(pl)}</span>`).join("");
      const isOpen = d.status === "taslak";
      const blocks = Object.entries(d.drafts || {}).map(([pl, dd]) => {
        const lims = charLim[pl] || {};
        const tags = (dd.tags || []).join(", ");
        if (!isOpen) {
          return `<div style="margin:6px 0">
            <div style="font-size:11px;font-weight:600;color:var(--text-dim);margin-bottom:2px">${esc(pl)}</div>
            ${dd.title ? `<div style="font-size:12px;font-weight:600">${esc(dd.title)}</div>` : ""}
            <div style="font-size:12px;white-space:pre-wrap">${esc((dd.text || "").slice(0, 400))}${(dd.text || "").length > 400 ? "…" : ""}</div>
            ${(dd.tags || []).length ? `<div style="font-size:10.5px;color:var(--text-dim)">${esc(dd.tags.join(" "))}</div>` : ""}
          </div>`;
        }
        return `<div style="margin:6px 0">
          <div style="font-size:11px;font-weight:600;color:var(--text-dim);margin-bottom:2px;display:flex;gap:6px;align-items:center">
            <span>${esc(pl)}</span>
            <select class="dr-kind" data-d="${d.id}" data-p="${pl}" style="font-size:10.5px;padding:1px 4px">
              ${_SM_KIND_OPTS.map(([v, l]) =>
                `<option value="${v}" ${(dd.kind || "post") === v ? "selected" : ""}>${l}</option>`).join("")}
            </select>
            ${dd.note ? `<span style="font-weight:400">— ${esc(dd.note)}</span>` : ""}
          </div>
          ${lims.title ? `<div style="position:relative"><input class="dr-title" data-d="${d.id}" data-p="${pl}" value="${esc(dd.title || "")}" placeholder="Başlık" maxlength="${lims.title}" style="width:100%;font-size:12px;margin-bottom:3px"><span class="sm-cnt" style="position:absolute;right:6px;top:4px;font-size:10px;color:var(--text-dim)">${(dd.title || "").length}/${lims.title}</span></div>` : ""}
          <div style="position:relative"><textarea class="dr-text" data-d="${d.id}" data-p="${pl}" rows="4" maxlength="${lims.text || 10000}" style="width:100%;font-size:12px">${esc(dd.text || "")}</textarea><span class="sm-cnt" style="position:absolute;right:6px;bottom:4px;font-size:10px;color:var(--text-dim)">${(dd.text || "").length}${lims.text ? "/" + lims.text : ""}</span></div>
          <input class="dr-tags" data-d="${d.id}" data-p="${pl}" value="${esc(tags)}" placeholder="etiketler (virgülle)" style="width:100%;font-size:11px;margin-top:3px;color:var(--text-dim)">
        </div>`;
      }).join("");
      const imgLine = d.image && d.image.job_id
        ? `<div style="font-size:11px;color:var(--text-dim);margin:2px 0">🖼 görsel işi: ${esc((imgSt[d.image.job_id] || {}).status || "sorgulanıyor…")}</div>`
        : "";
      const resLine = !isOpen && d.results && Object.keys(d.results).length
        ? `<div style="margin-top:4px">${Object.entries(d.results).map(([pl, r]) =>
            `<div style="font-size:11px">${r.ok
              ? `✅ ${esc(pl)} ${r.url ? `<a href="${esc(r.url)}" target="_blank" rel="noopener">↗</a>` : ""}`
              : `❌ ${esc(pl)}: ${esc((r.error || "").slice(0, 90))}`}</div>`).join("")}</div>`
        : "";
      const statusBadge = isOpen ? "" :
        `<span style="font-size:10.5px;color:var(--text-dim)">· ${esc(d.status)}</span>`;
      return `<div class="panel-section" style="border-left:3px solid ${isOpen ? "var(--accent,#6ea8fe)" : "var(--text-dim,#666)"}">
        <h3 style="font-size:13px">📝 ${esc(d.topic || "(konusuz)")}${statusBadge}
          <span style="float:right;font-size:10.5px;color:var(--text-dim)">${new Date((d.ts || 0) * 1000).toLocaleString("tr-TR")}</span></h3>
        <div style="margin-bottom:6px">${plats}</div>
        ${imgLine}
        ${blocks}
        ${resLine}
        <div style="display:flex;gap:6px;margin-top:6px;flex-wrap:wrap">
          ${isOpen ? `
          <button class="dr-save" data-d="${d.id}" style="font-size:11.5px">Kaydet</button>
          <button class="dr-pub btn-primary" data-d="${d.id}" style="flex:1;font-size:11.5px">📣 Paylaş</button>
          <button class="dr-dup" data-d="${d.id}" style="font-size:11.5px" title="Taslağı kopyala">⧉</button>
          <button class="dr-del" data-d="${d.id}" style="font-size:11.5px">Vazgeç</button>` : ""}
        </div></div>`;
    }).join("");
    const filtBtns = [["taslak", "Taslak"], ["paylaşıldı", "Paylaşıldı"],
      ["kısmen-paylaşıldı", "Kısmen"], ["vazgeçildi", "Vazgeçildi"],
      ["tümü", "Tümü"]].map(([v, l]) =>
      `<button class="sm-f" data-f="${v}" style="font-size:11px;padding:2px 8px;${_SM_DRAFT_F === v ? "outline:1px solid var(--accent,#6ea8fe)" : ""}">${l} (${v === "tümü" ? allDrafts.length : (counts[v] || 0)})</button>`).join("");
    p.innerHTML = `
      <div class="panel-section"><h3>📣 Sosyal Medya</h3>
        <div class="readonly-note">Hesaplar bağlandıktan sonra sohbette
          "şunu Instagram'a at", "bu videoyu YouTube'a yükle" veya
          "içerik hattıyla post üret" diyebilirsin — her paylaşım
          onay ister ve günlüğe yazılır. Token'lar DPAPI ile
          şifrelenerek <code>data/social/accounts.json</code> altında saklanır.</div></div>
      ${cards}
      <div class="panel-section"><h3>📝 Taslaklar
        <span style="float:right;display:flex;gap:4px;flex-wrap:wrap">${filtBtns}</span></h3>
        ${drafts.length ? draftCards : '<small style="color:var(--text-dim)">Bu durumda taslak yok.</small>'}
      </div>
      <div class="panel-section"><h3>🕘 Son Paylaşımlar</h3>
        ${postRows || '<small style="color:var(--text-dim)">Henüz paylaşım yok.</small>'}
      </div>`;
    p.querySelectorAll(".sm-f").forEach(b => b.onclick = () => {
      _SM_DRAFT_F = b.dataset.f; renderSosyal();
    });
    // Canlı karakter sayaçları
    p.querySelectorAll(".dr-text, .dr-title").forEach(el => {
      const upd = () => {
        const c = el.parentElement.querySelector(".sm-cnt");
        if (!c) return;
        const lim = parseInt(c.dataset.lim || el.maxLength || "0", 10);
        const n = el.value.length;
        c.textContent = lim ? `${n}/${lim}` : `${n}`;
        c.style.color = lim && n > lim ? "var(--err,#e05555)" : "var(--text-dim)";
      };
      el.addEventListener("input", upd); upd();
    });
    p.querySelectorAll(".sm-save").forEach(b => b.onclick = async () => {
      const pid = b.dataset.p;
      const fields = {};
      p.querySelectorAll(`[data-p="${pid}"][data-k]`).forEach(el => {
        const f = (SOCIAL_FIELDS[pid] || []).find(x => x.k === el.dataset.k) || {};
        const v = el.value.trim();
        if (f.secret) { if (v) fields[el.dataset.k] = v; }  // sır boş = koru
        else if (f.opts) { if (v) fields[el.dataset.k] = v; } // select boş = varsayılan, dokunma
        else fields[el.dataset.k] = v;                        // metin boş = temizle
      });
      if (!Object.keys(fields).length) { toast("Değişiklik yok"); return; }
      const r = await api(`/api/social/accounts/${pid}`, {method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({fields})});
      if (r.ok) { toast(`💾 ${SOCIAL_META[pid].name} kaydedildi`); renderSosyal(); }
      else toast("Hata: " + (r.detail || JSON.stringify(r)));
    });
    p.querySelectorAll(".sm-test").forEach(b => b.onclick = async () => {
      b.disabled = true; b.textContent = "…";
      const r = await api(`/api/social/accounts/${b.dataset.p}/verify`, {method: "POST"});
      toast(r.ok ? `✅ ${SOCIAL_META[b.dataset.p].name}: ${r.detail}` : `❌ ${r.detail}`);
      b.disabled = false; b.textContent = "Test";
      if (r.ok) renderSosyal();
    });
    p.querySelectorAll(".sm-del").forEach(b => b.onclick = async () => {
      if (!await uiConfirm(`${SOCIAL_META[b.dataset.p].name} hesabı kaldırılsın mı?`, {danger: true})) return;
      await api(`/api/social/accounts/${b.dataset.p}`, {method: "DELETE"});
      toast("Kaldırıldı"); renderSosyal();
    });
    // OAuth bağla — tarayıcı onay akışı (youtube→google, diğerleri kendi sağlayıcısı)
    p.querySelectorAll(".sm-oauth").forEach(b =>
      b.onclick = () => _smOauthConnect(b.dataset.p));
    // Taslak stüdyosu aksiyonları
    p.querySelectorAll(".dr-save").forEach(b => b.onclick = async () => {
      const did = b.dataset.d;
      const edits = {};
      p.querySelectorAll(`.dr-text[data-d="${did}"], .dr-title[data-d="${did}"], .dr-tags[data-d="${did}"], .dr-kind[data-d="${did}"]`)
        .forEach(el => {
          const pl = el.dataset.p;
          edits[pl] = edits[pl] || {};
          if (el.classList.contains("dr-kind")) edits[pl].kind = el.value;
          else if (el.classList.contains("dr-tags"))
            edits[pl].tags = el.value.split(",").map(t => t.trim()).filter(Boolean);
          else edits[pl][el.classList.contains("dr-title") ? "title" : "text"] = el.value;
        });
      if (!Object.keys(edits).length) { toast("Değişiklik yok"); return; }
      const r = await api(`/api/social/drafts/${did}/edit`, {method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({edits})});
      if (r.ok) { toast("💾 Taslak kaydedildi"); renderSosyal(); }
      else toast("Hata: " + (r.detail || JSON.stringify(r)));
    });
    const _pubDone = (did, stt) => {
      delete _SM_PUB_POLL[did];
      if (!stt || stt.status === "idle") return;
      if (stt.status === "running") return;
      const rs = stt.results || {};
      const oks = Object.values(rs).filter(r => r.ok).length;
      const tot = Object.keys(rs).length;
      toast(stt.status === "error"
        ? `❌ Paylaşım hatası: ${stt.error || "?"}`
        : `📣 Paylaşım bitti — ${oks}/${tot} platform ✓`);
      renderSosyal();
    };
    p.querySelectorAll(".dr-pub").forEach(b => b.onclick = async () => {
      const did = b.dataset.d;
      if (!await uiConfirm("Taslak tüm platformlara paylaşılsın mı? (görsel üretiliyorsa bekleyebilir)", {danger: true})) return;
      b.disabled = true; b.textContent = "…";
      const r = await api(`/api/social/drafts/${did}/publish`, {method: "POST"});
      if (r.requires_approval) { toast("⏳ Onay bekliyor — onay akışından onaylayın"); renderSosyal(); return; }
      if (!r.ok) { toast("Hata: " + JSON.stringify(r.detail || r)); renderSosyal(); return; }
      // Arka plan işi — publish-status yokla, bitince özetle
      _SM_PUB_POLL[did] = setInterval(async () => {
        try {
          const s = await api(`/api/social/drafts/${did}/publish-status`);
          if (s.status !== "running") _pubDone(did, s);
        } catch (_) {}
      }, 2500);
      toast("📣 Paylaşım başladı — görsel hazırlanıyorsa biraz sürebilir");
    });
    p.querySelectorAll(".dr-dup").forEach(b => b.onclick = async () => {
      const r = await api(`/api/social/drafts/${b.dataset.d}/duplicate`, {method: "POST"});
      if (r.ok) { toast("⧉ Taslak kopyalandı"); _SM_DRAFT_F = "taslak"; renderSosyal(); }
      else toast("Hata: " + JSON.stringify(r.detail || r));
    });
    p.querySelectorAll(".dr-del").forEach(b => b.onclick = async () => {
      if (!await uiConfirm("Taslak vazgeçilsin mi?", {danger: true})) return;
      await api(`/api/social/drafts/${b.dataset.d}/discard`, {method: "POST"});
      toast("Vazgeçildi"); renderSosyal();
    });
  } catch (e) { if (panelAlive(g)) p.innerHTML = "Sosyal medya alınamadı: " + e; }
}

// 60sn hafif yoklama — okunma/silme başka sekmeden veya bot
// köprüsünden gelirse panel bayat kalırdı; imza değişmediyse
// dokunmaz, formda yazı varken erteler (yetenekler deseni).
if (!window._bildPollTimer) window._bildPollTimer = setInterval(async () => {
  if (activeSec !== "bildirimler") return;
  const ae = document.activeElement;
  if (ae && /^(INPUT|TEXTAREA|SELECT)$/.test(ae.tagName) &&
      document.getElementById("panel")?.contains(ae)) return;
  try {
    const [n, r] = await Promise.all([
      api("/api/notifications?limit=100"), api("/api/reminders")]);
    const sig = JSON.stringify([
      n.unread, (n.notifications || []).length,
      (n.notifications || [])[0]?.id,
      (r.reminders || []).map(x =>
        x.id + (x.enabled === false ? "p" : "a") +
        (x.last_fired || 0)).join(","),
      (r.missed_ids || []).join(",")]);
    if (sig !== window._bildSig) {
      window._bildSig = sig;
      renderBildirimler();
    }
  } catch (_) {}
}, 60000);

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

// Çalışma listesi filtreleri + canlı run yoklamaları modül durumunda.
let _IR_STATUS_F = "";
let _IR_KIND_F = "";
let _IR_Q = "";
const _IR_POLL = {};

async function renderIsler() {
  if (activeSec !== "isler") return;   // geç kalan render paneli ezmesin
  const p = $("#panel");
  const g = panelStart();
  p.innerHTML = '<div class="panel-section">Yükleniyor…</div>';
  // Otonomi özeti + çalışma istatistikleri + run listesi — istekler
  // bağımsız; biri patlarsa bölüm kısmi çizilir.
  const [autonomyD, patternsD, testsD, traceD, statsD, runsD, procsD] =
    await Promise.allSettled([
      api("/api/autonomy-log?limit=12"),
      api("/api/approval-patterns"),
      api("/api/testwatch?limit=5"),
      api("/api/trace-stats"),
      api("/api/agentruns/stats"),
      api("/api/agentruns?limit=200"),
      api("/api/procedures?limit=30"),
    ]);
  if (!panelAlive(g)) return;
  const esc = escapeHtml;
  const autonomy = autonomyD.status === "fulfilled" ? autonomyD.value : null;
  const patterns = patternsD.status === "fulfilled" ? patternsD.value : null;
  const tests = testsD.status === "fulfilled" ? testsD.value : null;
  const trace = traceD.status === "fulfilled" ? traceD.value : null;
  const stats = statsD.status === "fulfilled" ? statsD.value : null;
  const runsPayload = runsD.status === "fulfilled" ? runsD.value : null;
  const procs = procsD.status === "fulfilled"
    ? (procsD.value.items || []) : [];
  let autHtml = "";
  if (autonomy || patterns || tests || trace || stats) {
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
    // Çalışma istatistikleri — başarı oranı + en çok kullanılan araçlar
    const stLine = stats ? `<div style="margin-top:4px"><b>Çalışmalar</b> — ` +
      `<b>${stats.total || 0}</b> kayıt · ` +
      (stats.success_rate != null
        ? `başarı %${stats.success_rate}` : "") +
      (stats.avg_duration_s != null
        ? ` · ort. ${stats.avg_duration_s}sn` : "") +
      (stats.running ? ` · 🔄 ${stats.running} sürüyor` : "") +
      ((stats.top_tools || []).length
        ? `<br><small style="color:var(--text-dim)">sık araçlar: ` +
          stats.top_tools.map(([t, n]) => `${esc(t)}×${n}`).join(" · ") +
          `</small>` : "") +
      ((stats.recent_failures || []).length
        ? `<br><small style="color:var(--warn,#e0a050)">son hatalar: ` +
          stats.recent_failures.slice(0, 3).map(f =>
            esc((f.message || "?").slice(0, 40))).join(" · ") +
          `</small>` : "") +
      `</div>` : "";
    autHtml = `<div class="panel-section"><h3>🤖 Otonomi</h3>
      <div class="readonly-note">Sistemin kendi kararları — otomatik
        onaylar, sağlık uyarıları, arka plan testleri.</div>
      ${patLines.join("")}${autLines}${testLines ||
        '<div style="color:var(--text-dim)">Henüz otomatik test kaydı yok.</div>'}
      ${traceLine}${stLine}
    </div>`;
  }
  const fmtDur = ms => ms == null ? "" :
    ms >= 60000 ? `${(ms / 60000).toFixed(1)} dk` : `${(ms / 1000).toFixed(0)} sn`;
  const allRuns = (runsPayload && runsPayload.runs) || [];
  // İstemci filtreleri — durum + kaynak türü + mesaj araması
  const q = (_IR_Q || "").toLowerCase();
  const KIND_LABEL = {chat: "sohbet", routine: "rutin",
                      team: "ekip", swarm: "sürü"};
  // Aynı mesajla birden çok run = deneme serisi — satırda ×N rozeti
  const msgCount = {};
  for (const r of allRuns)
    msgCount[r.message || ""] = (msgCount[r.message || ""] || 0) + 1;
  const filtered = allRuns.filter(r =>
    (!_IR_STATUS_F || r.status === _IR_STATUS_F) &&
    (!_IR_KIND_F || (r.kind || "chat") === _IR_KIND_F) &&
    (!q || (r.message || "").toLowerCase().includes(q)));
  const lim = window._runsAll ? filtered.length : 25;
  const shown = filtered.slice(0, lim);
  const rows = shown.map(r => {
    const dur = (r.ended_at && r.created_at)
      ? fmtDur((r.ended_at - r.created_at) * 1000) : "";
    const when = r.created_at
      ? new Date(r.created_at * 1000).toLocaleString("tr-TR",
          {day: "2-digit", month: "2-digit", hour: "2-digit",
           minute: "2-digit"}) : "";
    const rc = r.resume_count ? ` <span title="${r.resume_count} kez otomatik devam">↻${r.resume_count}</span>` : "";
    const kd = r.kind && r.kind !== "chat"
      ? ` <span style="color:var(--accent,#6ea8fe)" title="kaynak: ${KIND_LABEL[r.kind] || r.kind}">[${KIND_LABEL[r.kind] || r.kind}]</span>` : "";
    const tries = (msgCount[r.message || ""] || 0) > 1
      ? ` <span title="aynı istek ${msgCount[r.message]} kez çalıştırıldı">×${msgCount[r.message]}</span>` : "";
    const err = (r.status === "failed" && r.error)
      ? `<br><small style="color:var(--danger,#e05555)">⚠ ${esc(r.error.slice(0, 80))}</small>` : "";
    return `
      <div class="mem-row ir-row" data-rid="${esc(r.id)}" style="cursor:pointer">
        <span style="flex:1">${RUN_ICON[r.status] || "•"} ${esc((r.message || "").slice(0, 90))}${kd}${rc}${tries}
          <br><small style="color:var(--text-dim)">${esc(r.model || "")}
          ${dur ? " · " + dur : ""} · ${when}
          ${(r.progress || []).length ? " · " + r.progress.length + " adım" : ""}${err}</small></span>
      </div>`;
  }).join("");
  const runsMoreHtml = filtered.length > shown.length
    ? `<button id="ir-more" style="margin-top:8px;width:100%;font-size:12px">
         Daha fazla göster (${filtered.length - shown.length} kayıt)</button>` : "";
  const statusOpts = [["", "tümü"], ["running", "🔄 sürüyor"],
    ["done", "✅ bitti"], ["failed", "❌ hata"],
    ["interrupted", "⏸ kesildi"], ["resumed", "↻ sürdürüldü"]]
    .map(([v, l]) => `<option value="${v}" ${_IR_STATUS_F === v ? "selected" : ""}>${l}</option>`).join("");
  const kindOpts = [["", "tüm kaynaklar"], ["chat", "sohbet"],
    ["routine", "rutin"], ["team", "ekip"], ["swarm", "sürü"]]
    .map(([v, l]) => `<option value="${v}" ${_IR_KIND_F === v ? "selected" : ""}>${l}</option>`).join("");
  const procRows = procs.slice(0, 8).map(p2 => {
    const rate = p2.uses ? Math.round((p2.successes || 0) / p2.uses * 100) : 0;
    return `<div class="mem-row" style="cursor:default">
      <span style="flex:1">🧩 ${esc((p2.title || "?").slice(0, 70))}
        <br><small style="color:var(--text-dim)">${p2.uses || 0} kullanım · %${rate} başarı
        ${(p2.tools || []).length ? " · " + p2.tools.slice(0, 4).map(esc).join("→") : ""}</small></span>
      <button class="ir-proc-del" data-pid="${esc(p2.id)}" style="font-size:11px">✕</button>
    </div>`;
  }).join("");
  const procHtml = procs.length ? `
    <div class="panel-section"><h3>🧩 Prosedür Şablonları</h3>
      <div class="readonly-note">Başarılı çalışmaların öğrenilmiş
        kalıpları — aynı tür istek gelince modele ipucu olur.</div>
      ${procRows}
      ${procs.length > 8 ? `<small style="color:var(--text-dim)">+${procs.length - 8} şablon daha</small>` : ""}
    </div>` : "";
  p.innerHTML = autHtml + `
    <div class="panel-section"><h3>🧭 Ajan Çalışmaları</h3>
      <div class="readonly-note">Her ajan turunun adım zaman
        çizelgesi — hangi araç ne kadar sürdü. Satıra tıkla.</div>
      <div style="display:flex;gap:6px;margin:6px 0;flex-wrap:wrap">
        <select id="ir-status" style="font-size:11.5px;padding:2px 6px">${statusOpts}</select>
        <select id="ir-kind" style="font-size:11.5px;padding:2px 6px">${kindOpts}</select>
        <input id="ir-q" value="${esc(_IR_Q)}" placeholder="mesajda ara…"
          style="flex:1;min-width:120px;font-size:11.5px;padding:2px 8px">
        <button id="ir-clean" style="font-size:11.5px" title="Tamamlanmış/kesilmiş/eski kayıtları temizle">🧹 temizle</button>
      </div>
      ${rows || '<small style="color:var(--text-dim)">Kayıt yok.</small>'}
      ${runsMoreHtml}
    </div>` + procHtml;
  $("#ir-status").onchange = e => { _IR_STATUS_F = e.target.value; renderIsler(); };
  const irk = $("#ir-kind");
  if (irk) irk.onchange = e => { _IR_KIND_F = e.target.value; renderIsler(); };
  let _irqT;
  $("#ir-q").oninput = e => {
    clearTimeout(_irqT);
    _irqT = setTimeout(() => { _IR_Q = e.target.value; renderIsler(); }, 300);
  };
  const irc = $("#ir-clean");
  if (irc) irc.onclick = async () => {
    if (!await uiConfirm("Tamamlanmış, başarısız ve kesilmiş çalışmalar silinsin mi? (sürenler korunur)", {danger: true})) return;
    const r = await api("/api/agentruns/cleanup", {method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({statuses: ["done", "failed", "interrupted", "resumed"]})});
    toast(r.ok ? `🧹 ${r.removed} kayıt silindi` : "Hata: " + JSON.stringify(r));
    renderIsler();
  };
  const irm = $("#ir-more");
  if (irm) irm.onclick = () => { window._runsAll = true; renderIsler(); };
  p.querySelectorAll(".ir-row").forEach(el =>
    el.onclick = () => islerDetail(el.dataset.rid));
  p.querySelectorAll(".ir-proc-del").forEach(b =>
    b.onclick = async e => {
      e.stopPropagation();
      if (!await uiConfirm("Şablon silinsin mi?", {danger: true})) return;
      await api(`/api/procedures/${encodeURIComponent(b.dataset.pid)}`,
                {method: "DELETE"});
      renderIsler();
    });
}

// Detay modalının yeniden çizimi — canlı yoklama bitişte çağırır.
async function _islerDetailHtml(rid) {
  const d = await api(`/api/agentruns/${encodeURIComponent(rid)}`);
  let ck = null;
  try {
    ck = await api(`/api/agentruns/${encodeURIComponent(rid)}/checkpoints`);
  } catch (_) { /* checkpoint yoksa sessiz */ }
  const tl = d.timeline || {};
  const steps = tl.steps || [];
  const maxMs = Math.max(1, ...steps.map(s => s.duration_ms || 0));
  const esc = escapeHtml;
  const isRunning = d.status === "running";
  // En yavaş 3 adım — 🐢 rozeti bottleneck'i görünür kılar
  const slowIdx = new Set(
    steps.map((s, i) => [s.duration_ms || 0, i])
         .sort((a, b) => b[0] - a[0]).slice(0, 3)
         .filter(x => x[0] > 0).map(x => x[1]));
  const statusTxt = {done: "✅ bitti", failed: "❌ hata",
                     running: "🔄 sürüyor", interrupted: "⏸ kesildi",
                     resumed: "↻ sürdürüldü"}[d.status] || d.status;
  // Adım kontrolü — yalnızca süren çalışmada ve adım bitmediyse
  const stepCtrl = (s, i) => {
    const done = s.status === "done" || s.done === true || s.ended_ts;
    if (!isRunning || done) return "";
    return `<span style="margin-left:6px">
      <button class="ir-skip" data-idx="${i}" style="font-size:10px;padding:0 5px">atla</button>
      <button class="ir-cancel" data-idx="${i}" style="font-size:10px;padding:0 5px">iptal</button></span>`;
  };
  const rows = steps.map((s, i) => {
    const w = Math.max(2, Math.round((s.duration_ms || 0) / maxMs * 100));
    const stColor = {done: "var(--accent)", failed: "var(--danger)",
                     skipped: "var(--text-dim)",
                     cancelled: "var(--text-dim)"}[s.status]
                   || "var(--accent)";
    const stIcon = {skipped: "⏭", cancelled: "⏹"}[s.status] || "";
    return `<div style="margin:5px 0">
      <div style="display:flex;gap:6px;font-size:12px">
        <span style="flex:1">${slowIdx.has(i) ? "🐢 " : ""}${esc(s.label || s.tool || "adım")}
          <small style="color:var(--text-dim)">${esc(s.tool || "")}</small>${stIcon}${stepCtrl(s, i)}</span>
        <span style="color:var(--text-dim)">${fmtMs(s.duration_ms)}</span>
      </div>
      <div style="background:var(--bg-input,#1a1a1a);border-radius:3px;height:6px;margin-top:2px">
        <div style="width:${w}%;background:${stColor};height:100%;border-radius:3px"></div>
      </div>
      ${s.detail ? `<details style="margin-top:1px"><summary style="font-size:10.5px;color:var(--text-dim);cursor:pointer">çıktı</summary><div style="font-size:11px;color:var(--text-dim);white-space:pre-wrap;word-break:break-word;max-height:180px;overflow:auto">${esc(String(s.detail))}</div></details>` : ""}
    </div>`;
  }).join("");
  // Sonuç raporu — build_result_report çıktısı
  const rep = d.report || {};
  const repHtml = (rep.text || rep.files != null) ? `
    <div style="margin:8px 0;padding:8px;background:var(--bg-input,#1a1a1a);border-radius:8px;font-size:12px">
      <b>📋 Sonuç</b> — ${esc(rep.text || "")}
      ${(rep.changed_files || []).length ? `<div style="color:var(--text-dim);margin-top:3px">📝 ${rep.changed_files.slice(0, 6).map(esc).join(", ")}${rep.changed_files.length > 6 ? "…" : ""}</div>` : ""}
    </div>` : "";
  // Deneme zinciri — önceki/sonraki resume bağlantıları tıklanabilir
  const ch = d.chain || {};
  const chainHtml = [
    ch.prev ? `<a href="#" class="ir-chain" data-rid="${esc(ch.prev)}" style="color:var(--accent,#6ea8fe)">← önceki deneme</a>` : "",
    (ch.next || []).length ? `<a href="#" class="ir-chain" data-rid="${esc(ch.next[0])}" style="color:var(--accent,#6ea8fe)">sonraki deneme →</a>` : "",
  ].filter(Boolean).join(" · ");
  const est = d.est || {};
  const estHtml = est.tokens
    ? `≈${est.tokens >= 1000 ? (est.tokens / 1000).toFixed(1) + "k" : est.tokens} token` +
      (est.cost_usd ? ` · ~$${est.cost_usd < 0.01 ? est.cost_usd.toFixed(4) : est.cost_usd.toFixed(3)}` : "")
    : "";
  const snap = d.nearest_snapshot;
  const snapHtml = snap
    ? `📸 <span title="${esc(new Date((snap.ts || 0) * 1000).toLocaleString("tr-TR"))}">önceki kurtarma noktası: ${esc((snap.name || "?").slice(0, 40))}</span>` : "";
  const rm = (d.meta || {});
  const mc = rm.microcompact || {};
  const ctxBits = [
    rm.ctx_peak ? `ctx-tepe ~${Math.round(rm.ctx_peak / 1000)}k` : "",
    mc.cleared ? `mikrokompakt ${mc.cleared} sonuç` : "",
  ].filter(Boolean).join(" · ");
  // Checkpoint bölümü — dosya snapshot'ları + shell dirty kayıtları
  const ckFiles = (ck && ck.files) || [];
  const ckShell = ((ck && ck.shell) || [])
    .filter(s => (s.post_dirty || []).length);
  const ckHtml = (ckFiles.length || ckShell.length) ? `
    <div style="margin:8px 0;padding:8px;background:var(--bg-input,#1a1a1a);border-radius:8px;font-size:12px">
      <b>💾 Checkpoint</b> — ${ckFiles.length} dosya snapshot'ı${ckShell.length ? ` · ${ckShell.length} komut kirletti` : ""}
      ${ckFiles.length ? `<div style="margin-top:4px;max-height:150px;overflow:auto">
        ${ckFiles.map((f, i) => `<div style="display:flex;gap:6px;align-items:center;padding:1px 0">
          <span style="flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap" title="${esc(f.path || "")}">${esc(String(f.path || "").split(/[\\/]/).pop())} <small style="color:var(--text-dim)">${esc(f.tool || "")}${f.is_new ? " · yeni" : ""}</small></span>
          <button class="ir-ck-one" data-idx="${i}" style="font-size:10px;padding:0 5px" title="Bu dosyayı run öncesi haline döndür">geri al</button>
        </div>`).join("")}
      </div>
      <button class="ir-ck-all" style="font-size:11px;margin-top:4px">↩ tümünü run öncesine döndür</button>` : ""}
      ${ckShell.map(s => `<details style="margin-top:3px"><summary style="font-size:10.5px;color:var(--text-dim);cursor:pointer">🐚 <code>${esc(String(s.cmd || "").slice(0, 60))}</code> — ${(s.post_dirty || []).length} kirlenen</summary><div style="font-size:10.5px;color:var(--text-dim);white-space:pre-wrap">${esc((s.post_dirty || []).slice(0, 15).join("\n"))}</div></details>`).join("")}
    </div>` : "";
  const kd2 = d.kind && d.kind !== "chat" ? `[${{team:"ekip",swarm:"sürü",routine:"rutin"}[d.kind] || d.kind}] ` : "";
  const meta = [
    kd2 ? `<span style="color:var(--accent,#6ea8fe)">${kd2.trim()}</span>` : "",
    d.project_id ? `proje: ${esc(d.project_id)}` : "",
    d.conversation_id ? `<a href="#" class="ir-conv" data-cid="${esc(d.conversation_id)}" style="color:var(--accent,#6ea8fe)">💬 sohbeti aç</a>` : "",
    d.resume_count ? `↻${d.resume_count} devam` : "",
    estHtml,
    snapHtml,
    ctxBits ? `<span title="Bağlam telemetrisi — ctx-tepe: son model çağrısının gerçek prompt token'ı; mikrokompakt: context eşiğinde temizlenen eski araç sonucu sayısı">📊 ${ctxBits}</span>` : "",
    chainHtml,
    steps.length >= 15 ? `<span title="progress son 15 adımı tutar">(son ${steps.length} adım)</span>` : "",
  ].filter(Boolean).join(" · ");
  return `<div data-ird="${esc(rid)}">
    <div style="margin-bottom:8px;color:var(--text-dim);font-size:12px">
      ${statusTxt} · ${steps.length} adım · toplam ${fmtMs(tl.elapsed_ms)}
      ${meta ? `<br><small>${meta}</small>` : ""}
      ${d.error ? `<br>⚠ ${esc(d.error)}` : ""}</div>
    ${repHtml}
    ${ckHtml}
    ${d.state_md ? `<details style="margin:6px 0"><summary style="font-size:11.5px;color:var(--text-dim);cursor:pointer">🧠 run state (STATE.md)</summary><pre style="font-size:11px;color:var(--text-dim);white-space:pre-wrap;word-break:break-word;max-height:200px;overflow:auto;background:var(--bg-input,#1a1a1a);padding:6px;border-radius:6px">${esc(d.state_md)}</pre></details>` : ""}
    <div style="max-height:45vh;overflow:auto">${rows || "Adım kaydı yok."}</div>
    <div style="display:flex;gap:6px;margin-top:10px;flex-wrap:wrap">
      ${isRunning ? `<button class="ir-plan" style="font-size:11.5px">✎ planı düzenle</button>` : ""}
      ${d.status !== "running" ? `<button class="ir-resume" style="font-size:11.5px">▶ kaldığı yerden devam</button>` : ""}
      <button class="ir-up" style="font-size:11.5px" title="Sonuç iyi">👍</button>
      <button class="ir-down" style="font-size:11.5px" title="Sonuç kötü">👎</button>
      <button class="ir-del" style="font-size:11.5px;color:var(--danger,#e05555)">🗑 sil</button>
    </div>
    <div class="ir-fb" style="font-size:11px;color:var(--text-dim);margin-top:4px"></div>
  </div>`;
}

async function islerDetail(rid) {
  const esc = escapeHtml;
  const html = await _islerDetailHtml(rid);
  const ov = detailModal(`🧭 ${esc(((await api(`/api/agentruns/${encodeURIComponent(rid)}`)).message || "").slice(0, 60))}`, html);
  const root = ov && ov.querySelector("[data-ird]");
  if (!root) return;
  const wire = () => {
    root.querySelectorAll(".ir-skip,.ir-cancel").forEach(b =>
      b.onclick = async () => {
        const kind = b.classList.contains("ir-skip") ? "skip" : "cancel";
        try {
          await api(`/api/agentruns/${encodeURIComponent(rid)}/steps/${b.dataset.idx}/${kind}`, {method: "POST"});
          b.textContent = kind === "skip" ? "⏭" : "⏹";
        } catch (_) { toast("Adım güncellenemedi"); }
      });
    const pl = root.querySelector(".ir-plan");
    if (pl) pl.onclick = async () => {
      const rec = await api(`/api/agentruns/${encodeURIComponent(rid)}`);
      const cur = (rec.plan || []).join("\n");
      const raw = prompt("Plan adımları (satır satır):", cur);
      if (raw === null) return;
      const lines = raw.split(/\r?\n/).map(s => s.trim()).filter(Boolean);
      const res = await api(`/api/agentruns/${encodeURIComponent(rid)}/plan`,
        {method: "PUT", headers: {"Content-Type": "application/json"},
         body: JSON.stringify({steps: lines, extend: false})});
      toast(res.ok ? `✅ ${lines.length} adım güncellendi` : "Hata");
    };
    const rs = root.querySelector(".ir-resume");
    if (rs) rs.onclick = async () => {
      const rec = await api(`/api/agentruns/${encodeURIComponent(rid)}`);
      const msg = rec?.message || "";
      if (!msg) { toast("Bu çalışma sürdürülemiyor"); return; }
      $("#input").value = msg;
      pendingResumeRunId = rid;
      $("#input").focus();
      if (typeof send === "function") send();
      ov.remove();
    };
    root.querySelectorAll(".ir-up,.ir-down").forEach(b =>
      b.onclick = async () => {
        const vote = b.classList.contains("ir-up") ? "up" : "down";
        try {
          const fr = await api(`/api/agentruns/${encodeURIComponent(rid)}/feedback`,
            {method: "POST", headers: {"Content-Type": "application/json"},
            body: JSON.stringify({vote, detail: "isler-panel"})});
          root.querySelector(".ir-fb").textContent =
            fr.ok ? "Teşekkürler — geri bildirim kaydedildi" : "Kaydedilemedi";
        } catch (_) { toast("Geri bildirim kaydedilemedi"); }
      });
    const _ckPost = body => api(
      `/api/agentruns/${encodeURIComponent(rid)}/checkpoints/restore`,
      {method: "POST", headers: {"Content-Type": "application/json"},
       body: JSON.stringify(body)});
    root.querySelectorAll(".ir-ck-one").forEach(b =>
      b.onclick = async () => {
        if (!await uiConfirm("Bu dosya run öncesi haline döndürülsün mü?", {danger: true})) return;
        try {
          const res = await _ckPost({index: +b.dataset.idx});
          toast(res.ok ? "✅ Geri yüklendi" : "Hata");
          ov.remove(); await islerDetail(rid);
        } catch (_) { toast("Geri yükleme başarısız"); }
      });
    const ca = root.querySelector(".ir-ck-all");
    if (ca) ca.onclick = async () => {
      if (!await uiConfirm("Run'ın değiştirdiği TÜM dosyalar run öncesi haline döndürülsün mü? (yeni dosyalar silinir)", {danger: true})) return;
      try {
        const res = await _ckPost({});
        const n = (res.restored || []).length + (res.deleted || []).length;
        toast(res.ok ? `✅ ${n} dosya geri alındı` : "Hata");
        ov.remove(); await islerDetail(rid);
      } catch (_) { toast("Geri yükleme başarısız"); }
    };
    const dl = root.querySelector(".ir-del");
    if (dl) dl.onclick = async () => {
      if (!await uiConfirm("Bu çalışma kaydı silinsin mi?", {danger: true})) return;
      await api(`/api/agentruns/${encodeURIComponent(rid)}`, {method: "DELETE"});
      ov.remove(); toast("Kayıt silindi"); renderIsler();
    };
    const cv = root.querySelector(".ir-conv");
    if (cv) cv.onclick = e => {
      e.preventDefault();
      ov.remove();
      openSection("sohbetler");
      setTimeout(() => openConversation(cv.dataset.cid), 300);
    };
    root.querySelectorAll(".ir-chain").forEach(a =>
      a.onclick = async e => {
        e.preventDefault();
        const nid = a.dataset.rid;
        if (!nid) return;
        ov.remove();
        await islerDetail(nid);
      });
  };
  wire();
  // Çalışan run — 3sn'de bir adım durumunu yokla; bitince tazele
  const rec = await api(`/api/agentruns/${encodeURIComponent(rid)}`);
  if (rec.status === "running" && !_IR_POLL[rid]) {
    _IR_POLL[rid] = setInterval(async () => {
      if (!document.body.contains(ov)) {
        clearInterval(_IR_POLL[rid]); delete _IR_POLL[rid]; return;
      }
      try {
        const ev = await api(`/api/agentruns/${encodeURIComponent(rid)}/events`);
        if (ev.done) {
          clearInterval(_IR_POLL[rid]); delete _IR_POLL[rid];
          ov.remove();
          toast(`🧭 Çalışma bitti: ${ev.status}`);
          renderIsler();
        }
      } catch (_) {}
    }, 3000);
  }
}

function fmtMs(ms) {
  if (ms == null) return "—";
  return ms >= 60000 ? `${(ms / 60000).toFixed(1)} dk`
                    : `${(ms / 1000).toFixed(1)} sn`;
}
