// Marjio web arayuzu — index.html'den bolunen modul.
// Klasik script: ust seviye let/const/fonksiyonlar dosyalar
// arasinda global kapsamda paylasilir; yukleme sirasi onemli.

let activeConvId = null;
let _convProject = "";   // aktif sohbetin projesi (proje-seçici kilidi)
let activeStream = null;   // N3 — aktif SSE akışı (AbortController + stream_id)
let _convShown = 5;   // M7: ilk 5 sohbet, fazlası "daha fazla göster"

async function renderSohbetler() {
  if (activeSec !== "sohbetler") return;   // geç kalan render paneli ezmesin
  const p = $("#panel");
  const _scrollKeep = p.scrollTop;   // yeniden çizimde kaydırma korunur
  p.innerHTML = `
    <div class="panel-section"><h3>Sohbetler</h3>
      <div style="display:flex;gap:6px;margin-bottom:8px">
        <button id="conv-export" style="flex:1;font-size:11.5px" title="Tüm sohbetleri JSON olarak indir">⤓ Dışa aktar</button>
        <button id="conv-import" style="flex:1;font-size:11.5px" title="JSON yedeğinden içe aktar">⤒ İçe aktar</button>
        <input type="file" id="conv-import-file" accept=".json" style="display:none">
      </div>
      <input id="arch-q" placeholder="Geçmişte ara…" style="width:100%;margin-bottom:4px;font-size:12.5px">
      <label style="font-size:11px;color:var(--text-dim);display:flex;gap:5px;align-items:center;margin-bottom:6px">
        <input type="checkbox" id="arch-sem"> anlamsal arama (bge-m3)</label>
      <div id="arch-results"></div>
      <button id="conv-new" style="width:100%;font-size:12.5px;margin-bottom:6px">+ Yeni sohbet</button>
      <div id="conv-list" style="margin-top:8px"></div>
      <input id="conv-filter" placeholder="Sohbet ara (başlık)…"
        style="width:100%;margin-top:6px;font-size:12px;padding:5px 8px;
        border-radius:6px;border:1px solid var(--border);
        background:var(--bg);color:var(--text)">
    </div>`;
  $("#conv-export").onclick = async () => {
    const d = await api("/api/conversations-export");
    const blob = new Blob([JSON.stringify(d, null, 1)], {type: "application/json"});
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = "marjio-sohbetler-" + new Date().toISOString().slice(0,10) + ".json";
    a.click(); URL.revokeObjectURL(a.href);
    toast("⤓ " + (d.items || []).length + " sohbet dışa aktarıldı");
  };
  $("#conv-import").onclick = () => $("#conv-import-file").click();
  $("#conv-import-file").onchange = async e => {
    const f = e.target.files[0]; if (!f) return;
    try {
      const d = JSON.parse(await f.text());
      const r = await api("/api/conversations-import", {method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({items: d.items || d})});
      toast(r.ok ? `⤒ ${r.imported} sohbet içe aktarıldı` : "İçe aktarma başarısız");
      renderSohbetler();
    } catch (err) { toast("Geçersiz dosya: " + err); }
    e.target.value = "";
  };
  // SQLite FTS5 arşiv araması — tüm sohbet geçmişinde tam metin
  let archTimer = null;
  $("#arch-q").addEventListener("input", e => {
    clearTimeout(archTimer);
    const q = e.target.value.trim();
    if (q.length < 3) { $("#arch-results").innerHTML = ""; return; }
    archTimer = setTimeout(async () => {
      try {
        const sem = $("#arch-sem")?.checked;
        const url = sem ? "/api/archive/semantic" : "/api/archive/search";
        const r = await api(`${url}?q=${encodeURIComponent(q)}&limit=8`);
        const items = r.items || r.results || [];
        $("#arch-results").innerHTML = (r.items || []).map(m =>
          `<div class="proj-item" style="flex-direction:column;align-items:stretch;gap:2px"
             onclick="archOpen('${m.conversation_id}')">
            <small style="color:var(--accent)">${escapeHtml((m.content||"").slice(0,90))}…</small>
            <small style="color:var(--text-dim)">${m.role} · ${new Date(m.ts*1000).toLocaleDateString("tr-TR")}</small>
          </div>`).join("") || '<small style="color:var(--text-dim)">Sonuç yok</small>';
      } catch (e) { /* sessiz */ }
    }, 350);
  });
  $("#conv-new").onclick = async () => {
    const r = await api("/api/conversations", {method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({project_id: $("#project-select").value || null})});
    if (r.conversation) {
      // openConversation mesaj alanını da temizler — eskiden yalnızca
      // başlık/proje güncelleniyor, ÖNCEKİ sohbetin mesajları ekranda
      // kalıyordu ("yeni sohbet açtım ama içerik değişmedi" bug'ı).
      await openConversation(r.conversation.id);
      renderSohbetler();
    }
  };
  const [d, prj] = await Promise.all([
    api("/api/conversations"), api("/api/projects")]);
  const projName = id => (prj.projects || []).find(x => x.id === id)?.name || "Projesiz";
  const list = $("#conv-list");
  if (!d.items?.length) {
    list.innerHTML = '<div style="text-align:center;color:var(--text-dim);padding:20px 0">🗨<br><small>Henüz sohbet yok — ilk mesajını yaz</small></div>';
    return;
  }
  // çoklu seçim modu
  const selMode = localStorage.getItem("jc_conv_select") === "1";
  const selSet = new Set(JSON.parse(localStorage.getItem("jc_conv_sel") || "[]"));
  if (selMode) {
    const bar = document.createElement("div");
    bar.style.cssText = "display:flex;gap:6px;margin-bottom:6px";
    bar.innerHTML = `<button id="sel-all" style="flex:1;font-size:11px">Tümünü seç</button>
      <button id="sel-del" style="flex:1;font-size:11px;color:var(--danger,#e06c75)">Seçilenleri sil (${selSet.size})</button>
      <button id="sel-off" style="font-size:11px">✕</button>`;
    list.appendChild(bar);
    $("#sel-all").onclick = () => {
      d.items.forEach(c => selSet.add(c.id));
      localStorage.setItem("jc_conv_sel", JSON.stringify([...selSet]));
      renderSohbetler();
    };
    $("#sel-del").onclick = async () => {
      if (!selSet.size || !await uiConfirm(`${selSet.size} sohbet silinsin mi?`, {danger:true})) return;
      for (const id of selSet)
        await api(`/api/conversations/${id}`, {method: "DELETE"});
      if (selSet.has(activeConvId)) {
        activeConvId = null; messages.innerHTML = "";
        renderChatHead(null); syncProjectLock(null);
        _serverPins = new Set(); renderPins();
      }
      localStorage.setItem("jc_conv_sel", "[]");
      renderSohbetler();
    };
    $("#sel-off").onclick = () => {
      localStorage.setItem("jc_conv_select", "0");
      localStorage.setItem("jc_conv_sel", "[]");
      renderSohbetler();
    };
  } else {
    const mb = document.createElement("button");
    mb.textContent = "☑ Çoklu seçim";
    mb.style.cssText = "width:100%;font-size:11px;margin-bottom:6px;opacity:.8";
    mb.onclick = () => { localStorage.setItem("jc_conv_select", "1");
      localStorage.setItem("jc_conv_sel", "[]"); renderSohbetler(); };
    list.appendChild(mb);
  }
  const convPins = JSON.parse(localStorage.getItem("jc_conv_pins") || "[]");
  // katlanmış proje grupları — localStorage'da kalıcı
  const collapsedGroups = new Set(
    JSON.parse(localStorage.getItem("jc_conv_groups") || "[]"));
  const gkeyOf = pid => pid || "__none__";
  const items = [...d.items].sort((a, b) =>
    (convPins.includes(b.id) - convPins.includes(a.id)) ||
    (b.updated_at || 0) - (a.updated_at || 0));
  // proje bazlı gruplama — birden çok proje varsa başlık göster.
  // Silinmiş/bilinmeyen project_id'ler "Projesiz"e düşer — yoksa her
  // yetim sohbet kendi "Projesiz (1)" başlığıyla ayrı görünür.
  const validPids = new Set((prj.projects || []).map(x => x.id));
  const groups = new Map();
  for (const c of items) {
    const pid = c.project_id;
    const k = (pid && validPids.has(pid)) ? pid : "";
    if (!groups.has(k)) groups.set(k, []);
    groups.get(k).push(c);
  }
  const showGroups = groups.size > 1;
  const rowFor = (c, gkey) => {
    const row = document.createElement("div");
    row.className = "proj-item" + (c.id === activeConvId ? " active" : "");
    row.dataset.gkey = gkey;
    row.style.cssText = "display:flex;align-items:center;gap:8px";
    row.dataset.ctitle = (c.title || "").toLowerCase();
    if (selMode) {
      const cb = document.createElement("input");
      cb.type = "checkbox"; cb.checked = selSet.has(c.id);
      cb.onclick = e => { e.stopPropagation();
        cb.checked ? selSet.add(c.id) : selSet.delete(c.id);
        localStorage.setItem("jc_conv_sel", JSON.stringify([...selSet]));
        renderSohbetler(); };
      row.appendChild(cb);
    }
    const pinned = convPins.includes(c.id);
    const pin = document.createElement("button");
    pin.textContent = pinned ? "📌" : "▫";
    pin.title = "Sabitle / kaldır";
    pin.style.cssText = "background:none;border:none;cursor:pointer;font-size:12px;color:var(--text-dim)";
    pin.onclick = async (e) => { e.stopPropagation();
      const arr = JSON.parse(localStorage.getItem("jc_conv_pins") || "[]");
      const i = arr.indexOf(c.id);
      if (i >= 0) arr.splice(i, 1); else arr.push(c.id);
      localStorage.setItem("jc_conv_pins", JSON.stringify(arr));
      renderSohbetler();
    };
    row.appendChild(pin);
    const titleEl = document.createElement("span");
    titleEl.style.cssText = "flex:1;min-width:0;cursor:text;display:-webkit-box;" +
      "-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden;" +
      "overflow-wrap:anywhere;line-height:1.35";
    titleEl.title = `${c.title} — çift tıkla: yeniden adlandır`;
    titleEl.textContent = c.title;
    titleEl.ondblclick = (e) => { e.stopPropagation();
      const inp = document.createElement("input");
      inp.value = c.title;
      inp.style.cssText = "flex:1;font-size:12.5px;padding:2px 6px";
      titleEl.replaceWith(inp); inp.focus(); inp.select();
      const commit = save => {
        const t = inp.value.trim();
        if (save && t && t !== c.title) {
          api(`/api/conversations/${c.id}`, {method: "PATCH",
            headers: {"Content-Type": "application/json"},
            body: JSON.stringify({title: t})}).then(renderSohbetler);
        } else renderSohbetler();
      };
      inp.onkeydown = ev => {
        if (ev.key === "Enter") commit(true);
        else if (ev.key === "Escape") commit(false);
        ev.stopPropagation();
      };
      inp.onblur = () => commit(false);
    };
    const txtWrap = document.createElement("div");
    txtWrap.style.cssText = "flex:1;min-width:0;display:flex;" +
      "flex-direction:column;gap:1px";
    titleEl.style.flex = "none";
    titleEl.style.width = "100%";
    txtWrap.appendChild(titleEl);
    // WhatsApp köprüsü konuşmaları "WhatsApp <num>" başlıklı açılır —
    // listede ayırt edici rozet.
    if (/^whatsapp\s/i.test(c.title || "")) {
      const bd = document.createElement("span");
      bd.textContent = "WA";
      bd.title = "WhatsApp köprüsü konuşması";
      bd.style.cssText = "flex:none;align-self:flex-start;font-size:8.5px;" +
        "font-weight:700;color:#fff;background:#25D366;border-radius:3px;" +
        "padding:0 4px;line-height:14px;margin-bottom:1px";
      txtWrap.insertBefore(bd, titleEl);
    }
    // son mesaj önizlemesi — "hangi sohbet neydi" listede görünür
    if (c.last_msg?.text) {
      const sn = document.createElement("small");
      sn.style.cssText = "color:var(--text-dim);font-size:10.5px;" +
        "overflow:hidden;text-overflow:ellipsis;white-space:nowrap";
      sn.textContent = (c.last_msg.role === "user" ? "👤 " : "🤖 ") +
        c.last_msg.text;
      sn.title = c.last_msg.text;
      txtWrap.appendChild(sn);
    }
    row.appendChild(txtWrap);
    if (c.has_checkpoint) {
      const ck = document.createElement("span");
      ck.textContent = "⏸";
      ck.title = "Yarım görev — tıkla: sohbeti aç ve 'devam et' hazırla";
      ck.style.cssText = "cursor:pointer;font-size:12px;flex:none";
      ck.onclick = (e) => { e.stopPropagation();
        openConversation(c.id);
        setTimeout(() => { const i = $("#input");
          if (i) { i.value = "devam et"; i.focus(); } }, 300); };
      row.appendChild(ck);
    }
    const cnt = document.createElement("small");
    cnt.textContent = `${c.message_count || 0} · ${new Date(c.updated_at*1000).toLocaleDateString("tr-TR")}`;
    row.appendChild(cnt);
    row.onclick = () => {
      if (selMode) {
        selSet.has(c.id) ? selSet.delete(c.id) : selSet.add(c.id);
        localStorage.setItem("jc_conv_sel", JSON.stringify([...selSet]));
        renderSohbetler(); return;
      }
      openConversation(c.id);
    };
    const del = document.createElement("button");
    del.textContent = "✕"; del.title = "Sil";
    del.style.cssText = "background:none;border:none;color:var(--text-dim);cursor:pointer;font-size:12px";
    del.onclick = async (e) => { e.stopPropagation();
      if (!await uiConfirm(`"${c.title}" silinsin mi? Bu işlem geri alınamaz.`, {danger:true})) return;
      await api(`/api/conversations/${c.id}`, {method: "DELETE"});
      if (activeConvId === c.id) {
        activeConvId = null; messages.innerHTML = "";
        renderChatHead(null); syncProjectLock(null);
        _serverPins = new Set(); renderPins();
      }
      renderSohbetler(); };
    row.appendChild(del);
    return row;
  };
  // gruplu render: proje başına başlık — tıklanabilir katlama
  for (const [pid, cs] of groups) {
    const gkey = gkeyOf(pid);
    if (showGroups) {
      const col = collapsedGroups.has(gkey);
      const h = document.createElement("div");
      h.className = "conv-group-h";
      h.dataset.gkey = gkey;
      h.style.cssText = "font-size:11px;color:var(--text-dim);margin:10px 0 4px;" +
        "font-weight:600;cursor:pointer;user-select:none";
      h.textContent = `${col ? "▸" : "▾"} ` +
        (pid ? projName(pid) : "Projesiz") + ` (${cs.length})`;
      h.title = col ? "Grubu genişlet" : "Grubu katla";
      h.onclick = () => {
        col ? collapsedGroups.delete(gkey) : collapsedGroups.add(gkey);
        localStorage.setItem("jc_conv_groups",
          JSON.stringify([...collapsedGroups]));
        renderSohbetler();
      };
      list.appendChild(h);
    }
    cs.forEach(c => list.appendChild(rowFor(c, gkey)));
  }
  // M7: ilk 5 sohbet görünür; kalanlar "daha fazla göster" ile açılır.
  const applyConvLimit = () => {
    const q = ($("#conv-filter")?.value || "").trim().toLowerCase();
    const rows = [...list.querySelectorAll(".proj-item")];
    rows.forEach((r, i) => {
      const extra = i >= _convShown;
      const matches = !q || (r.dataset.ctitle || "").includes(q);
      const gcol = collapsedGroups.has(r.dataset.gkey || "__none__");
      r.style.display = !gcol && (!extra || q) && matches ? "" : "none";
    });
    // grup başlıkları: katlıysa her zaman görünür; değilse altında
    // görünür satır yoksa gizle
    for (const h of list.querySelectorAll(".conv-group-h")) {
      if (collapsedGroups.has(h.dataset.gkey || "__none__")) {
        h.style.display = ""; continue;
      }
      let n = h.nextElementSibling, any = false;
      while (n && !n.classList.contains("conv-group-h")) {
        if (n.classList.contains("proj-item") &&
            n.style.display !== "none") { any = true; break; }
        n = n.nextElementSibling;
      }
      h.style.display = any ? "" : "none";
    }
    const mb = $("#conv-more");
    if (mb) mb.style.display = (!q && rows.length > _convShown) ? "" : "none";
  };
  if (items.length > _convShown) {
    const more = document.createElement("button");
    more.id = "conv-more";
    more.textContent = `Daha fazla göster (${items.length - _convShown})`;
    more.style.cssText = "width:100%;font-size:11.5px;margin-top:6px";
    more.onclick = () => { _convShown += 5; renderSohbetler(); };
    list.appendChild(more);
  }
  applyConvLimit();
  // başlık filtresi — DOM'da gizle/göster, yeniden çizim yok
  const cf = $("#conv-filter");
  if (cf) cf.oninput = applyConvLimit;
  p.scrollTop = _scrollKeep;
}

function renderMsgEl(m) {
  if (m.role !== "user" && m.role !== "assistant") return null;
  addDateSep(m.ts || Date.now() / 1000);
  // S26/F12 — eski kayıtlarda kalmış ham ```tool blokları tekrar görünmesin.
  const content = m.role === "assistant"
    ? stripToolBlocks(m.content || "") : (m.content || "");
  const el = addMsg(content, m.role === "user" ? "user" : "bot",
                    undefined, m.ts);
  // mutlak mesaj indeksi (sayfalama öncesi ham liste konumu) —
  // düzenleme/dallanma/kırpma bu indeksle çalışır, DOM sırasıyla değil.
  if (el && m.idx !== undefined) el.dataset.aidx = String(m.idx);
  if (m.role === "assistant") {
    applyRich(el);
    if (m.meta?.artifacts?.length) addArtifacts(el, m.meta.artifacts);
    if (m.meta?.sources?.length) attachSources(el, m.meta.sources);
    attachMemories(el, m.meta?.memories);
    attachToolsBadges(el, m.meta?.tools, m.meta?.sources);
    attachParseBadge(el, m.meta?.unparsed_tool_blocks);
    attachHealthBadge(el, m.meta?.health);
    attachTrace(el, m.meta?.trace);
    attachProcedure(el, m.meta?.procedure);
    const _mh = {tools: m.meta?.tools, sources: m.meta?.sources,
                 report: m.meta?.report, timeline: m.meta?.timeline};
    attachSteps(el, _mh); attachTimeline(el, _mh); attachResultReport(el, _mh);
  }
  return el;
}

// vektör hafızadan kullanılan anılar — katlanabilir küçük liste
function attachMemories(el, mems) {
  if (!el || !Array.isArray(mems) || !mems.length) return;
  if (el.querySelector(".mem-box")) return;
  const d = document.createElement("details");
  d.className = "mem-box";
  d.style.cssText = "margin-top:4px;font-size:11px;color:var(--text-dim)";
  d.innerHTML = `<summary style="cursor:pointer;opacity:.85">` +
    `🧠 ${mems.length} anı kullanıldı</summary>` +
    mems.map(mm => `<div style="margin:2px 0 2px 14px">· ` +
      `${escapeHtml((mm.text || "").slice(0, 160))}` +
      ` <span style="opacity:.55">${(mm.score || 0).toFixed(2)}</span></div>`
    ).join("");
  (el.querySelector(".meta") || el).appendChild(d);
}

// ---------- kaynak gösterimi ----------
function domainOf(u) {
  try { return new URL(u).hostname.replace(/^www\./, ""); }
  catch (e) { return u || ""; }
}
function attachSources(el, sources) {
  if (!sources?.length) return;
  const bar = document.createElement("div");
  bar.className = "src-bar";
  bar.innerHTML = `<span class="src-label">📚 ${sources.length} kaynak</span>` +
    sources.map((s, i) =>
      `<button class="src-chip" data-i="${i}" title="${escapeHtml(s.url)}">` +
      `${i + 1} · ${escapeHtml((s.title || domainOf(s.url) || "").slice(0, 42))}</button>`
    ).join("");
  el.appendChild(bar);
  bar.querySelectorAll(".src-chip").forEach(b =>
    b.onclick = () => openSourcesPanel(sources, +b.dataset.i));
}
function openSourcesPanel(sources, focus) {
  const list = $("#sources-list");
  const thumb = u => `/api/favicon?url=${encodeURIComponent(u || "")}`;
  list.innerHTML = sources.map((s, i) => {
    const url = escapeHtml(s.url || "");
    return `<div class="src-card${i === focus ? " focus" : ""}"
      data-url="${escapeHtml(s.url || "")}" data-i="${i}">
      <div class="src-thumb-wrap" title="${escapeHtml(domainOf(s.url))}">
        <span class="src-ph">🌐</span>
        ${s.url ? `<img class="src-thumb" src="${thumb(s.url)}" alt=""
          loading="lazy" referrerpolicy="no-referrer">` : ""}
      </div>
      <div class="src-body">
        <div class="src-card-t"><a href="${url}" data-bp="${url}"
          title="Panelde aç">${escapeHtml(s.title || s.url || "kaynak")}</a></div>
        <div class="src-card-u">${escapeHtml(domainOf(s.url))} ·
          <a href="${url}" target="_blank" rel="noopener">↗ yeni sekme</a></div>
        ${s.snippet ? `<div class="src-card-s">${escapeHtml(s.snippet)}</div>` : ""}
      </div>
    </div>`;
  }).join("");
  // favicon yüklenemezse 🌐 yer tutucu görünür kalır
  list.querySelectorAll(".src-thumb").forEach(img => {
    img.onerror = () => img.remove();
    img.onload = () => {
      const ph = img.parentElement?.querySelector(".src-ph");
      if (ph) ph.style.display = "none";
    };
  });
  $("#sources-panel").classList.add("open");
  list.querySelectorAll("a[data-bp]").forEach(a => a.onclick = e => {
    e.preventDefault();
    bpOpen(a.dataset.bp);
  });
  const f = list.querySelector(".src-card.focus");
  if (f) f.scrollIntoView({block: "nearest"});
  // M10(b): odaktaki kart için og:image önizlemesi (opsiyonel, bloklamaz)
  const focusCard = f || list.querySelector(".src-card");
  const focusUrl = focusCard?.dataset.url;
  if (focusUrl) {
    fetch(`/api/linkpreview?url=${encodeURIComponent(focusUrl)}`)
      .then(r => r.ok ? r.json() : null)
      .then(meta => {
        if (!meta?.og_image) return;
        const img = focusCard.querySelector(".src-thumb");
        if (!img) return;
        img.src = `/api/favicon?raw=1&url=${encodeURIComponent(meta.og_image)}`;
        img.onload = () => {
          const ph = img.parentElement?.querySelector(".src-ph");
          if (ph) ph.style.display = "none";
        };
        img.onerror = () => img.remove();
      })
      .catch(() => {});
  }
}

// ---------- bağlam paneli (N1) + araç rozetleri (N2) ----------
// ---------- N2 — kanıt/provenance rozetleri ----------
const TOOL_KINDS = [
  { key: "web", icon: "🌐", label: "arama",
    match: /web|search|ara|fetch|url|research|linkpreview/i },
  { key: "source", icon: "🔍", label: "kaynak" },
  { key: "file", icon: "📄", label: "dosya",
    match: /file|dosya|edit|write|read|ls|diff|git|code/i },
  { key: "cmd", icon: "⚙️", label: "komut",
    match: /cmd|command|shell|terminal|calistir|run/i },
  { key: "media", icon: "🎬", label: "medya",
    match: /media|stt|tts|video|image|gorsel|audio|transcri/i },
];
function _toolKind(name) {
  const s = String(name || "");
  return (TOOL_KINDS.find(k => k.match && k.match.test(s)) || {key: "other", icon: "🧩", label: "araç"});
}
function attachToolsBadges(el, tools, sources) {
  if (!el || el.querySelector(".tool-badges")) return;
  const arr = Array.isArray(tools) ? tools.filter(v => v != null).map(String) : [];
  const srcN = Array.isArray(sources) ? sources.length : 0;
  if (!arr.length && !srcN) return;
  const groups = new Map();
  arr.forEach(t => {
    const k = _toolKind(t);
    if (!groups.has(k.key)) groups.set(k.key, {icon: k.icon, label: k.label, names: [], n: 0});
    const g = groups.get(k.key); g.n++; g.names.push(t);
  });
  if (srcN) groups.set("source", {icon: "🔍", label: "kaynak", names: [], n: srcN});
  const bar = document.createElement("div");
  bar.className = "tool-badges";
  groups.forEach(g => {
    const b = document.createElement("span");
    b.className = "tool-badge";
    b.textContent = `${g.icon} ${g.n} ${g.label}`;
    b.title = g.names.length ? g.names.join("\n") : `${g.n} web kaynağı`;
    b.dataset.timeline = "1";
    bar.appendChild(b);
  });
  const meta = el.querySelector(".meta");
  (meta || el).appendChild(bar);
}

// R2 — ham ```tool bloğu gizlenir; yerine açıklaması olan, katlanabilir
// bir uyarı rozeti gösterilir. Sayı arşiv meta'sından da gelir.
function attachParseBadge(el, n) {
  if (!el || !n || el.querySelector(".parse-warn")) return;
  const count = Number(n) || 0;
  if (!count) return;
  const d = document.createElement("details");
  d.className = "parse-warn";
  const sum = document.createElement("summary");
  sum.textContent = `⚠ ${count} araç çağrısı anlaşılamadı`;
  d.appendChild(sum);
  const body = document.createElement("div");
  body.textContent = "Model tanınmayan bir araç formatı üretti; ham blok "
    + "sohbete eklenmedi. Yanıtı yeniden deneyebilir veya farklı bir model "
    + "seçebilirsin. Ayrıntı günlükte 'Parse edilemeyen tool bloğu' kaydında.";
  d.appendChild(body);
  (el.querySelector(".meta") || el).appendChild(d);
}

// PLAN-3.0 Faz 1 — tur sağlık rozeti: yalnızca warn/bad görünür
// (ok sessiz kalır — sağlıklı turda gürültü olmaz).
function attachHealthBadge(el, h) {
  if (!el || !h || el.querySelector(".health-badge")) return;
  const lvl = h.level;
  if (lvl !== "warn" && lvl !== "bad") return;
  const icon = lvl === "bad" ? "🔴" : "🟡";
  const d = document.createElement("details");
  d.className = "health-badge";
  const sum = document.createElement("summary");
  sum.textContent = `${icon} tur sağlığı %${h.score || 0}`;
  d.appendChild(sum);
  const body = document.createElement("div");
  body.textContent = (h.reasons || []).join("; ") ||
    "Turda hata sinyali var — ayrıntı günlükte 'Sağlıksız tur' kaydında.";
  d.appendChild(body);
  (el.querySelector(".meta") || el).appendChild(d);
}

// Prosedürel bellek — turda benzer başarılı iş eşleştiyse "tekrar
// uygula" çipi; tıklayınca orijinal istek composer'a düşer, recall
// notu adımları tekrar enjekte eder.
function attachProcedure(el, proc) {
  if (!el || !proc || !proc.title || el.querySelector(".proc-chip")) return;
  const b = document.createElement("button");
  b.className = "proc-chip";
  b.style.cssText = "font-size:11px;padding:2px 10px;margin-left:6px;" +
    "border:1px solid var(--border);border-radius:10px;" +
    "background:transparent;color:var(--text-dim);cursor:pointer";
  b.textContent = `🔁 ${String(proc.title).slice(0, 40)}`;
  b.title = "Benzer iş daha önce başarılı tamamlandı — orijinal " +
    "isteği tekrar gönderir (adımlar prosedürel bellekten gelir)";
  b.onclick = () => {
    if (proc.sample) { $("#input").value = proc.sample; send(); }
  };
  (el.querySelector(".meta") || el).appendChild(b);
}

// PLAN-3.0 Faz 4.1 — karar izi: turun nasıl yönlendirildiği,
// hangi bağlam kaynaklarıyla ve hangi araçlarla cevaplandığı.
// Katlanır detay; her mesajda görünür ama gürültü çıkarmaz.
function attachTrace(el, tr) {
  if (!el || !tr || el.querySelector(".trace-box")) return;
  const lines = [];
  const route = tr.route || tr.backend || "?";
  lines.push(`Rota: ${route}` +
    (tr.intent ? ` · niyet: ${tr.intent}` : "") +
    (tr.model ? ` · model: ${tr.model}` : "") +
    (tr.mode ? ` · mod: ${tr.mode}` : ""));
  const ctx = [];
  if (tr.memories) ctx.push(`${tr.memories} anı`);
  if (tr.sources) ctx.push(`${tr.sources} kaynak`);
  if (tr.ctx_used != null && tr.ctx_limit)
    ctx.push(`ctx %${Math.round(100 * tr.ctx_used / tr.ctx_limit)}`);
  if (ctx.length) lines.push("Bağlam: " + ctx.join(", "));
  const tools = tr.tools || [];
  if (tools.length)
    lines.push(`Araçlar (${tr.steps || tools.length} adım): ` +
               [...new Set(tools)].slice(0, 8).join(", "));
  if (tr.health_score != null && tr.health_level !== "ok")
    lines.push(`Sağlık: ${tr.health_level === "bad" ? "🔴" : "🟡"} ` +
               `%${tr.health_score}`);
  const d = document.createElement("details");
  d.className = "trace-box mem-box";
  d.style.cssText = "margin-top:4px;font-size:11px;color:var(--text-dim)";
  const sum = document.createElement("summary");
  sum.style.cssText = "cursor:pointer;opacity:.85";
  sum.textContent = "🧭 karar izi";
  d.appendChild(sum);
  const body = document.createElement("div");
  body.style.cssText = "margin:2px 0 2px 14px;white-space:pre-wrap";
  body.textContent = lines.join("\n");
  d.appendChild(body);
  (el.querySelector(".meta") || el).appendChild(d);
}

// ---------- N1 — bağlam paneli (tıklanabilir mesajlar, geri alma) ----------
let _ctxState = null;
async function openCtxPanel() {
  const p = $("#ctx-panel");
  if (!p) return;
  p.classList.add("open");
  const forgetBtn = $("#ctx-forget"), fog = $("#ctx-fog-msg");
  forgetBtn.style.display = "none"; fog.textContent = "";
  try {
    const r = await api("/api/context");
    _ctxState = {data: r, selected: new Set()};
    const excl = new Set(r.excluded_indexes || []);
    $("#ctx-tokens").textContent =
      `~${r.tokens || 0} token · ${r.message_count || 0} mesaj` +
      (excl.size ? ` · ${excl.size} düşürülmüş` : "") +
      ` · sınır ${r.limit || 8192}`;
    const fl = $("#ctx-files");
    fl.innerHTML = "";
    (r.files || []).forEach(f => {
      const s = document.createElement("span"); s.textContent = f; fl.appendChild(s);
    });
    fl.classList.toggle("on", !!(r.files || []).length);
    const ml = $("#ctx-msgs"); ml.innerHTML = "";
    (r.msgs || []).forEach(m => {
      const d = document.createElement("button");
      d.type = "button";
      d.className = `ctx-m ${m.role}${excl.has(m.i) ? " excluded" : ""}`;
      d.textContent = `${m.role === "user" ? "👤" : "🤖"} ${m.text || ""}`.trim();
      d.title = excl.has(m.i) ? "Bağlamdan düşürüldü — geri eklemek için tıkla"
                              : "Bağlamdan düşürmek için tıkla";
      d.onclick = () => {
        const st = _ctxState.selected;
        if (st.has(m.i)) st.delete(m.i); else st.add(m.i);
        d.classList.toggle("selected", st.has(m.i));
        forgetBtn.style.display = st.size ? "inline-block" : "none";
        forgetBtn.textContent = st.size === 1 ? "Şunu unut / geri getir"
                                              : `${st.size} mesajı değiştir`;
      };
      ml.appendChild(d);
    });
  } catch (err) {
    toast("Bağlam yüklenemedi: " + (err?.message || "?"));
  }
}
$("#ctx-x")?.addEventListener("click", () => $("#ctx-panel").classList.remove("open"));
$("#ctx-chip")?.addEventListener("click", openCtxPanel);
document.addEventListener("click", async (ev) => {
  if (ev.target?.id === "ctx-forget") {
    if (!_ctxState || !_ctxState.selected.size) return;
    const {data, selected} = _ctxState;
    const excl = new Set(data.excluded_indexes || []);
    selected.forEach(i => { if (excl.has(i)) excl.delete(i); else excl.add(i); });
    try {
      const out = await api("/api/context/drop", {method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({conversation_id: data.conversation_id,
                              indexes: [...excl]})});
      $("#ctx-fog-msg").textContent = out.message || "Bağlam güncellendi.";
      openCtxPanel();
    } catch (err) { toast("Bağlam güncellenemedi: " + (err?.message || "?")); }
  }
  if (ev.target?.dataset?.timeline) {
    ev.target.closest(".msg")?.querySelector(".timeline")?.classList.toggle("open");
  }
  const ctrl = ev.target?.closest?.("[data-step-cancel],[data-step-skip]");
  if (ctrl) {
    // S20/F5 — her kontrol kendi run id'sini taşır; eski global id
    // başka bir mesajın run'ını işaret edebilir.
    const rid = ctrl.dataset.run
      || ctrl.closest("[data-run]")?.dataset.run || r_steps_run_id;
    if (!rid) return;
    const kind = ctrl.dataset.stepCancel ? "cancel" : "skip";
    const url = `/api/agentruns/${encodeURIComponent(rid)}/steps/${ctrl.dataset.idx}/${kind}`;
    try { await api(url, {method: "POST"}); ctrl.textContent = kind === "skip" ? "⏭ atlandı" : "⏹ iptal"; }
    catch (e) { toast("Adım güncellenemedi"); }
  }
});
let r_steps_run_id = "";
// N3 — kullanıcı "kaldığı yerden devam" seçtiğinde gönderilecek run id.
let pendingResumeRunId = null;

// ---------- O1/O2 — adım durumu ve zaman çizelgesi ----------
function _normSteps(r) {
  if (Array.isArray(r?.timeline?.steps)) return r.timeline.steps;
  if (Array.isArray(r?.steps)) return r.steps;
  if (Array.isArray(r?.plan?.steps)) return r.plan.steps;
  const tools = Array.isArray(r?.tools) ? r.tools : [];
  if (!tools.length) return [];
  return tools.map(t => ({label: String(t), title: String(t), status: "done"}));
}
function _stepText(s) {
  return String(s.label || s.title || s.tool || s.name || "adım");
}
function attachSteps(el, r) {
  if (!el || el.querySelector(".steps-bar")) return;
  const steps = _normSteps(r);
  if (!steps.length) return;
  if (r.run_id) r_steps_run_id = r.run_id;
  const bar = document.createElement("div");
  bar.className = "steps-bar";
  steps.slice(0, 12).forEach((s, i) => {
    const d = document.createElement("div");
    const done = s.status === "done" || s.done === true || s.ended_ts;
    d.className = "step-item" + (done ? " done" : "") +
      (s.skipped ? " skipped" : "") + (s.cancelled ? " cancelled" : "");
    const dur = s.duration_ms ? ` · ${Math.round(s.duration_ms)}ms` : "";
    d.textContent = `${done ? "✓" : (s.cancelled ? "⏹" : (s.skipped ? "⏭" : "○"))} ` +
      `${_stepText(s).slice(0, 52)}${dur}`;
    if (r.run_id && !done) {
      d.dataset.run = r.run_id; d.dataset.idx = String(i);
      const skip = document.createElement("button");
      skip.textContent = "atla"; skip.dataset.stepSkip = "1"; skip.dataset.idx = String(i);
      skip.className = "step-ctrl";
      const cancel = document.createElement("button");
      cancel.textContent = "iptal"; cancel.dataset.stepCancel = "1"; cancel.dataset.idx = String(i);
      cancel.className = "step-ctrl";
      d.append(" ", skip, " ", cancel);
    }
    bar.appendChild(d);
  });
  if (r.run_id) {
    const tools = document.createElement("div");
    tools.className = "steps-tools";
    // O5 — planı değiştir (backend endpoint'i vardı, UI eksikti).
    const edit = document.createElement("button");
    edit.textContent = "✎ planı düzenle"; edit.className = "step-ctrl";
    edit.onclick = async () => {
      const raw = prompt("Plan adımları (satır satır):",
        steps.map(_stepText).join("\n"));
      if (raw === null) return;
      const lines = raw.split(/\r?\n/).map(s => s.trim()).filter(Boolean);
      const res = await api(`/api/agentruns/${encodeURIComponent(r.run_id)}/plan`,
        {method: "PUT", headers: {"Content-Type": "application/json"},
         body: JSON.stringify({steps: lines, extend: false})});
      const err = apiErr(res);
      toast(err ? "❌ " + escapeHtml(err) : `✅ ${lines.length} adım güncellendi`);
      if (!err) bar.remove(), attachSteps(el, {...r, steps: lines.map(
        label => ({label, status: "pending"}))});
    };
    // N3 — kaldığı yerden devam: orijinal isteği resume_run_id ile gönder.
    const resume = document.createElement("button");
    resume.textContent = "▶ kaldığı yerden devam"; resume.className = "step-ctrl";
    resume.onclick = async () => {
      const rec = await api(`/api/agentruns/${encodeURIComponent(r.run_id)}`);
      const msg = rec?.run?.message || rec?.message || "";
      if (apiErr(rec) || !msg) { toast("Bu çalışma sürdürülemiyor"); return; }
      $("#input").value = msg;
      pendingResumeRunId = r.run_id;
      $("#input").focus();
      if (typeof send === "function") send();
    };
    tools.append(edit, " ", resume);
    bar.appendChild(tools);
  }
  el.appendChild(bar);
}
function attachTimeline(el, r) {
  if (!el || el.querySelector(".timeline")) return;
  const steps = _normSteps(r);
  if (!steps.length) return;
  const box = document.createElement("details");
  box.className = "timeline";
  const ms = r.timeline?.elapsed_ms || steps.reduce((a, s) => a + (s.duration_ms || 0), 0);
  box.innerHTML = `<summary>🔧 ${steps.length} adım${ms ? ` · ${(ms / 1000).toFixed(1)}sn` : ""}</summary>`;
  const ul = document.createElement("div");
  ul.className = "timeline-list";
  steps.forEach((s, i) => {
    const row = document.createElement("div");
    row.className = "timeline-row";
    const dur = s.duration_ms ? ` (${Math.round(s.duration_ms)}ms)` : "";
    row.innerHTML = `<b>${i + 1}.</b> ${escapeHtml(_stepText(s))}${escapeHtml(dur)}` +
      (s.detail ? `<div class="timeline-detail">${escapeHtml(String(s.detail).slice(0, 300))}</div>` : "");
    ul.appendChild(row);
  });
  box.appendChild(ul); el.appendChild(box);
}

// ---------- O4 — sonuç raporu ----------
function attachResultReport(el, r) {
  if (!el || el.querySelector(".result-card")) return;
  const rep = r.report;
  let lines = [];
  if (rep && typeof rep === "object") {
    if (rep.text) lines.push(rep.text);
    else lines.push(`✅ ${rep.files || 0} dosya · ${rep.tests || 0} test · ${rep.warnings || 0} uyarı`);
    if ((rep.changed_files || []).length)
      lines.push("📝 " + rep.changed_files.slice(0, 5).join(", "));
  } else {
    const n = Array.isArray(r.tools) ? r.tools.length : 0;
    const s = Array.isArray(r.sources) ? r.sources.length : 0;
    if (n) lines.push(`✅ ${n} araç kullanıldı`);
    if (s) lines.push(`📚 ${s} kaynak`);
  }
  if (!lines.length) return;
  const card = document.createElement("div");
  card.className = "result-card";
  card.innerHTML = `<b>İş tamamlandı</b><div class="result-steps">` +
    lines.map(l => `<div class="result-step">${escapeHtml(l)}</div>`).join("") + `</div>`;
  if (rep?.undo_available) {
    const undo = document.createElement("button");
    undo.className = "result-undo"; undo.textContent = "↩ Geri al";
    // S23/F8 — stub değil: anlık görüntüler Botlar panelinde; orayı aç
    // ve ilgili geri yükleme düğmesine yönlendir (diff+onay orada yapılır).
    undo.onclick = () => {
      openSection("botlar");
      setTimeout(() => {
        const b = $("#panel")?.querySelector(".sn-res");
        if (b) {
          b.scrollIntoView({block: "center"});
          b.style.outline = "2px solid var(--accent)";
        }
        toast("📸 Geri almak için işaretlenen anlık görüntüde 'geri yükle'ye bas.");
      }, 180);
    };
    card.appendChild(undo);
  }
  if (r.run_id) {
    const fb = document.createElement("div");
    fb.className = "result-feedback";
    [["👍", "up"], ["👎", "down"]].forEach(([icon, vote]) => {
      const b = document.createElement("button");
      b.textContent = icon; b.title = "Bu sonucu değerlendir";
      b.onclick = async () => {
        try {
          const fr = await api(`/api/agentruns/${encodeURIComponent(r.run_id)}/feedback`, {
            method: "POST", headers: {"Content-Type": "application/json"},
            body: JSON.stringify({vote, detail: "result-card"})});
          const err = apiErr(fr);
          fb.textContent = err ? "Kaydedilemedi" : "Teşekkürler";
          if (err) toast("❌ " + escapeHtml(err));
        } catch (e) { toast("Geri bildirim kaydedilemedi"); }
      };
      fb.appendChild(b);
    });
    card.appendChild(fb);
  }
  el.appendChild(card);
}


// ---------- docked tarayıcı paneli ----------
// Web URL → %60, lokal dosya/önizleme → %30. Genişlik ve taraf
// localStorage'da kalıcı; kenar drag ile ayarlanır (99-init).
const _frameableCache = {};
async function _isFrameable(url) {
  // iframe'i engelleyen siteler (X-Frame-Options / CSP) sidebar'da
  // boş görünür — önceden yokla, değilse harici tarayıcıya düş.
  if (url in _frameableCache) return _frameableCache[url];
  try {
    const r = await api(`/api/frameable?url=${encodeURIComponent(url)}`);
    _frameableCache[url] = !!r.frameable;
    return _frameableCache[url];
  } catch (e) { return true; }  // yoklama başarısızsa sidebar dene
}
function bpOpen(target) {
  const bp = $("#browser-panel");
  if (!bp) return;
  const isWeb = /^https?:\/\//i.test(target);
  if (isWeb) {
    _isFrameable(target).then(ok => {
      if (!ok) {
        window.open(target, "_blank");
        toast("Site sidebar'da gösterilemiyor — tarayıcıda açıldı");
        return;
      }
      _bpShow(target, true);
    });
    return;
  }
  _bpShow(target, false);
}
function _bpShow(target, isWeb) {
  const bp = $("#browser-panel");
  if (!bp) return;
  const frame = $("#bp-frame");
  frame.src = isWeb ? target
    : "/api/preview?path=" + encodeURIComponent(target);
  $("#bp-title").textContent = isWeb ? domainOf(target)
    : String(target).split(/[\\/]/).pop();
  $("#browser-panel").dataset.target = target;
  $("#sources-panel")?.classList.remove("open");
  bp.classList.add("open");
  if (typeof bpSetWidth === "function") bpSetWidth(isWeb ? 60 : 30);
}
function bpClose() {
  const bp = $("#browser-panel");
  if (!bp) return;
  bp.classList.remove("open");
  $("#bp-frame").src = "about:blank";
}
let _openGen = 0;   // openConversation nesil sayacı — yarış koruması
async function openConversation(cid) {
  const gen = ++_openGen;
  draftSave();          // eski sohbetin taslağını sakla
  let page, cinfo;
  try {
    [page, cinfo] = await Promise.all([
      api(`/api/conversations/${cid}/messages?limit=50`),
      api(`/api/conversations/${cid}`).catch(() => null)]);
  } catch (e) {
    if (gen === _openGen)
      toast("Sohbet açılamadı: " + (e.message || e));
    return;   // aktifConvId değişmedi — eski görünüm korunur
  }
  if (gen !== _openGen) return;   // daha yeni bir açılış var — bu artık bayat
  activeConvId = cid;
  draftLoad(cid);       // yeni sohbetin taslağını geri yükle
  renderChatHead(cinfo);
  syncProjectLock(cinfo);
  _serverPins = new Set((cinfo?.pins || []).map(_pinKey));
  messages.innerHTML = "";
  convHasMore = !!page.has_more;
  convOldestTs = page.items?.length ? page.items[0].ts : null;
  if (convHasMore) {
    const b = document.createElement("button");
    b.id = "older-btn";
    b.textContent = "↑ Daha eski mesajlar";
    b.style.cssText = "align-self:center;font-size:11.5px;padding:5px 14px;" +
      "border-radius:12px;background:var(--bg-elev);border:1px solid var(--border);" +
      "color:var(--text-dim);cursor:pointer";
    b.onclick = loadOlderMessages;
    messages.appendChild(b);
  }
  for (const m of (page.items || [])) renderMsgEl(m);
  if (!(page.items || []).length) renderEmptyStates?.();
  renderPins();
  _restoreQueuedInput(cid);
  closePanel();
}

let convHasMore = false, convOldestTs = null;
async function loadOlderMessages() {
  const cid = activeConvId, gen = _openGen;
  if (!cid || !convHasMore) return;
  const before = messages.scrollHeight;
  let page;
  try {
    page = await api(`/api/conversations/${cid}/messages` +
      `?before=${convOldestTs}&limit=50`);
  } catch (e) { return; }
  // fetch sürerken sohbet değiştiyse bu sayfa artık bayat —
  // eski sohbetin mesajları yeni görünümün üstüne eklenmesin.
  if (gen !== _openGen || cid !== activeConvId) return;
  const btn = $("#older-btn");
  const frag = document.createDocumentFragment();
  const scrollBefore = messages.scrollHeight;
  for (const m of (page.items || [])) {
    // renderMsgEl #messages sonuna ekler; sonra başa taşı
    renderMsgEl(m);
    const el = messages.lastElementChild;
    const sep = el.previousElementSibling;
    if (sep && sep.classList?.contains("date-sep")) frag.appendChild(sep);
    frag.appendChild(el);
  }
  if (btn) btn.replaceWith(frag);
  else {
    const afterPins = $("#pins-bar")?.nextSibling || messages.firstChild;
    messages.insertBefore(frag, afterPins);
  }
  messages.scrollTop += messages.scrollHeight - scrollBefore;
  convHasMore = !!page.has_more;
  convOldestTs = page.items?.length ? page.items[0].ts : convOldestTs;
  if (convHasMore) {
    const b = document.createElement("button");
    b.id = "older-btn";
    b.textContent = "↑ Daha eski mesajlar";
    b.style.cssText = $("#older-btn")?.style.cssText ||
      "align-self:center;font-size:11.5px;padding:5px 14px;border-radius:12px;" +
      "background:var(--bg-elev);border:1px solid var(--border);color:var(--text-dim);cursor:pointer";
    b.onclick = loadOlderMessages;
    const afterPins = $("#pins-bar")?.nextSibling || messages.firstChild;
    messages.insertBefore(b, afterPins);
  }
}

// escapeHtml artık 00-core.js'de (E1: tek kaynak).

// ---------- sohbet ----------
function fileUrl(path) {
  return "/api/media/file?path=" + encodeURIComponent(path);
}

async function speakText(btn, text) {
  if (btn) { btn.classList.add("loading"); btn.textContent = "…"; }
  try {
    const r = await api("/api/media/tts", {
      method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify({text: text.slice(0, 2000)}),
    });
    if (r.ok && r.path) {
      const a = new Audio(fileUrl(r.path));
      a.play();
      if (btn) { btn.classList.remove("loading"); btn.textContent = "🔊"; }
      return a;
    }
  } catch (e) {}
  if (btn) { btn.classList.remove("loading"); btn.textContent = "🔊"; }
}

function addMsg(text, who, imgPath, ts) {
  const d = document.createElement("div");
  d.className = "msg " + who;
  d.dataset.full = text;
  const txt = document.createElement("span");
  txt.className = "msg-text";
  txt.textContent = text;
  d.appendChild(txt);
  const acts = document.createElement("div");
  acts.className = "acts";
  const cp = document.createElement("button");
  cp.textContent = "📋"; cp.title = "Kopyala";
  cp.setAttribute("aria-label", "Mesaj kopyala");
  cp.onclick = () => {
    navigator.clipboard?.writeText(d.dataset.full || "").catch(() => {});
    cp.textContent = "✓"; setTimeout(() => cp.textContent = "📋", 800);
  };
  acts.appendChild(cp);
  const pin = document.createElement("button");
  pin.textContent = isPinned(text) ? "📌" : "▫";
  pin.title = "Sabitle / sabitlemeyi kaldır";
  pin.setAttribute("aria-label", "Sabitle / sabitlemeyi kaldir");
  pin.onclick = () => togglePin(d);
  acts.appendChild(pin);
  const del = document.createElement("button");
  del.textContent = "🗑"; del.title = "Mesajı sil";
  del.setAttribute("aria-label", "Mesaji sil");
  del.onclick = async () => {
    // aidx yoksa (az önce akan mesaj) mutlak indeks bilinmiyor —
    // sayfa yenilenmeden silme Backend'e yanlış indeks gönderebilir.
    if (d.dataset.aidx === undefined || !activeConvId) {
      toast("Bu mesaj henüz kaydedilmedi — sohbeti yeniden açıp deneyin");
      return;
    }
    if (!await uiConfirm("Bu mesaj silinecek. Devam?",
                         {danger: true})) return;
    const r = await api(
      `/api/conversations/${activeConvId}/messages/${d.dataset.aidx}`,
      {method: "DELETE"});
    const err = apiErr(r);
    if (err) { toast("❌ " + escapeHtml(err)); return; }
    toast("🗑 Mesaj silindi");
    await openConversation(activeConvId);
  };
  acts.appendChild(del);
  // dallanma düğmesi — user ve bot mesajlarında ortak
  const mkBranch = () => {
    const br = document.createElement("button");
    br.textContent = "⑂";
    br.title = "Buradan yeni sohbete dallan";
    br.setAttribute("aria-label", "Buradan yeni sohbete dallan");
    br.onclick = async () => {
      const msgs = [...messages.querySelectorAll(".msg")]
        .filter(m => m.dataset.full !== undefined);
      const di = msgs.indexOf(d);
      if (di < 0 || !activeConvId) return;
      const idx = d.dataset.aidx !== undefined ? +d.dataset.aidx : di;
      const r = await api(`/api/conversations/${activeConvId}/branch`, {
        method: "POST", headers: {"Content-Type": "application/json"},
        body: JSON.stringify({up_to: idx + 1})});
      if (r.conversation) {
        toast("⑂ Yeni dal: " + r.conversation.title);
        await openConversation(r.conversation.id);
        renderSohbetler();
      }
    };
    return br;
  };
  // "Buradan devam et" — yıkıcı olmayan ↻ alternatifi: seçilen user
  // mesajından ÖNCEKİLER yeni bir dal konuşmasına kopyalanır, input'a
  // mesaj metni ön-doldurulur → düzenleyip farklı yoldan devam
  // edebilirsin. Orijinal sohbet dokunulmaz kalır (truncate yok).
  const prevUserEl = () => {
    let n = d.previousElementSibling;
    while (n && !(n.classList?.contains("msg") &&
                  n.classList.contains("user")))
      n = n.previousElementSibling;
    return n;
  };
  const resumeFrom = async (userEl) => {
    if (!activeConvId || !userEl) return;
    const aidx = userEl.dataset.aidx;
    const text = userEl.dataset.full || "";
    if (aidx === undefined) {
      toast("Bu mesaj için indeks yok — sohbeti yeniden açıp deneyin");
      return;
    }
    let r;
    if (+aidx === 0) {
      // İlk mesaj — öncesi yok; bomboş yeni sohbet yeterli
      r = await api("/api/conversations", {method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({title: "↩ " + text.slice(0, 40),
                              project_id: _convProject || null})});
    } else {
      // up_to = aidx → user mesajı HARİÇ önceki mesajlar kopyalanır
      r = await api(`/api/conversations/${activeConvId}/branch`, {
        method: "POST", headers: {"Content-Type": "application/json"},
        body: JSON.stringify({up_to: +aidx})});
    }
    if (!r.conversation) { toast("Dallanamadı"); return; }
    await openConversation(r.conversation.id);
    renderSohbetler();
    $("#input").value = text;
    draftSave?.();
    $("#input").focus();
    toast("↩ Yeni dal açıldı — mesajı düzenleyip farklı yönde devam et");
  };
  const mkResume = (userEl) => {
    const b = document.createElement("button");
    b.textContent = "↩";
    b.title = "Buradan devam et — bu noktadan yeni dal, mesajı düzenleyebilirsin";
    b.setAttribute("aria-label", "Buradan devam et");
    b.onclick = () => resumeFrom(userEl);
    return b;
  };
  if (who === "bot") {
    const rg = document.createElement("button");
    rg.textContent = "↻"; rg.title = "Bu noktadan yeniden üret";
    rg.setAttribute("aria-label", "Bu noktadan yeniden uret");
    rg.onclick = async () => {
      // Bu bot mesajından ÖNCEKİ user mesajını bul — lastUserMsg'e
      // güvenmek eski cevapların ↻'inde yanlış soruyu tekrar ederdi.
      const n = prevUserEl();
      const src = n ? (n.dataset.full || "") : lastUserMsg;
      if (!src) return;
      const aidx = n?.dataset.aidx;
      if (activeConvId && aidx !== undefined) {
        // Gerçek yeniden üret: o noktadan sonrası silinir, aynı soru
        // yeniden sorulur — duplicate user mesajı yerine temiz dal.
        const ok = await uiConfirm(
          "Bu noktadan sonraki mesajlar silinip aynı soru yeniden " +
          "sorulacak. Devam?", {okText: "Yeniden üret", danger: true});
        if (!ok) return;
        try {
          await api(`/api/conversations/${activeConvId}/truncate`,
            {method: "POST",
             headers: {"Content-Type": "application/json"},
             body: JSON.stringify({upto: +aidx})});
        } catch (e) { toast("Kırpma başarısız: " + e); return; }
        await openConversation(activeConvId);   // listeyi tazele
      }
      $("#input").value = src;
      send();
    };
    acts.appendChild(rg);
    for (const [sym, ok] of [["👍", true], ["👎", false]]) {
      const fb = document.createElement("button");
      fb.textContent = sym; fb.title = ok ? "Beğendim" : "Beğenmedim";
        fb.setAttribute("aria-label", ok ? "Yaniti beğen" : "Yaniti beğenme");
      fb.onclick = () => {
        api("/api/feedback", {method: "POST",
          headers: {"Content-Type": "application/json"},
          body: JSON.stringify({text: (ok ? "👍 " : "👎 ") + (d.dataset.full || "").slice(0, 200),
                                detail: "conv=" + (activeConvId || "")})});
        fb.textContent = "✓"; setTimeout(() => fb.textContent = sym, 900);
      };
      acts.appendChild(fb);
    }
    acts.appendChild(mkBranch());
    const pu = prevUserEl();
    if (pu) acts.appendChild(mkResume(pu));
  } else {
    const ed = document.createElement("button");
    ed.textContent = "✎"; ed.title = "Yerinde düzenle (Enter: kaydet, Esc: vazgeç)";
    ed.setAttribute("aria-label", "Mesaji yerinde duzenle");
    ed.onclick = () => {
      const span = d.querySelector(".msg-text");
      if (!span) return;
      const ta = document.createElement("textarea");
      ta.className = "msg-edit";
      ta.value = d.dataset.full;
      span.replaceWith(ta);
      ta.focus();
      ta.setSelectionRange(ta.value.length, ta.value.length);
      const finish = async (save) => {
        const v = ta.value.trim();
        const ns = document.createElement("span");
        ns.className = "msg-text";
        ns.textContent = d.dataset.full;
        ta.replaceWith(ns);
        if (save && v && v !== d.dataset.full && activeConvId) {
          // aidx = sunucudaki mutlak indeks; yoksa (akışta eklenen
          // taze mesaj) DOM sırasına düş — eski davranış.
          const idx = d.dataset.aidx !== undefined
            ? +d.dataset.aidx
            : [...messages.querySelectorAll(".msg")].indexOf(d);
          if (idx >= 0) {
            await api(`/api/conversations/${activeConvId}/messages/${idx}`, {
              method: "PATCH",
              headers: {"Content-Type": "application/json"},
              body: JSON.stringify({content: v})});
            d.dataset.full = v;
            ns.textContent = v;
            toast("✎ Mesaj güncellendi");
          }
        }
      };
      ta.onkeydown = ev => {
        if (ev.key === "Enter" && !ev.shiftKey) { ev.preventDefault(); finish(true); }
        else if (ev.key === "Escape") finish(false);
        ev.stopPropagation();
      };
      ta.onblur = () => finish(false);
    };
    acts.appendChild(ed);
    acts.appendChild(mkBranch());
    acts.appendChild(mkResume(d));
  }
  d.appendChild(acts);
  if (imgPath && (appSettings?.ui?.show_thumbnails !== false)) {
    const img = document.createElement("img");
    img.className = "thumb"; img.src = fileUrl(imgPath);
    img.title = "Büyütmek için tıkla";
    img.onclick = () => window.open(fileUrl(imgPath), "_blank");
    d.appendChild(img);
  }
  if (who === "bot" && text.trim()) {
    const b = document.createElement("button");
    b.className = "speak-btn"; b.textContent = "🔊"; b.title = "Seslendir";
    b.setAttribute("aria-label", "Cevabi seslendir");
    b.onclick = () => speakText(b, text);
    const meta = d.querySelector(".meta");
    if (meta) meta.appendChild(b); else d.appendChild(b);
  }
  if (isPinned(text)) d.classList.add("pinned");
  const tm = document.createElement("span");
  tm.className = "msg-time";
  tm.textContent = new Date((ts || Date.now() / 1000) * 1000)
    .toLocaleTimeString("tr-TR", {hour: "2-digit", minute: "2-digit"});
  d.appendChild(tm);
  messages.appendChild(d);
  // N5 — mesaj bazlı bağlam aksiyonları (seçili metin + mesaj indeksi)
  if (typeof attachMessageActions === "function") {
    attachMessageActions(d, d.dataset.aidx !== undefined
      ? +d.dataset.aidx
      : messages.querySelectorAll(".msg").length - 1);
  }
  // stickBottom=false iken (kullanıcı yukarı kaydırmış) gelen mesajlar
  // scroll'u dibe zorlamasın — 'yeni mesajlara dön' rozeti gösterir.
  if (stickBottom) messages.scrollTop = messages.scrollHeight;
  return d;
}

// ---------- görsel ekleme + thumbnail ----------
let pendingImages = [];
function renderPendingImages() {
  const el = $("#pending-img");
  el.innerHTML = "";
  pendingImages.forEach((im, i) => {
    const chip = document.createElement("span");
    chip.className = "pimg-chip";
    chip.title = im.name;
    const img = document.createElement("img");
    img.src = fileUrl(im.path);
    const x = document.createElement("b");
    x.textContent = "✕";
    x.onclick = () => {
      pendingImages.splice(i, 1);
      renderPendingImages();
      if (!pendingImages.length) el.classList.remove("show");
    };
    chip.append(img, x);
    el.appendChild(chip);
  });
  el.classList.toggle("show", pendingImages.length > 0);
  _syncAttachIcon(); _syncPendClear();
}
const IMG_MAX_BYTES = 20 * 1024 * 1024;   // istemci ön-kontrolü
const IMG_MAX_COUNT = 8;                   // vision batch tavanı
async function uploadImageFile(f) {
  if (pendingImages.length >= IMG_MAX_COUNT) {
    toast(`En fazla ${IMG_MAX_COUNT} görsel eklenebilir`); return;
  }
  if (f.size > IMG_MAX_BYTES) {
    toast(`${f.name}: 20MB üstü — eklenemedi`); return;
  }
  const fd = new FormData();
  fd.append("file", f);
  $("#attach").textContent = "⏳";
  try {
    const r = await fetch("/api/media/upload_image", {method: "POST", body: fd});
    const j = await r.json();
    if (j.ok) {
      pendingImages.push({path: j.path, name: f.name});
      renderPendingImages();
    } else {
      addMsg("Görsel yüklenemedi: " + (j.detail || "?"), "bot");
      _syncAttachIcon();
    }
  } catch (err) {
    addMsg("Yükleme hatası: " + err, "bot");
    _syncAttachIcon();
  }
}
const chatCol = $("#chat-col");
let pendingFiles = [];
// Metin dosyası ekleri — kod/belge uzantıları beyaz listesi;
// binary dosyalar (zip/exe/pdf) mojibake olarak modele gitmez.
const _FILE_EXTS = new Set(["txt", "md", "markdown", "py", "js", "ts",
  "tsx", "jsx", "json", "jsonl", "csv", "tsv", "log", "xml", "yaml",
  "yml", "html", "htm", "css", "scss", "less", "sql", "sh", "bash",
  "ps1", "bat", "cmd", "ini", "cfg", "conf", "toml", "env",
  "gitignore", "dockerfile", "makefile", "readme", "license",
  "c", "h", "cpp", "hpp", "cs", "java", "go", "rs", "rb", "php",
  "lua", "swift", "kt", "scala", "clj", "ex", "exs", "erl", "hs",
  "dart", "vue", "svelte", "tex", "rst", "adoc", "diff", "patch"]);
const _FILE_EXT_OK = n => {
  const base = String(n || "").toLowerCase();
  const ext = base.includes(".") ? base.split(".").pop() : base;
  return _FILE_EXTS.has(ext);
};
const _FILE_MAX_CHARS = 20000;    // dosya başına
const _FILES_MAX_COUNT = 10;      // toplam dosya
const _FILES_MAX_TOTAL = 100000;  // toplam karakter
function _filesTotalChars() {
  return pendingFiles.reduce((s, f) => s + (f.content || "").length, 0);
}
function _pushTextFile(name, content) {
  content = String(content || "");
  if (pendingFiles.length >= _FILES_MAX_COUNT) {
    toast(`En fazla ${_FILES_MAX_COUNT} dosya eklenebilir`); return false;
  }
  if (_filesTotalChars() + content.length > _FILES_MAX_TOTAL) {
    toast("Ekler toplam 100K karakteri aşıyor — bazılarını çıkar");
    return false;
  }
  pendingFiles.push({name, content: content.slice(0, _FILE_MAX_CHARS)});
  renderPendingFiles();
  return true;
}
function _syncAttachIcon() {
  const b = $("#attach");
  if (b) b.textContent = pendingImages.length ? "🖼️"
    : pendingFiles.length ? "📎📄" : "📎";
}
function _syncPendClear() {
  const host = $("#pending-files");
  if (!host) return;
  let c = $("#pend-clear");
  if (!pendingImages.length && !pendingFiles.length) {
    if (c) c.remove();
    return;
  }
  if (!c) {
    c = document.createElement("button");
    c.id = "pend-clear"; c.type = "button";
    c.textContent = "✕ tümü";
    c.title = "Tüm ekleri kaldır";
    c.style.cssText = "font-size:10px;color:var(--text-dim);" +
      "background:none;border:1px solid var(--border);border-radius:6px;" +
      "padding:0 6px;cursor:pointer;align-self:center";
    c.onclick = () => {
      pendingImages = []; pendingFiles = [];
      renderPendingImages(); renderPendingFiles();
    };
    host.appendChild(c);
  }
}
function renderPendingFiles() {
  const el = $("#pending-files");
  el.innerHTML = pendingFiles.map((f, i) =>
    `<span class="file-chip">📄 ${escapeHtml(f.name)}
     <b data-i="${i}" class="file-x">✕</b></span>`).join("");
  el.querySelectorAll(".file-x").forEach(b => b.onclick = () => {
    pendingFiles.splice(+b.dataset.i, 1); renderPendingFiles();
  });
  _syncAttachIcon(); _syncPendClear();
}
// pending-img-x kaldırıldı — chip'lerin kendi ✕'i var

// ---------- sohbet başlık şeridi (#chat-head) ----------
// Aktif konuşmanın başlığı + yeniden adlandır + Markdown dışa aktar +
// sohbet içi arama kısayolu. Konuşma yoksa "Yeni sohbet" gösterir.
function renderChatHead(c) {
  const t = $("#chat-head-title");
  if (!t) return;
  t.textContent = c ? (c.title || "Sohbet") : "Yeni sohbet";
  t.title = c ? (c.title || "") : "";
  const acts = $("#chat-head-acts");
  if (acts) acts.style.display = c ? "" : "none";
}
async function refreshChatHead() {
  if (!activeConvId) {
    renderChatHead(null); syncProjectLock(null);
    _serverPins = new Set(); renderPins();
    return;
  }
  try {
    const c = await api(`/api/conversations/${activeConvId}`);
    renderChatHead(c);
    syncProjectLock(c);
  } catch (e) { renderChatHead(null); syncProjectLock(null); }
}
// Proje seçici aktif sohbetin projesini gösterir — select kilitli
// DEĞİL: değiştirirse change dinleyicisi onayla yeni sohbet açar.
// (_convProject loadProjects'un select rebuild'inden de sağ çıkar.)
function syncProjectLock(c) {
  const sel = $("#project-select");
  if (!sel) return;
  _convProject = c?.project_id || "";
  const pid = _convProject;
  if (pid) {
    if (![...sel.options].some(o => o.value === pid)) {
      const o = document.createElement("option");
      o.value = pid; o.textContent = "🗂 " + pid;
      sel.appendChild(o);
    }
    sel.value = pid;
    sel.title = "Aktif sohbetin projesi — değiştirirsen yeni sohbet açılır";
  } else {
    sel.title = "Proje";
  }
  updateProjChip?.();
}
function wireChatHead() {
  $("#ch-rename")?.addEventListener("click", async () => {
    if (!activeConvId) return;
    const cur = $("#chat-head-title").textContent;
    const t = prompt("Sohbet başlığı:", cur === "Yeni sohbet" ? "" : cur);
    if (t === null) return;
    const title = t.trim().slice(0, 120);
    if (!title) return;
    const r = await api(`/api/conversations/${activeConvId}`, {
      method: "PATCH", headers: {"Content-Type": "application/json"},
      body: JSON.stringify({title})});
    const err = apiErr(r);
    if (err) { toast("❌ " + escapeHtml(err)); return; }
    renderChatHead({title});
    renderSohbetler?.();
  });
  $("#ch-md")?.addEventListener("click", async () => {
    if (!activeConvId) return;
    try {
      // Tüm mesajları sayfala (sayfa başına 200, üst sınır 4000)
      const all = []; let before = null;
      for (let i = 0; i < 20; i++) {
        const url = `/api/conversations/${activeConvId}/messages` +
          `?limit=200` + (before ? `&before=${before}` : "");
        const p = await api(url);
        const items = p.items || [];
        all.unshift(...items);
        if (!p.has_more || !items.length) break;
        before = items[0].ts;
      }
      const head = await api(`/api/conversations/${activeConvId}`)
        .catch(() => null);
      const title = (head && head.title) || "Sohbet";
      const who = m => m.role === "user" ? "👤 Sen" : "🤖 Marjio";
      const ts = m => m.ts ? new Date(m.ts * 1000)
        .toLocaleString("tr-TR") : "";
      let md = `# ${title}\n\n`;
      for (const m of all) {
        const body = m.role === "assistant"
          ? stripToolBlocks(m.content || "") : (m.content || "");
        md += `**${who(m)}** · _${ts(m)}_\n\n${body}\n\n---\n\n`;
      }
      const blob = new Blob([md], {type: "text/markdown"});
      const a = document.createElement("a");
      a.href = URL.createObjectURL(blob);
      a.download = (title || "sohbet").replace(/[\\/:*?"<>|]/g, "_")
        + ".md";
      a.click(); URL.revokeObjectURL(a.href);
      toast(`⤓ ${all.length} mesaj Markdown indirildi`);
    } catch (e) { toast("Dışa aktarma başarısız: " + e); }
  });
  $("#ch-search")?.addEventListener("click", () => {
    const bar = $("#conv-search");
    if (!bar) return;
    const open = bar.style.display === "flex";
    bar.style.display = open ? "none" : "flex";
    if (!open) $("#conv-search-q")?.focus();
  });
  // Proje değişimi: aktif sohbet başka projedeyse onayla yeni sohbet
  // aç (mevcut sohbette proje değiştirmek tutarsız checkpoint üretir).
  $("#project-select")?.addEventListener("change", async e => {
    const want = e.target.value;
    // Projesiz sohbet + proje seçimi de aynı kural: yeni sohbet aç.
    if (!activeConvId || want === _convProject) return;
    const optText = v => [...e.target.options]
      .find(o => o.value === v)?.textContent || (v || "Proje yok");
    const ok = await uiConfirm(
      `Aktif sohbet "${optText(_convProject)}" projesinde. ` +
      `"${optText(want)}" için yeni sohbet açılsın mı?`,
      {okText: "Yeni sohbet"});
    if (ok) {
      const r = await api("/api/conversations", {
        method: "POST", headers: {"Content-Type": "application/json"},
        body: JSON.stringify({project_id: want || null})});
      if (r.conversation) {
        await openConversation(r.conversation.id);
        renderSohbetler?.();
        return;
      }
    }
    e.target.value = _convProject;   // vazgeç — seçimi geri al
    updateProjChip?.();
  });
}

// ---------- sohbet dosya ekleyici (📁) ----------
let fpPath = "C:\\JarvisCore";
async function fpList() {
  const el = $("#fp-list");
  el.innerHTML = '<small style="color:var(--text-dim)">Yükleniyor…</small>';
  try {
    const r = await api("/api/fs/list?path=" + encodeURIComponent(fpPath));
    const data = r.data || r;
    const entries = data.entries || [];
    $("#fp-path").value = data.path || fpPath;
    fpPath = data.path || fpPath;
    el.innerHTML = entries.map(e =>
      `<div class="fp-item" data-name="${escapeHtml(e.name)}" data-type="${e.type}">
        <span>${e.type === "dir" ? "📁" : "📄"}</span>
        <span style="flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${escapeHtml(e.name)}</span>
        <small style="color:var(--text-dim)">${e.size != null ? Math.round(e.size/1024)+"K" : ""}</small>
      </div>`).join("") ||
      '<small style="color:var(--text-dim)">Klasör boş</small>';
    el.querySelectorAll(".fp-item").forEach(it => it.onclick = async () => {
      const name = it.dataset.name;
      const full = fpPath.replace(/[\\/]+$/, "") + "\\" + name;
      if (it.dataset.type === "dir") {
        fpPath = full; fpList(); return;
      }
      // video → kareleri çıkarıp görsel ek olarak kuyruğa al
      if (/\.(mp4|mkv|avi|mov|webm|m4v|wmv)$/i.test(name)) {
        try {
          const rr = await api("/api/media/video_frames", {
            method: "POST", headers: {"Content-Type": "application/json"},
            body: JSON.stringify({path: full, count: 4})});
          const fr = (rr.frames || []).slice(0, IMG_MAX_COUNT);
          if (!fr.length) { toast("Kare üretilemedi"); return; }
          const room = IMG_MAX_COUNT - pendingImages.length;
          fr.slice(0, Math.max(0, room)).forEach(
            p => pendingImages.push({path: p, name: name + " karesi"}));
          renderPendingImages();
          $("#fp-ov").classList.remove("open");
          toast(`🎬 ${fr.length} kare eklendi — gönderince vision model analiz eder`);
        } catch (e) { toast("Video karesi alınamadı: " + e); }
        return;
      }
      // görsel → doğrudan görsel eki olarak ekle
      if (/\.(png|jpe?g|webp|gif)$/i.test(name)) {
        if (pendingImages.length >= IMG_MAX_COUNT) {
          toast(`En fazla ${IMG_MAX_COUNT} görsel eklenebilir`); return;
        }
        pendingImages.push({path: full, name});
        renderPendingImages();
        $("#fp-ov").classList.remove("open");
        toast("🖼 " + name + " eklendi");
        return;
      }
      try {
        const rr = await api("/api/fs/read?path=" + encodeURIComponent(full));
        const rd = rr.data || rr;
        const content = rd.content ?? rd.text ?? "";
        if (content.length > 256 * 1024) {
          toast("Dosya 256KB üstü — eklenemedi"); return;
        }
        if (!_FILE_EXT_OK(name)) {
          toast(`${name}: desteklenmeyen dosya türü`); return;
        }
        if (!_pushTextFile(name, String(content))) return;
        $("#fp-ov").classList.remove("open");
        toast("📄 " + name + " eklendi");
      } catch (e) { toast("Okunamadı: " + e); }
    });
  } catch (e) { el.innerHTML = "Liste alınamadı: " + e; }
}
function openFilePicker() {
  $("#fp-path").value = fpPath;
  $("#fp-ov").classList.add("open");
  fpList();
}
// ---- hafif sözdizimi vurgulayıcı (harici bağımlılık yok, lokal) ----
const _HL_KW = {
  python: /\b(def|class|import|from|return|if|elif|else|for|while|try|except|finally|with|as|lambda|pass|break|continue|raise|yield|async|await|None|True|False|and|or|not|in|is|global|nonlocal|assert|del|print|self|cls)\b/g,
  javascript: /\b(function|const|let|var|return|if|else|for|while|do|switch|case|break|continue|new|class|extends|import|from|export|default|try|catch|finally|throw|async|await|of|typeof|instanceof|yield|static|get|set|this|null|undefined|true|false)\b/g,
  typescript: /\b(function|const|let|var|return|if|else|for|while|do|switch|case|break|continue|new|class|extends|import|from|export|default|try|catch|finally|throw|async|await|of|typeof|instanceof|yield|static|get|set|this|null|undefined|true|false|interface|type|enum|implements|readonly|public|private|protected)\b/g,
  bash: /\b(if|then|else|elif|fi|for|while|do|done|case|esac|function|in|echo|cd|export|local|return|exit|set|unset|source|alias|read)\b/g,
  sql: /\b(select|from|where|insert|into|values|update|delete|create|table|alter|drop|join|left|right|inner|outer|on|group|by|order|having|limit|offset|as|and|or|not|null|true|false|primary|key|foreign|references|index|view|union|distinct|count|sum|avg|max|min)\b/gi,
  json: null,
};
const _HL_HASH_SRC = "#[^\\n]*";
const _HL_CSTYLE_SRC = "\\/\\/[^\\n]*|\\/\\*[\\s\\S]*?\\*\\/";
const _HL_STR_SRC = "'(?:[^'\\\\\\n]|\\\\.)*'|\"(?:[^\"\\\\\\n]|\\\\.)*\"|`(?:[^`\\\\\\n]|\\\\.)*`";
const _HL_NUM_SRC = "\\b\\d+(?:\\.\\d+)?\\b";

const _HL_LANG = {
  py: "python", python: "python",
  js: "javascript", javascript: "javascript", jsx: "javascript",
  ts: "typescript", typescript: "typescript", tsx: "typescript",
  sh: "bash", bash: "bash", shell: "bash", zsh: "bash",
  sql: "sql",
  yml: "hash", yaml: "hash",
};

function highlightCode(raw, lang) {
  // raw zaten HTML-escape'li gelir; yalnızca ek span'ler basarız.
  const l = _HL_LANG[(lang || "").toLowerCase()] || "";
  if (!l || l === "diff" || l === "uicard") return raw;
  const groups = [];   // [cssClass, source]
  if (l === "hash" || l === "python" || l === "bash") {
    groups.push(["tok-c", _HL_HASH_SRC]);
  } else {
    groups.push(["tok-c", _HL_CSTYLE_SRC]);
  }
  groups.push(["tok-s", _HL_STR_SRC], ["tok-n", _HL_NUM_SRC]);
  const kw = _HL_KW[l];
  if (kw) groups.push(["tok-k", kw.source]);
  const rx = new RegExp("(" + groups.map(g => g[1]).join(")|(") + ")", "g");
  return raw.replace(rx, (...a) => {
    for (let i = 0; i < groups.length; i++) {
      if (a[i + 1] !== undefined) {
        return '<span class="' + groups[i][0] + '">' + a[0] + "</span>";
      }
    }
    return a[0];
  });
}

// --- zengin metin: inline markdown + renk + güvenli HTML alt kümesi ---
const _MD_COLORS = {kirmizi: "#e5484d", yesil: "#46a758", mavi: "#3e8ef7",
  turuncu: "#f0883e", mor: "#a26df0", pembe: "#e35d9c", sari: "#d9a514",
  gri: "#8a8f98", turkuaz: "#2bb3c0", beyaz: "#e8e8e8", siyah: "#20242a",
  lacivert: "#3b4fd8", kahverengi: "#8a5a2b"};
const _SAFE_TAGS = new Set(("b strong i em u s strike del ins mark small " +
  "sub sup code kbd samp var br hr wbr span div p section article header " +
  "footer main aside nav figure figcaption blockquote q cite dfn time " +
  "data ruby rt rp bdi bdo output details summary ul ol li dl dt dd " +
  "table thead tbody tfoot tr td th caption colgroup col pre h1 h2 h3 " +
  "h4 h5 h6 a abbr progress meter").split(" "));
const _ALLOWED_ATTRS = {
  a: {href: 1, title: 1}, span: {style: 1}, details: {open: 1},
  progress: {value: 1, max: 1}, meter: {value: 1, max: 1},
  td: {colspan: 1, rowspan: 1}, th: {colspan: 1, rowspan: 1},
  ol: {start: 1, type: 1, reversed: 1}, col: {span: 1},
  colgroup: {span: 1}, time: {datetime: 1}, data: {value: 1},
};
const _NUM_ATTR = /^(value|max|colspan|rowspan|start|span)$/;

// escape edilmiş metindeki &lt;tag&gt; kalıplarını güvenli alt kümeye indirger.
function sanitizeUserHtml(t) {
  return t.replace(/&lt;(\/?)([a-zA-Z][a-zA-Z0-9]*)((?:(?!&gt;)[\s\S])*?)&gt;/g,
    (m, close, tagRaw, attrRaw) => {
      const tag = tagRaw.toLowerCase();
      if (!_SAFE_TAGS.has(tag)) return m;      // riskli etiket → metin kalsın
      if (close) return "</" + tag + ">";
      const allowed = _ALLOWED_ATTRS[tag] || {};
      const out = [];
      // tırnaklar escape EDİLMEZ (esc yalnız &<> çevirir) — ham ", ' ve
      // &quot; birlikte gelebilir; üç biçimi de yakala.
      const re = /([a-zA-Z_:][-a-zA-Z0-9_:.]*)\s*=\s*"([^"]*)"|([a-zA-Z_:][-a-zA-Z0-9_:.]*)\s*=\s*'([^']*)'|([a-zA-Z_:][-a-zA-Z0-9_:.]*)\s*=\s*&quot;([\s\S]*?)&quot;|([a-zA-Z_:][-a-zA-Z0-9_:.]*)/g;
      let am;
      while ((am = re.exec(attrRaw))) {
        const name = (am[1] || am[3] || am[5] || am[7] || "").toLowerCase();
        const val = am[2] !== undefined ? am[2]
                  : am[4] !== undefined ? am[4]
                  : am[6] !== undefined ? am[6] : "";
        const bare = am[8] !== undefined;
        if (name.startsWith("on")) continue;
        if (!(name in allowed) && name !== "title") continue;
        if (bare) {
          // yalnızca bilinen boolean nitelikler boş bırakılabilir
          if (name === "open" || name === "reversed") out.push(name);
          continue;
        }
        if (name === "href") {
          const u = val.replace(/&amp;/g, "&");
          if (/^(https?:\/\/|mailto:|#|\/)/i.test(u))
            out.push(`href="${u.replace(/&/g, "&amp;").replace(/"/g, "&quot;")}"`);
        } else if (name === "style") {
          const cm = val.match(/color\s*:\s*([^;]+)/i);
          const col = cm && cm[1].trim();
          if (col && /^[#a-zA-Z0-9(),.%\s]+$/.test(col) &&
              !/javascript|expression|url\s*\(|@import/i.test(col))
            out.push(`style="color:${col.replace(/"/g, "")}"`);
        } else if (_NUM_ATTR.test(name)) {
          if (/^\d{1,5}$/.test(val)) out.push(`${name}="${val}"`);
        } else if (name === "type") {
          if (/^[1aAiI]$/.test(val)) out.push(`type="${val}"`);
        } else if (name === "datetime") {
          if (/^[\w:+\-.,/ ]{1,40}$/.test(val))
            out.push(`datetime="${val}"`);
        } else {
          out.push(`${name}="${val.replace(/"/g, "&quot;")}"`);
        }
      }
      return "<" + tag + (out.length ? " " + out.join(" ") : "") + ">";
    });
}

// Gerçek <tag>leri markdown/linkify işleminden korumak için placeholder'a al.
// mark: '\x01' üretilen tag'ler, '\x02' kullanıcı HTML'i — çakışmasın.
function stripTags(t, mark) {
  const tags = [];
  const ph = mark || "\x01";
  const out = t.replace(/<\/?[a-zA-Z][a-zA-Z0-9]*(?:\s[^<>]*)?\/?>/g,
    mm => { tags.push(mm); return ph + (tags.length - 1) + ph; });
  return [out, tags];
}
function restoreTags(t, tags, mark) {
  const ph = mark || "\x01";
  const re = new RegExp(ph.replace(/[.*+?^${}()|[\]\\]/g, "\\$&") +
                       "(\\d+)" +
                       ph.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"), "g");
  return t.replace(re, (m, i) => tags[+i] || m);
}

// Blok seviyesi: başlık, ayraç, liste, alıntı (escape'li metin üzerinde).
function mdBlocks(t) {
  const lines = t.split("\n");
  const out = [];
  let i = 0;
  const isUl = l => /^[ \t]*[-*•][ \t]+\S/.test(l);
  const isOl = l => /^[ \t]*\d{1,2}[.)][ \t]+\S/.test(l);
  // not: metin escape'li — ">" &gt; olarak gelir
  const isQ = l => /^[ \t]*&gt;[ \t]?/.test(l);
  while (i < lines.length) {
    const l = lines[i];
    const h = l.match(/^[ \t]{0,3}(#{1,4})[ \t]+(\S.*)$/);
    if (h) {
      out.push(`<div class="md-h md-h${Math.min(h[1].length, 4)}">`
               + h[2] + "</div>");
      i++; continue;
    }
    if (/^[ \t]{0,3}([-*_][ \t]*){3,}$/.test(l)) {
      out.push('<hr class="md-hr">'); i++; continue;
    }
    if (isUl(l)) {
      const items = [];
      while (i < lines.length && isUl(lines[i])) {
        items.push("<li>" + lines[i].replace(/^[ \t]*[-*•][ \t]+/, "")
                  + "</li>");
        i++;
      }
      out.push('<ul class="md-ul">' + items.join("") + "</ul>");
      continue;
    }
    if (isOl(l)) {
      const items = [];
      while (i < lines.length && isOl(lines[i])) {
        items.push("<li>" + lines[i].replace(/^[ \t]*\d{1,2}[.)][ \t]+/, "")
                  + "</li>");
        i++;
      }
      out.push('<ol class="md-ol">' + items.join("") + "</ol>");
      continue;
    }
    if (isQ(l)) {
      const qs = [];
      while (i < lines.length && isQ(lines[i])) {
        qs.push(lines[i].replace(/^[ \t]*&gt;[ \t]?/, ""));
        i++;
      }
      out.push('<blockquote class="md-q">' + qs.join("\n")
               + "</blockquote>");
      continue;
    }
    out.push(l); i++;
  }
  return out.join("\n");
}

// Satır içi: `kod`, **kalın**, *eğik*, ~~üstüçizili~~, ==vurgu==, [renk]..[/]
function mdInline(t) {
  const codes = [];
  t = t.replace(/`([^`\n]+)`/g, (m, c) => {
    codes.push('<code class="ic">' + c + "</code>");
    return "\x00" + (codes.length - 1) + "\x00";
  });
  t = t.replace(/\[(kirmizi|yesil|mavi|turuncu|mor|pembe|sari|gri|turkuaz|beyaz|siyah|lacivert|kahverengi|#[0-9a-fA-F]{3,8})\]([\s\S]*?)\[\/\]/g,
    (m, name, inner) => {
      const col = name[0] === "#" ? name : _MD_COLORS[name];
      return col ? `<span style="color:${col}">${inner}</span>` : m;
    });
  t = t.replace(/\*\*(\S(?:[^*]*?\S)?)\*\*/g, "<strong>$1</strong>");
  t = t.replace(/\*(\S(?:[^*\n]*?\S)?)\*/g, "<em>$1</em>");
  t = t.replace(/~~(\S(?:[^~]*?\S)?)~~/g, "<del>$1</del>");
  t = t.replace(/==(\S(?:[^=\n]*?\S)?)==/g, "<mark>$1</mark>");
  return t.replace(/\x00(\d+)\x00/g, (m, i) => codes[+i] || m);
}

function richHtml(text) {
  const esc = s => String(s).replace(/[&<>]/g,
    c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;"}[c]));
  // kod bloklarını ayır — içlerindeki URL'ler linklenmesin
  const parts = esc(text).split(/(```[\s\S]*?```)/g);
  const linkify = t => t.replace(/(https?:\/\/[^\s<>"')\]]+)/g,
    '<a href="$1" target="_blank" rel="noopener">$1</a>');
  // markdown pipe tabloları → sıralanabilir HTML tablo
  const tableify = t => {
    const lines = t.split("\n");
    const out = [];
    let i = 0;
    while (i < lines.length) {
      const isRow = l => /^\s*\|.*\|\s*$/.test(l);
      const isSep = l => /^\s*\|[\s\-:|]+\|\s*$/.test(l) && l.includes("-");
      if (isRow(lines[i]) && i + 1 < lines.length && isSep(lines[i + 1])) {
        const cells = r => r.trim().replace(/^\||\|$/g, "")
          .split("|").map(c => c.trim());
        const head = cells(lines[i]);
        out.push('<table class="md-table"><thead><tr>' +
          head.map(c => "<th>" + linkify(c) + "</th>").join("") +
          "</tr></thead><tbody>");
        i += 2;
        while (i < lines.length && isRow(lines[i])) {
          out.push("<tr>" + cells(lines[i])
            .map(c => "<td>" + linkify(c) + "</td>").join("") + "</tr>");
          i++;
        }
        out.push("</tbody></table>");
      } else {
        out.push(lines[i]);
        i++;
      }
    }
    return out.join("\n");
  };
  const unesc = s => s.replace(/&lt;/g, "<").replace(/&gt;/g, ">")
    .replace(/&amp;/g, "&");
  const uicard = raw => {
    let spec;
    try { spec = JSON.parse(unesc(raw.trim())); }
    catch (e) { return null; }
    if (!spec || typeof spec !== "object") return null;
    const E = s => String(s ?? "").replace(/[&<>"]/g,
      c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"}[c]));
    const live = typeof spec.live === "string" ? spec.live : null;
    const uid = live ? ++_uicardUid : 0;
    if (live) _uicardSpecs.set(uid, spec);
    let h = `<div class="uicard"${live ? ` data-uid="${uid}" data-live="${E(live)}"` : ""}>`;
    if (spec.title) h += `<div class="uc-title">${E(spec.title)}</div>`;
    if (spec.badge) h += `<span class="uc-badge">${E(spec.badge)}</span>`;
    if (live) {
      h += '<div class="uc-live-rows"><i style="color:var(--text-dim)">canlı veri yükleniyor…</i></div>';
    } else {
      for (const r of (spec.rows || []).slice(0, 12)) {
        h += `<div class="uc-row"><span>${E(r.k ?? r.key ?? "")}</span>` +
             `<b>${E(r.v ?? r.value ?? "")}</b></div>`;
      }
      if (Array.isArray(spec.list) && spec.list.length) {
        h += '<ul class="uc-list">' + spec.list.slice(0, 10)
          .map(x => `<li>${E(typeof x === "object" ? JSON.stringify(x) : x)}</li>`)
          .join("") + "</ul>";
      }
      if (spec.progress != null) {
        const p = Math.max(0, Math.min(100, +spec.progress || 0));
        h += `<div class="uc-prog"><div style="width:${p}%"></div></div>` +
             `<div class="uc-prog-l">%${p}</div>`;
      }
      if (spec.table && Array.isArray(spec.table.rows)) {
        const head = spec.table.head || spec.table.rows[0] || [];
        const body = spec.table.head ? spec.table.rows : spec.table.rows.slice(1);
        h += '<table class="uc-table"><thead><tr>' +
          (head || []).map(c => `<th>${E(c)}</th>`).join("") +
          '</tr></thead><tbody>' +
          body.slice(0, 12).map(r =>
            '<tr>' + (r || []).map(c => `<td>${E(c)}</td>`).join("") +
            '</tr>').join("") + '</tbody></table>';
      }
    }
    if (Array.isArray(spec.actions) && spec.actions.length) {
      h += '<div class="uc-actions">' + spec.actions.slice(0, 4)
        .map((a, i) => {
          const cmd = a.cmd ?? a.command ?? "";
          const api = a.api ?? "";
          // S13 — api aksiyonu artık method/body da taşıyabilir
          // (P7 öneri kartındaki kabul/red/geri al düğmeleri).
          const method = a.method ? ` data-method="${E(a.method)}"` : "";
          const body = a.body ? ` data-body="${E(typeof a.body === "string"
            ? a.body : JSON.stringify(a.body))}"` : "";
          return `<button class="uc-btn" data-cmd="${E(cmd)}" ` +
                 `data-api="${E(api)}"${method}${body}>` +
                 `${E(a.label ?? cmd ?? api ?? "?")}</button>`;
        }).join("") + "</div>";
    }
    return h + "</div>";
  };
  // numaralı seçenekler → tıklanabilir (kullanıcı "1/2/3" yazmadan seçsin)
  const offerChoice = /tercih|hangisi|hangisini|se[çc]enek|onayla|reddet|devam|ister misin|yapal[ıi]m|se[çc]er misin|onay bekliyorum/i.test(text);
  const choiceify = t => {
    if (!offerChoice) return t;
    return t.replace(/(^|\n)([ \t*_]*)(\d{1,2})[.)][*_]*[ \t]+([^\n]+)/g,
      (m, nl, pre, num, rest) =>
        nl + pre + '<span class="opt-pick" title="Bu seçeneği gönder">' +
        num + ". " + rest + "</span>");
  };
  return parts.map((part, i) => {
    if (i % 2 === 0) {
      // 1) kullanıcı HTML'i &lt;tag&gt; → güvenli gerçek tag
      // 2) \x02 placeholder — linkify/tableify attr içine karışmasın
      // 3) üretilen tag'ler (link/tablo/choice) \x01 ile korunur
      const [t1, utags] = stripTags(sanitizeUserHtml(part), "\x02");
      const linked = tableify(choiceify(linkify(t1)));
      const [t2, gtags] = stripTags(linked, "\x01");
      let out = restoreTags(mdInline(mdBlocks(t2)), gtags, "\x01");
      out = restoreTags(out, utags, "\x02");
      return out;
    }
    const m = part.match(/```(\w*)\n?([\s\S]*?)```/);
    if (!m) return part;
    if (m[1] === "uicard") {
      const card = uicard(m[2]);
      if (card) return card;
    }
    const raw = m[2].replace(/\n$/, "");
    const numbered = m[1] === "diff"
      ? raw.split("\n").map(l => {
          const cls = l.startsWith("+") && !l.startsWith("+++") ? "dl-add"
            : l.startsWith("-") && !l.startsWith("---") ? "dl-del"
            : l.startsWith("@@") ? "dl-hunk" : "";
          return '<span class="cl ' + cls + '">' + (l || " ") + '</span>';
        }).join("\n")
      : (() => {
          const hl = highlightCode(raw, m[1]);
          return hl.split("\n").length > 5
            ? hl.split("\n").map(l => '<span class="cl">' + (l || " ") + '</span>').join("\n")
            : hl;
        })();
    return '<pre class="codeblock"><div class="cb-head">' +
      '<span>' + (m[1] || "kod") + '</span>' +
      '<button class="cb-copy" type="button">📋 kopyala</button></div>' +
      '<code>' + numbered + '</code></pre>';
  }).join("");
}
function applyRich(d) {
  const keep = [...d.children].filter(c =>
    c.classList?.contains("acts") || c.classList?.contains("msg-time") ||
    c.classList?.contains("speak-btn") || c.classList?.contains("meta"));
  d.innerHTML = richHtml(d.dataset.full || "");
  keep.forEach(c => d.appendChild(c));
  registerLiveCards(d);
  d.querySelectorAll(".cb-copy").forEach(b => b.onclick = () => {
    const code = b.closest(".codeblock").querySelector("code").textContent;
    navigator.clipboard?.writeText(code).catch(() => {});
    b.textContent = "✓"; setTimeout(() => b.textContent = "📋 kopyala", 800);
  });
  d.querySelectorAll(".uc-btn").forEach(b => b.onclick = async () => {
    const cmd = b.dataset.cmd || "";
    const apiPath = b.dataset.api || "";
    if (apiPath) {
      // doğrudan API çağrısı (onay gibi) — mesaj göndermeden
      b.disabled = true;
      try {
        const opt = {method: b.dataset.method || "POST"};
        if (b.dataset.body) {
          opt.body = b.dataset.body;
          opt.headers = {"Content-Type": "application/json"};
        }
        const r = await api(apiPath, opt);
        const err = apiErr(r);
        toast(err ? "❌ " + escapeHtml(err)
                  : "✓ " + (r.reply || r.message || "Tamam"));
        if (err) b.disabled = false;
        else if (opt.method !== "GET") {
          b.textContent = "✓";
          d.querySelectorAll(".uc-btn").forEach(x => {
            if (x !== b) x.disabled = true;
          });
        }
      } catch (e) { toast("Hata: " + e); b.disabled = false; }
      return;
    }
    if (!cmd) return;
    $("#input").value = cmd;
    send();
  });
  checkMsgLinks(d);
}

// 2.2.13 — ölü link koruması: mesajdaki harici linkleri
// /api/linkcheck ile doğrula; kesin ölü olanlara ⚠ rozeti bas.
// Belirsiz (timeout) sonuçlara dokunma.
const _linkCheckCache = new Map();
function markDeadLink(a) {
  if (a.classList.contains("link-dead")) return;
  a.classList.add("link-dead");
  a.title = "Bu bağlantı çalışmıyor olabilir — doğrulanamadı";
}
function checkMsgLinks(d) {
  const links = [...d.querySelectorAll('a[href^="http"]')];
  links.slice(0, 8).forEach(a => {
    const url = a.href;
    const hit = _linkCheckCache.get(url);
    if (hit === false) { markDeadLink(a); return; }
    if (hit !== undefined) return;
    api("/api/linkcheck?url=" + encodeURIComponent(url))
      .then(r => {
        _linkCheckCache.set(url, r.ok);
        if (r.ok === false) markDeadLink(a);
      }).catch(() => {});
  });
}

// ---------- sabitlenen mesajlar + tarih ayraçları ----------
// Pin'ler artık sunucuda (conversations.pins) — tarayıcılar arası
// senkron. Sohbetsiz ("genel") durumda localStorage yedeği kalır.
// Anahtar: metnin ilk 4000 karakteri (backend set_pin ile aynı).
let pinnedMsgs = {};
let _serverPins = new Set();
const _pinKey = t => String(t || "").slice(0, 4000);
function _pinItems() {
  return activeConvId ? [..._serverPins]
                      : (pinnedMsgs["genel"] || []);
}
function isPinned(text) {
  const k = _pinKey(text);
  return _pinItems().some(p => _pinKey(p) === k);
}
async function togglePin(el) {
  const text = el.dataset.full || "";
  if (!text) return;
  const on = !isPinned(text);
  if (activeConvId) {
    // iyimser güncelleme — hata olursa geri alınır
    const k = _pinKey(text);
    if (on) _serverPins.add(k); else _serverPins.delete(k);
    el.classList.toggle("pinned", on);
    renderPins();
    try {
      const r = await api(`/api/conversations/${activeConvId}/pins`, {
        method: "POST", headers: {"Content-Type": "application/json"},
        body: JSON.stringify({text, on})});
      if (r.pins) _serverPins = new Set(r.pins.map(_pinKey));
      renderPins();
    } catch (e) {
      if (on) _serverPins.delete(k); else _serverPins.add(k);
      el.classList.toggle("pinned", !on);
      renderPins();
      toast("Pin kaydedilemedi");
    }
    return;
  }
  pinnedMsgs["genel"] = pinnedMsgs["genel"] || [];
  const i = pinnedMsgs["genel"].findIndex(p => _pinKey(p) === _pinKey(text));
  if (i >= 0) { pinnedMsgs["genel"].splice(i, 1); el.classList.remove("pinned"); }
  else { pinnedMsgs["genel"].push(text); el.classList.add("pinned"); }
  localStorage.setItem("jc-pins", JSON.stringify(pinnedMsgs));
  renderPins();
}
function renderPins() {
  // #pins-bar #messages ÇOCUĞU — messages.innerHTML="" onu da siler.
  // openConversation her seferinde bunu yaptığı için eleman çoğu
  // zaman yoktur; yoksa başa yeniden oluştur (eskiden renderPins
  // TypeError fırlatıyor, closePanel/_restoreQueuedInput atlanıyordu).
  let bar = $("#pins-bar");
  if (!bar) {
    bar = document.createElement("div");
    bar.id = "pins-bar";
    messages.prepend(bar);
  }
  const items = _pinItems();
  bar.style.display = items.length ? "flex" : "none";
  bar.innerHTML = items.map(t =>
    `<span class="pin-chip" title="${escapeHtml(t.slice(0, 200))}">📌 ${escapeHtml(t.slice(0, 40))}${t.length > 40 ? "…" : ""}</span>`).join("");
  bar.querySelectorAll(".pin-chip").forEach((c, i) => c.onclick = () => {
    const want = _pinKey(items[i]);
    const el = [...messages.querySelectorAll(".msg")]
      .find(m => _pinKey(m.dataset.full || "") === want);
    if (el) { el.scrollIntoView({behavior: "smooth", block: "center"});
      el.style.outline = "2px solid var(--accent-warm)";
      setTimeout(() => el.style.outline = "", 1500); }
  });
}
function dateLabel(ts) {
  const d = new Date(ts * 1000), now = new Date();
  const same = x => x.toDateString() === d.toDateString();
  if (same(now)) return "Bugün";
  const y = new Date(now); y.setDate(y.getDate() - 1);
  if (same(y)) return "Dün";
  return d.toLocaleDateString("tr-TR",
    {day: "numeric", month: "long", year: "numeric"});
}
function addDateSep(ts) {
  const lbl = dateLabel(ts);
  const seps = messages.querySelectorAll(".date-sep");
  const last = seps[seps.length - 1];
  if (last && last.dataset.d === lbl) return;
  const sep = document.createElement("div");
  sep.className = "date-sep"; sep.dataset.d = lbl;
  sep.innerHTML = `<span>${lbl}</span>`;
  messages.appendChild(sep);
  if (stickBottom) messages.scrollTop = messages.scrollHeight;
}

// yazı animasyonu: bot yanıtını parça parça gösterir (canlı metin hissi)
function typewrite(el, text, done) {
  const node = el.firstChild;
  if (!node || !text) { if (done) done(); return; }
  let i = 0;
  const step = Math.max(3, Math.ceil(text.length / 350));
  const timer = setInterval(() => {
    i = Math.min(text.length, i + step);
    node.textContent = text.slice(0, i);
    if (stickBottom) messages.scrollTop = messages.scrollHeight;
    if (i >= text.length) { clearInterval(timer); done?.(); }
  }, 14);
}

// bot balonu akış başında oluşturulur — bitişte damgayı tamamlama
// zamanına çek (aksi halde istek başındaki saat kalır)
function stampMsgNow(el) {
  const tm = el && el.querySelector(".msg-time");
  if (tm) tm.textContent = new Date()
    .toLocaleTimeString("tr-TR", {hour: "2-digit", minute: "2-digit"});
}

// bot yanıtı tamamlanınca ekleri basar (düşünce, artifact, meta, ses)
function botExtras(bot, r, replyText) {
  applyRich(bot);
  // önerilen takip soruları — yalnızca en son bot mesajında
  if (replyText && replyText.trim()) {
    messages.querySelectorAll(".msg-sugg").forEach(x => x.remove());
    const sg = document.createElement("div");
    sg.className = "msg-sugg";
    const ideas = [
      ["🔍 Daha detaylı açıkla", "Bunu daha detaylı açıklar mısın?"],
      ["💡 Başka yol öner", "Bunun için alternatif bir yaklaşım önerir misin?"],
      ["📝 Özetle", "Kısaca özetler misin?"],
    ];
    for (const [label, prompt] of ideas) {
      const c = document.createElement("button");
      c.type = "button"; c.className = "sugg-chip"; c.textContent = label;
      c.onclick = () => {
        const inp = $("#input");
        inp.value = prompt; inp.focus();
      };
      sg.appendChild(c);
    }
    bot.appendChild(sg);
  }
  if (r.thinking) {
    const det = document.createElement("details");
    det.className = "think-box";
    det.innerHTML = `<summary>🧠 Düşünce</summary><div class="think-body"></div>`;
    det.querySelector(".think-body").textContent = r.thinking;
    bot.insertBefore(det, bot.firstChild);
  }
  addArtifacts(bot, r.artifacts);
  if (r.sources?.length) attachSources(bot, r.sources);
  const meta = document.createElement("div");
  meta.className = "meta";
  meta.textContent = `mod: ${r.mode} · ${r.backend || "kural"}` +
    // backend "llama.cpp:ModelAdı+2arac" biçiminde adı zaten taşır —
    // r.model ile aynıysa ikinci kez yazma.
    (r.model && !(r.backend || "").includes(":" + r.model)
      ? ` · ${r.model}` : "") +
    (r.routed_from ? ` ⤴${r.routed_from}` : "") +
    (r.backend && r.backend.includes("esk:") ? ` · ${r.backend.split("esk:")[1]}` : "") +
    (r.elapsed_ms != null ? ` · ⏱ ${Math.round(r.elapsed_ms / 1000)}sn` : "") +
    (r.load_ms > 5000 ? ` (yükleme ${Math.round(r.load_ms / 1000)}sn)` : "") +
    (r.ctx_used != null && r.ctx_limit
      ? ` · ctx %${Math.round(r.ctx_used / r.ctx_limit * 100)}` : "");
  // bağlam göstergesini composer yanında kalıcı göster
  if (r.ctx_used != null && r.ctx_limit) {
    const pct = Math.round(r.ctx_used / r.ctx_limit * 100);
    const chip = $("#ctx-chip");
    chip.style.display = "";
    chip.textContent = `ctx %${pct}`;
    chip.style.color = pct > 80 ? "var(--danger)" : pct > 60 ? "var(--accent-warm)" : "var(--text-dim)";
    chip.title = `Bağlam: ~${r.ctx_used} / ${r.ctx_limit} token`;
  }
  bot.appendChild(meta);
  attachToolsBadges(bot, r.tools, r.sources);
  attachMemories(bot, r.memories);
  attachParseBadge(bot, r.unparsed_tool_blocks);
  attachHealthBadge(bot, r.health);
  attachTrace(bot, r.trace);
  attachProcedure(bot, r.procedure);
  attachSteps(bot, r);
  attachTimeline(bot, r);
  attachResultReport(bot, r);
  const sb = document.createElement("button");
  sb.className = "speak-btn"; sb.textContent = "🔊"; sb.title = "Seslendir";
  sb.onclick = () => speakText(sb, replyText);
  meta.appendChild(sb);
  // karakter seviye atlaması — backend res.character meta'sı
  if (r.character && r.character.leveled) {
    const lv = document.createElement("span");
    lv.className = "char-levelup";
    lv.textContent = ` 🎉 ${r.character.level}`;
    lv.title = "Karakter seviyesi atlandı — tıkla: durum kartı";
    lv.style.cursor = "pointer";
    lv.onclick = e => { e.stopPropagation(); toggleCharPop?.(); };
    meta.appendChild(lv);
    toast(`🎉 Karakter seviyesi atlandı: <b>${escapeHtml(r.character.leveled)}</b> — 🎭 rozeti güncellendi`);
    refreshStatus?.();
    celebrateLevelup?.(r.character);
  }
  // tts_auto_speak
  if (appSettings?.media?.tts_auto_speak && replyText) {
    speakText(null, replyText);
  }
  if (typeof voiceReplyHook === "function") voiceReplyHook(replyText);
  maybePendingBar(bot);
}

// Onay bekleyen işlemler varsa mesajın altına Onayla/Vazgeç butonları.
// Tek bar: her yeni bot cevabında eskiler kaldırılır — bayat sayaçlar
// birikmez, güncel bekleyen listesi her zaman en altta görünür.
async function maybePendingBar(bot) {
  messages.querySelectorAll(".pending-bar").forEach(x => x.remove());
  try {
    const p = await api("/api/pending");
    if (!p.count) return;
    const bar = document.createElement("div");
    bar.className = "pending-bar";
    const head = document.createElement("div");
    head.className = "pending-head";
    head.textContent = `⏳ ${p.count} onay bekliyor`;
    bar.appendChild(head);
    for (const it of (p.pending || []).slice(0, 4)) {
      const s = document.createElement("div");
      s.className = "pending-item";
      s.style.display = "flex"; s.style.alignItems = "center";
      s.style.gap = "6px";
      const t = document.createElement("span");
      t.style.flex = "1";
      t.textContent = it.desc || it.tool || "işlem";
      if (it.reason || it.risk || it.rule) {
        t.title = [`Neden: ${it.reason || "—"}`,
                   `Risk: ${it.risk || "—"}`,
                   it.rule ? `Kural: ${it.rule}` : ""].filter(Boolean).join("\n");
        const why = document.createElement("small");
        why.style.cssText = "display:block;color:var(--text-dim);font-size:10.5px";
        why.textContent = `ⓘ ${it.risk || "risk yok"}` +
          (it.rule ? ` · ${it.rule}` : "") +
          (it.reason ? ` — ${it.reason.slice(0, 90)}` : "");
        t.appendChild(why);
      }
      if (it.diff) {
        const d = document.createElement("pre");
        d.className = "approval-diff"; d.textContent = it.diff.slice(0, 400);
        t.appendChild(d);
      }
      s.appendChild(t);
      if (p.count > 1 && it.idx !== undefined) {
        const mk = (label, fn, title) => {
          const b = document.createElement("button");
          b.textContent = label; b.title = title;
          b.style.cssText = "padding:0 7px;font-size:11px;cursor:pointer" +
            (label === "✓" ? "border-color:var(--accent);color:var(--accent)" : "");
          b.onclick = fn; s.appendChild(b);
        };
        mk("✓", async () => {
          const r = await api(`/api/pending/${it.idx}/approve`,
                              {method: "POST"});
          bar.remove();
          if (r.count > 0) maybePendingBar(bot);
          else addMsg("✅ " + (r.reply || "Onaylandı."), "bot");
        }, "Bu işlemi onayla");
        mk("✕", async () => {
          const r = await api(`/api/pending/${it.idx}/reject`,
                              {method: "POST"});
          bar.remove();
          if (r.count > 0) maybePendingBar(bot);
          else addMsg("❌ " + (r.reply || "Reddedildi."), "bot");
        }, "Bu işlemi reddet");
      }
      bar.appendChild(s);
    }
    const row = document.createElement("div");
    row.className = "pending-btns";
    const ok = document.createElement("button");
    ok.className = "btn-primary"; ok.textContent = "✅ Onayla";
    ok.onclick = async () => {
      ok.disabled = true; no.disabled = true;
      const r = await api("/api/approve", {method: "POST"});
      bar.remove();
      addMsg(r.reply || "Onaylandı.", "bot");
    };
    const no = document.createElement("button");
    no.textContent = "❌ Vazgeç";
    no.onclick = async () => {
      ok.disabled = true; no.disabled = true;
      const r = await api("/api/reject", {method: "POST"});
      bar.remove();
      addMsg(r.reply || "Reddedildi.", "bot");
    };
    row.append(ok, no);
    bar.appendChild(row);
    bot.appendChild(bar);
  } catch (e) { /* sessiz */ }
}

// akış sırasında ```tool {...}``` bloklarını kullanıcıdan gizle
function stripToolBlocks(s) {
  let out = s, guard = 0;
  while (guard++ < 10) {
    const i = out.indexOf("```tool");
    if (i < 0) break;
    const j = out.indexOf("```", i + 7);
    out = j < 0 ? out.slice(0, i) : out.slice(0, i) + out.slice(j + 3);
  }
  return out;
}

// ---------- taslak mesajlar ----------
// Gönderilmemiş metin sohbet başına localStorage'da tutulur —
// ani kapanış, pencere değişimi veya sohbet geçişinde kaybolmaz.
const _dk = cid => "jc_draft_" + (cid || "new");
function draftSave() {
  try {
    const v = $("#input")?.value || "";
    const k = _dk(activeConvId);
    if (v) localStorage.setItem(k, v); else localStorage.removeItem(k);
  } catch (_) {}
}
function draftLoad(cid) {
  try { $("#input").value = localStorage.getItem(_dk(cid)) || ""; }
  catch (_) {}
  // Yüklenen taslağa göre yüksekliği yeniden hesapla — önceki
  // sohbetin px height'ı taşma/boşluk bırakmasın.
  const i = $("#input");
  if (i) {
    i.style.height = "auto";
    i.style.height = Math.min(i.scrollHeight, 160) + "px";
  }
}
function draftClear(cid) {
  try { localStorage.removeItem(_dk(cid === undefined ? activeConvId : cid)); }
  catch (_) {}
}
// Gönderim/taslak temizliğinde kutu yüksekliğini tek satıra indir —
// autosize dinleyicisi (99-init) scrollHeight'a göre px basar.
function _inputShrink() {
  const i = $("#input");
  if (i) i.dispatchEvent(new Event("input"));
}

// ---------- sohbet gönder ----------
let lastUserMsg = null;
// Öneri Motoru — /api/suggestions çipleri; prompt sohbete gider,
// action UI'da çözülür (pending → bildirimler paneli).
// Oturum-bazlı kapatma: tıklanan/sağ-tıkla kapatılan çip sessionStorage'da
// kalır — backend 60sn cache'i aynı listeyi döndürse bile geri gelmez.
let _sugItems = [];
function _sugKey(s) { return `${s.action || "prompt"}|${s.text || ""}`; }
function _sugDismissed() {
  try { return new Set(JSON.parse(sessionStorage.getItem("jc_sug_dismissed") || "[]")); }
  catch (_) { return new Set(); }
}
function _sugDismiss(key) {
  const d = _sugDismissed(); d.add(key);
  try { sessionStorage.setItem("jc_sug_dismissed", JSON.stringify([...d])); }
  catch (_) {}
}
async function loadSuggestions() {
  const el = $("#suggestions");
  if (!el) return;
  try {
    const r = await api("/api/suggestions");
    const dismissed = _sugDismissed();
    const items = (r.items || []).filter(s => !dismissed.has(_sugKey(s)));
    _sugItems = items;
    el.innerHTML = items.map((s, i) =>
      `<button class="suggest-chip" data-i="${i}">` +
      `${escapeHtml(s.icon || "💡")} ${escapeHtml(s.text)}</button>`
    ).join("");
    el.querySelectorAll(".suggest-chip").forEach(b => b.onclick = async () => {
      const s = items[+b.dataset.i];
      // Tıklanan çip bu oturumda bir daha gösterilmez — backend
      // 60sn cache'i aynı listeyi döndürse bile.
      _sugDismiss(_sugKey(s));
      b.remove();
      if (s.action === "pending") { openSection("bildirimler"); return; }
      if (s.action === "modeller") { openSection("modeller"); return; }
      if (s.action === "backup") {
        toast("Yedek alınıyor…");
        const res = await api("/api/backup", {method: "POST"});
        const err = apiErr(res);
        toast(err ? "Yedek hatası: " + err
          : `✓ Yedek: ${res.file} (${res.size_mb} MB)`);
        loadSuggestions?.();
        return;
      }
      if (s.action === "kosul_ekle" && s.kural) {
        const k = s.kural;
        const ok = await uiConfirm(
          "Koşul kuralı eklensin mi?\n\n" +
          `${k.metrik} ${k.op} ${k.deger}` +
          (k.mesaj ? ` — ${k.mesaj}` : ""),
          {okText: "Kuralı ekle"});
        if (!ok) return;
        try {
          const cur = await api("/api/settings");
          const rules =
            (((cur.values || {}).kosullar || {}).rules) || [];
          const dup = rules.some(r => r && r.metrik === k.metrik &&
            String(r.op) === String(k.op) &&
            Number(r.deger) === Number(k.deger));
          if (dup) { toast("Bu kural zaten var"); return; }
          rules.push(k);
          const res = await api("/api/settings/kosullar", {
            method: "PUT",
            body: JSON.stringify({rules})});
          const err = apiErr(res) ||
            (res.errors && Object.keys(res.errors).length
             ? JSON.stringify(res.errors) : null);
          toast(err ? "Kural eklenemedi: " + err
                    : "✓ Koşul kuralı eklendi — 60sn içinde izlenir");
          loadSuggestions?.();
        } catch (e) { toast("Kural eklenemedi: " + e); }
        return;
      }
      if (s.action === "onarim_kuyrugu") {
        const ok = await uiConfirm(
          "Onarım görevi gece kuyruğuna eklensin mi?\n\n" +
          "02:00–05:00 arasında ajan çalıştırır; " +
          "sonuç sabah brifinginde raporlanır.",
          {okText: "Kuyruğa ekle"});
        if (!ok) return;
        const res = await api("/api/repair-queue", {
          method: "POST",
          body: JSON.stringify({
            prompt: s.repair_prompt || s.prompt || "",
            reason: "hata örüntüsü önerisi"})});
        const err = apiErr(res);
        toast(err ? "Kuyruğa eklenemedi: " + err
                  : "✓ Onarım gece kuyruğunda — sabah brifinginde raporlar");
        loadSuggestions?.();
        return;
      }
      if (s.action === "comfy_start") {
        toast("ComfyUI başlatılıyor…");
        const res = await api("/api/media/comfy-start", {method: "POST"});
        const err = apiErr(res);
        toast(err ? "Başlatılamadı: " + err
                  : "✓ ComfyUI hazır — görsel üretebilirsin");
        loadSuggestions?.();
        return;
      }
      if (s.action === "projeler") {
        openSection("projeler");
        if (s.project_id && typeof openCockpit === "function")
          openCockpit(s.project_id);
        return;
      }
      if (s.action === "ayarlar") { openSection("ayarlar"); return; }
      if (s.action === "yetenekler") { openSection("yetenekler"); return; }
      if (s.action === "yetenek_ara") {
        // Öğrenme sekmesi → yetenek aramasını son mesajla doldur
        openSection("yetenekler");
        setTimeout(() => {
          try { _ytGo("ogrenme"); } catch (_) {}
          setTimeout(() => {
            const q = $("#cap-q");
            if (q && s.q) { q.value = s.q; window._doCapSearch?.(); }
          }, 400);
        }, 500);
        return;
      }
      if (s.action === "medya_prune") {
        const ok = await uiConfirm(
          "Eski medya çıktıları arşivlensin mi?\n\n" +
          "'Medya arşiv yaşı' ayarındaki günden eski dosyalar " +
          "_arsiv/ altına taşınır (silinmez).",
          {okText: "Arşivle"});
        if (!ok) return;
        toast("Medya arşivleniyor…");
        const res = await api("/api/media/prune", {method: "POST"});
        const err = apiErr(res);
        toast(err ? "Arşivleme hatası: " + err
                  : `✓ ${res.moved || 0} dosya arşivlendi`);
        loadSuggestions?.();
        return;
      }
      if (s.action === "kritik_ekle" && s.dir) {
        const ok = await uiConfirm(
          `Klasör korumalı listeye eklensin mi?\n\n${s.dir}\n\n` +
          "İçinde yazma/silme/komut işlemleri onay ister.",
          {okText: "Korumaya al"});
        if (!ok) return;
        try {
          const cur = await api("/api/settings");
          const dirs =
            (((cur.values || {}).policy || {}).critical_dirs) || [];
          const norm = s.dir.replace(/\/+$/, "").toLowerCase();
          if (dirs.some(d => String(d).replace(/\/+$/, "")
              .toLowerCase() === norm)) {
            toast("Bu klasör zaten korumalı"); return;
          }
          dirs.push(s.dir);
          const res = await api("/api/settings/policy", {
            method: "PUT",
            body: JSON.stringify({critical_dirs: dirs})});
          const err = apiErr(res) ||
            (res.errors && Object.keys(res.errors).length
             ? JSON.stringify(res.errors) : null);
          toast(err ? "Eklenemedi: " + err
                    : "✓ Klasör korumalı — onaylar anında geçerli");
          loadSuggestions?.();
        } catch (e) { toast("Eklenemedi: " + e); }
        return;
      }
      if (s.action === "ozel_hatirlat" && s.special) {
        const ok = await uiConfirm(
          `${s.ad || "Özel gün"} için hatırlatıcı kurulsun mu?\n\n` +
          "Her yıl aynı gün 09:00'da hatırlatır (Takvim'den " +
          "düzenlenebilir).",
          {okText: "Hatırlatıcı kur"});
        if (!ok) return;
        try {
          const res = await api("/api/reminders", {
            method: "POST",
            headers: {"Content-Type": "application/json"},
            body: JSON.stringify({
              text: `${s.ad || "Özel gün"} — kutlu olsunlar`,
              type: "special", special: s.special, time: "09:00"})});
          const err = apiErr(res);
          toast(err ? "Kurulamadı: " + err
                    : `✓ ${s.ad || "Özel gün"} hatırlatıcısı kuruldu`);
          loadSuggestions?.();
        } catch (e) { toast("Kurulamadı: " + e); }
        return;
      }
      if (s.action === "sessiz_saat" && s.quiet) {
        const ok = await uiConfirm(
          `Sessiz saatler ayarlansın mı?\n\n${s.quiet}\n\n` +
          "Bu aralıkta Windows + uygulama içi bildirim toast'ları " +
          "gösterilmez; onay bildirimleri her zaman geçer. " +
          "Akışa yazılmaya devam eder. (Ayarlar → arayüzden " +
          "değiştirilebilir)",
          {okText: "Sessiz saati ayarla"});
        if (!ok) return;
        try {
          const res = await api("/api/settings/ui", {
            method: "PUT",
            body: JSON.stringify({quiet_hours: s.quiet})});
          const err = apiErr(res) ||
            (res.errors && Object.keys(res.errors).length
             ? JSON.stringify(res.errors) : null);
          toast(err ? "Ayarlanamadı: " + err
                    : `✓ Sessiz saatler: ${s.quiet}`);
          loadSuggestions?.();
        } catch (e) { toast("Ayarlanamadı: " + e); }
        return;
      }
      if (s.action === "botlar") { openSection("botlar"); return; }
      if (s.action === "isler") {
        openSection("isler");
        if (s.run_id && typeof islerDetail === "function")
          setTimeout(() => islerDetail(s.run_id), 600);
        return;
      }
      if (s.action === "run_resume" && s.run_id) {
        pendingResumeRunId = s.run_id;
        if (s.prompt) { $("#input").value = s.prompt; send(); }
        else toast("Çalışma kuyruğa alındı — 'devam et' yaz");
        return;
      }
      if (s.action === "snapshot_kurtar") {
        openSection("botlar");
        setTimeout(() => $("#sn-kurt")?.click(), 400);
        return;
      }
      if (s.prompt) { $("#input").value = s.prompt; send(); }
    });
    // Sağ tık menüsü — kopyala / sohbete gönder / kapat
    el.querySelectorAll(".suggest-chip").forEach(b => {
      b.oncontextmenu = e => {
        e.preventDefault(); e.stopPropagation();
        const s = items[+b.dataset.i];
        const mi = [
          {icon: "📋", label: "Metni kopyala",
           fn: () => navigator.clipboard
             ?.writeText(s.text || "").catch(() => {})},
        ];
        if (s.prompt) mi.push({icon: "💬", label: "Öneriyi sohbete gönder",
          fn: () => { $("#input").value = s.prompt; send(); }});
        mi.push({icon: "▶", label: "Eylemi çalıştır", fn: () => b.click()});
        mi.push({sep: true});
        mi.push({icon: "✕", label: "Öneriyi kapat", danger: true,
          fn: () => { _sugDismiss(_sugKey(s)); b.remove(); }});
        mi.push({icon: "🧹", label: "Tüm önerileri kapat", danger: true,
          fn: () => {
            _sugItems.forEach(x => _sugDismiss(_sugKey(x)));
            el.innerHTML = "";
          }});
        ctxMenu(e.clientX, e.clientY, mi);
      };
    });
  } catch (_) { /* öneri alınamazsa sessiz geç */ }
}

// Yanıt akarken ikinci gönderim denemesi — metin kutuda kalır,
// tek seferde tek istek (backend'de çift user+assistant yazımı
// ve akışların birbirine karışması önlenir).
// İstisna: metin mesajları küçük bir kuyruğa alınır (ekler alınamaz);
// mevcut yanıt bitince FIFO ile otomatik gönderilir. Kuyruk
// sohbet-başınadır — yalnızca aynı konuşma aktifken boşalır.
let _sendBusy = false, _sendBusyToastAt = 0;
const _sendQueue = [];   // {text, conv} — conv: activeConvId|null
async function send() {
  if (_sendBusy) {
    const text = $("#input").value.trim();
    const hasAtt = pendingImages.length || pendingFiles.length;
    if (!text && !hasAtt) return;
    if (hasAtt) {
      toast("Ekli mesajlar kuyruğa alınamaz — yanıt bitince gönder");
      return;
    }
    if (_sendQueue.length >= 3) {
      toast("Kuyruk dolu (3) — önceki yanıtı bekleyin");
      return;
    }
    _sendQueue.push({text, conv: activeConvId || null});
    $("#input").value = "";
    _inputShrink?.();
    draftClear?.();
    toast(`⏳ Kuyruğa alındı (${_sendQueue.length}/3)`);
    return;
  }
  _sendBusy = true;
  try { await _sendNow(); }
  finally { _sendBusy = false; }
  _flushQueue();
}
// Tamamlanan gönderimden sonra: kuyruk başı aktif sohbetinse gönder.
// Her send() sonunda tekrar çağrılır → zincirleme boşalma.
function _flushQueue() {
  const head = _sendQueue[0];
  if (head && head.conv === (activeConvId || null)) {
    _sendQueue.shift();
    $("#input").value = head.text;
    send();
  }
}
// Başka sohbete ait kuyruk öğesi: konuşma açılınca input'a geri yükle
// (otomatik gönderme yok — kullanıcı kontrolü).
function _restoreQueuedInput(cid) {
  const i = _sendQueue.findIndex(q => q.conv === (cid || null));
  if (i < 0 || _sendBusy) return;
  const [item] = _sendQueue.splice(i, 1);
  $("#input").value = item.text;
  _inputShrink?.();
  draftSave?.();
  toast("⏳ Kuyruktan mesaj geri yüklendi — gönder'e bas");
}

async function _sendNow() {
  const convAtSend = activeConvId;   // görünüm referansı — yarış koruması
  let text = $("#input").value.trim();
  const files = pendingFiles.splice(0);
  if (files.length) {
    const blocks = files.map(f =>
      `[Dosya: ${f.name}]\n\`\`\`\n${f.content}\n\`\`\``).join("\n\n");
    text = (text ? text + "\n\n" : "") + blocks;
    renderPendingFiles();
  }
  if (!text && !pendingImages.length) return;
  lastUserMsg = $("#input").value.trim() ||
    (pendingImages.length ? `(görsel${pendingImages.length > 1 ? " x" + pendingImages.length : ""})` : "") +
    (files.length ? ` +${files.length} dosya` : "");
  // N5 — seçili mesaj bağlamı payload'a eklenir, sonra temizlenir
  if (typeof _selectedCtx !== "undefined" && _selectedCtx) {
    text = `[seçili mesaj #${_selectedCtx.index}]\n${_selectedCtx.text}\n\n---\n` + text;
    clearComposerCtx();
  }
  addDateSep(Date.now() / 1000);
  $("#input").value = "";
  _inputShrink?.();
  draftClear();
  const imgs = pendingImages.splice(0);
  addMsg(lastUserMsg, "user", imgs[0]?.path);
  stickBottom = true;   // kendi mesajını gönderince dibe dön
  renderPendingImages();
  _syncAttachIcon();
  const teamM = text.match(/^\/(ekip|tartisma)\s+([\s\S]+)/i);
  if (teamM) {
    const preset = teamM[1].toLowerCase() === "tartisma" ? "debate" : null;
    const taskTxt = teamM[2];
    const bot = addMsg("", "bot");
    const node = bot.firstChild;
    node.textContent = preset ? "⚖ Tartışma başlıyor…" : "👥 Ekip çalışıyor…";
    let streamed = false, streamStarted = false,
        disp = "", cur = "", final = null;
    // ⏹ durdurma — aktifStream'e kaydedilir; abort istemci tarafını
    // keser, sunucu run'ı arka planda sürebilir (çift POST yok).
    const abort = new AbortController();
    activeStream = {abort, stream_id: ""};
    $("#stream-stop")?.classList.add("on");
    const teamBody = () => JSON.stringify({task: taskTxt, preset,
      project_id: $("#project-select").value || null,
      conversation_id: activeConvId || null});
    try {
      const resp = await fetch("/api/team/stream", {
        method: "POST", headers: {"Content-Type": "application/json"},
        body: teamBody(), signal: abort.signal});
      if (resp.ok && resp.body) {
        streamed = true; streamStarted = true;
        const reader = resp.body.getReader(), dec = new TextDecoder();
        let buf = "";
        const render = () => {
          if (!node.isConnected) return;   // sohbet değişti — DOM'a yazma
          node.textContent = disp + cur;
          if (stickBottom) messages.scrollTop = messages.scrollHeight;
        };
        while (true) {
          const rd = await reader.read();
          if (rd.done) break;
          buf += dec.decode(rd.value, {stream: true});
          let idx;
          while ((idx = buf.indexOf("\n\n")) >= 0) {
            const evt = buf.slice(0, idx); buf = buf.slice(idx + 2);
            for (const line of evt.split("\n")) {
              if (!line.startsWith("data:")) continue;
              let d; try { d = JSON.parse(line.slice(5).trim()); } catch (e) { continue; }
              if (d.type === "pass" || d.pass) {
                const role = d.role || (d.pass && d.pass.role) || "";
                if (cur.trim()) { disp += cur + `\n\n— ${role} —\n\n`; }
                else { disp += `\n\n— ${role} —\n\n`; }
                cur = "";
                render();
              } else if (d.type === "delta" || d.delta !== undefined) {
                cur += d.text ?? d.delta ?? ""; render();
              } else if (d.type === "tools" || d.tools) {
                const tl = d.tools || [];
                if (tl.length) {
                  cur += `\n🔧 ${tl.join(", ")}\n`;
                  render();
                }
              } else if (d.done || d.type === "done") { final = d.payload || d; }
            }
          }
        }
      }
    } catch (e) {
      // Abort → kısmi metin gösterilir; ASLA tekrar POST yok —
      // sunucu tarafı run'ı zaten başlatmış olabilir.
      if (!streamStarted && e.name !== "AbortError") streamed = false;
      else streamed = true;
    } finally {
      activeStream = null;
      $("#stream-stop")?.classList.remove("on");
    }
    if (!streamed) {
      try {
        const r = await api("/api/team", {
          method: "POST", headers: {"Content-Type": "application/json"},
          body: teamBody()});
        final = r;
      } catch (e) {
        node.textContent = "Ekip hatası: " + e;
        refreshStatus();
        return;
      }
    }
    const txt = (final && final.reply) || (disp + cur).trim() || "(boş yanıt)";
    const viewOk = activeConvId === convAtSend;
    if (!viewOk) renderSohbetler?.();
    if (viewOk && bot.isConnected) {
      bot.dataset.full = txt;
      node.textContent = txt;
      stampMsgNow(bot);
      if (stickBottom) messages.scrollTop = messages.scrollHeight;
    }
    if (final?.conversation_id && !convAtSend) {
      activeConvId = final.conversation_id;
      refreshChatHead();
      renderSohbetler?.();
    }
    refreshStatus();
    return;
  }
  const swarmM = text.match(/^\/(bol|parcala|parçala|swarm)\s+([\s\S]+)/i);
  if (swarmM) {
    const taskTxt = swarmM[2];
    const bot = addMsg("", "bot");
    const node = bot.firstChild;
    node.textContent = "🧩 Swarm başlıyor…";
    let streamed = false, streamStarted = false, final = null;
    const statusEl = document.createElement("div");
    statusEl.className = "swarm-status";
    statusEl.style.cssText = "font-size:11px;color:var(--text-dim);margin:4px 0;white-space:pre-wrap";
    bot.appendChild(statusEl);
    const setStatus = s => { statusEl.textContent = s; };
    const timeline = [];
    const renderStatus = () => {
      statusEl.textContent = timeline.length
        ? timeline.join("\n")
        : "⏳ Swarm çalışıyor…";
    };
    // ⏹ durdurma — team akışıyla aynı koruma: abort sonrası
    // ASLA tekrar POST yok (sunucu run'ı sürüyor olabilir).
    const abort = new AbortController();
    activeStream = {abort, stream_id: ""};
    $("#stream-stop")?.classList.add("on");
    try {
      const resp = await fetch("/api/swarm/stream", {
        method: "POST", headers: {"Content-Type": "application/json"},
        body: JSON.stringify({task: taskTxt,
          project_id: $("#project-select").value || null,
          conversation_id: activeConvId || null}),
        signal: abort.signal});
      if (resp.ok && resp.body) {
        streamed = true; streamStarted = true;
        const reader = resp.body.getReader(), dec = new TextDecoder();
        let buf = "";
        while (true) {
          const rd = await reader.read();
          if (rd.done) break;
          buf += dec.decode(rd.value, {stream: true});
          let idx;
          while ((idx = buf.indexOf("\n\n")) >= 0) {
            const evt = buf.slice(0, idx); buf = buf.slice(idx + 2);
            for (const line of evt.split("\n")) {
              if (!line.startsWith("data:")) continue;
              let d; try { d = JSON.parse(line.slice(5).trim()); } catch (e) { continue; }
              if (d.start) {
                timeline.push(`🤖 Swarm baslatıldı — görev: ${taskTxt.slice(0, 90)}`);
                renderStatus();
              } else if (d.pass || d.type === "pass") {
                const role = d.role || (d.pass && d.pass.role) || "?";
                timeline.push(`⏳ ${role} çalışıyor…`);
                renderStatus();
              } else if (d.pass_done || d.type === "pass_done") {
                const pd = d.pass_done || d;
                const tools = (pd.tools || []).slice(0, 4).join(", ");
                timeline[timeline.length - 1] =
                  `✅ ${pd.role || "?"} bitti${tools ? " · " + tools : ""}`;
                renderStatus();
              } else if (d.done || d.type === "done") { final = d.payload || d; }
            }
          }
        }
      }
    } catch (e) {
      if (!streamStarted && e.name !== "AbortError") streamed = false;
      else streamed = true;
    } finally {
      activeStream = null;
      $("#stream-stop")?.classList.remove("on");
    }
    if (!streamed) {
      try {
        const r = await api("/api/swarm", {
          method: "POST", headers: {"Content-Type": "application/json"},
          body: JSON.stringify({task: taskTxt,
            project_id: $("#project-select").value || null,
            conversation_id: activeConvId || null})});
        final = r;
      } catch (e) {
        node.textContent = "Swarm hatası: " + e;
        refreshStatus();
        return;
      }
    }
    const txt = (final && final.reply) || "(boş yanıt)";
    const viewOk = activeConvId === convAtSend;
    if (!viewOk) renderSohbetler?.();
    if (viewOk && bot.isConnected) {
      bot.dataset.full = txt;
      node.textContent = txt;
      statusEl.remove();
      stampMsgNow(bot);
      if (final) botExtras(bot, final, txt);
      if (stickBottom) messages.scrollTop = messages.scrollHeight;
    }
    if (final?.conversation_id && !convAtSend) {
      activeConvId = final.conversation_id;
      refreshChatHead();
      renderSohbetler?.();
    }
    refreshStatus();
    return;
  }
  const mode = $("#mode-select").value;
  startActivityWatch();
  const payload = {message: text || "Bu görsel(ler)de ne var?",
                   mode, image_path: imgs[0]?.path || null,
                   image_paths: imgs.map(i => i.path),
                   project_id: $("#project-select").value || null,
                   conversation_id: activeConvId,
                   artifact_id: (typeof _artSel !== "undefined" && _artSel
                                 && _artSelTs && Date.now() - _artSelTs < 900000)
                                ? _artSel : null,
                   resume_run_id: pendingResumeRunId || undefined};
  pendingResumeRunId = null;   // N3 — tek seferlik
  // S18/F3 — akış başladıktan sonra asla tam-yanıt POST'una düşme:
  // sunucu isteği zaten çalıştırmış olabilir (araç/dosya yan etkileri).
  let streamed = false, streamStarted = false, stallTimer = null;
  const abort = new AbortController();
  activeStream = {abort, stream_id: ""};
  $("#stream-stop")?.classList.add("on");
  try {
    // 1) SSE akışı — model çıktısı delta delta gelir
    const resp = await fetch("/api/chat/stream", {
      method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify(payload), signal: abort.signal});
    if (resp.ok && resp.body) {
      streamed = true; streamStarted = true;
      const bot = addMsg("", "bot");
      const node = bot.firstChild;
      let acc = "", buf = "", final = null, errInfo = null;
      // Canlı akış şeridi — ajan olayları (tur/araç/plan) metnin
      // altında akar; delta güncellemeleri node.textContent'i ezer ama
      // bu ayrı container'a yazıldığı için korunur.
      const flow = document.createElement("div");
      flow.className = "flow-strip";
      node.insertAdjacentElement("afterend", flow);
      // Aşama çipleri — Plan → Araçlar → Sentez → Tamam; olay
      // akışından türetilir (ayrı backend durumu yok).
      const PHASES = ["Plan", "Araçlar", "Sentez", "Tamam"];
      const phaseEl = document.createElement("div");
      phaseEl.className = "phase-chips";
      phaseEl.innerHTML = PHASES.map(p =>
        `<span class="phase-chip">${p}</span>`).join("");
      flow.insertAdjacentElement("beforebegin", phaseEl);
      let phaseIdx = -1, toolCount = 0, fileCount = 0;
      const setPhase = (i) => {
        if (i <= phaseIdx) return;
        phaseIdx = i;
        [...phaseEl.children].forEach((c, j) => {
          c.className = "phase-chip" +
            (j < i ? " done" : j === i ? " active" : "");
        });
      };
      const pendingSteps = [];
      const previewLabel = (tool, pv) => {
        const icons = {write_file: "✏️", edit_file: "✏️", multi_edit: "✏️",
          apply_patch: "🩹", run_command: "💻", browser_act: "🌐",
          browser_observe: "👁", delete_path: "🗑", delete_file: "🗑",
          create_dir: "📁", gmail: "✉️"};
        let label = (icons[tool] || "👁") + " " + (tool || "araç");
        if (pv.path) label += " · " + String(pv.path).split(/[\\/]/).pop();
        if (pv.kind === "diff" && pv.diff) {
          let add = 0, del = 0;
          for (const ln of String(pv.diff).split("\n")) {
            if (ln.startsWith("+") && !ln.startsWith("+++")) add++;
            else if (ln.startsWith("-") && !ln.startsWith("---")) del++;
          }
          label += ` (+${add}/−${del})`;
        } else if (pv.kind === "cmd" && pv.command) {
          label += " · " + String(pv.command).slice(0, 60);
        } else if (pv.kind === "browser" && pv.url) {
          label += " · " + String(pv.url).slice(0, 60);
        } else if (pv.kind === "send" && pv.to) {
          label += " · → " + String(pv.to).slice(0, 60);
        }
        return label;
      };
      const flowStep = (ev) => {
        if (!flow.isConnected || !ev || !ev.type) return;
        const t = ev.type;
        const add = (text, cls) => {
          const ln = document.createElement("div");
          ln.className = "flow-step" + (cls ? " " + cls : "");
          ln.textContent = text;
          flow.appendChild(ln);
          while (flow.children.length > 40) flow.firstChild.remove();
        };
        if (t === "tool_start") {
          setPhase(1);
          toolCount++;
          const ln = document.createElement("div");
          ln.className = "flow-step pending";
          ln.textContent = "▸ " + (ev.tool || "araç") +
            (ev.args ? " · " + ev.args : "");
          flow.appendChild(ln);
          pendingSteps.push({tool: ev.tool, el: ln});
          while (flow.children.length > 40) flow.firstChild.remove();
        } else if (t === "tool_done") {
          let hit = null;
          for (let i = pendingSteps.length - 1; i >= 0; i--) {
            if (pendingSteps[i].tool === ev.tool) {
              hit = pendingSteps.splice(i, 1)[0]; break;
            }
          }
          const txt = "✓ " + (ev.tool || "araç") +
            (ev.duration_ms != null ? " · " + ev.duration_ms + "ms" : "");
          if (hit) {
            hit.el.className = "flow-step done";
            hit.el.textContent = txt;
          } else add(txt, "done");
        } else if (t === "preview" && ev.preview) {
          const pv = ev.preview;
          if (pv.kind === "diff") fileCount++;
          const det = document.createElement("details");
          det.className = "flow-preview";
          const cap = document.createElement("summary");
          cap.textContent = previewLabel(ev.tool, pv);
          det.appendChild(cap);
          const body = document.createElement("div");
          body.className = "flow-preview-body";
          if (pv.kind === "diff" && pv.diff) {
            const pre = document.createElement("pre");
            pre.className = "pv-diff";
            for (const ln of String(pv.diff).split("\n")) {
              const row = document.createElement("div");
              row.className = ln.startsWith("+") && !ln.startsWith("+++")
                ? "pv-add" : ln.startsWith("-") && !ln.startsWith("---")
                ? "pv-del" : ln.startsWith("@@") ? "pv-hunk" : "";
              row.textContent = ln;
              pre.appendChild(row);
            }
            body.appendChild(pre);
            if (pv.pseudo) {
              const nt = document.createElement("div");
              nt.className = "pv-note";
              nt.textContent = "(uygulanacak değişikliğin özeti — " +
                "tam diff dosya yazılınca oluşur)";
              body.appendChild(nt);
            }
            if (pv.truncated) {
              const nt = document.createElement("div");
              nt.className = "pv-note"; nt.textContent = "(kısaltıldı)";
              body.appendChild(nt);
            }
          } else if (pv.kind === "cmd" && pv.command) {
            const pre = document.createElement("pre");
            pre.className = "pv-cmd";
            pre.textContent = "$ " + pv.command +
              (pv.cwd ? "\n# cwd: " + pv.cwd : "");
            body.appendChild(pre);
          } else if (pv.kind === "browser") {
            const pre = document.createElement("pre");
            pre.className = "pv-cmd";
            pre.textContent = `🌐 ${pv.url || "(url yok)"}\n` +
              `eylem: ${pv.action || "?"}` +
              (pv.selector ? ` · seçici: ${pv.selector}` : "") +
              (pv.text ? ` · metin: ${pv.text}` : "");
            body.appendChild(pre);
          } else if (pv.kind === "send") {
            const pre = document.createElement("pre");
            pre.className = "pv-cmd";
            pre.textContent = `✉️ ${pv.tool}\nkime: ${pv.to || "?"}\n` +
              `konu: ${pv.subject || "(konu yok)"}`;
            body.appendChild(pre);
          } else {
            const pre = document.createElement("pre");
            pre.className = "pv-cmd";
            pre.textContent = `${pv.tool || ""} ${pv.path || ""} ` +
              `${pv.note || ""}`.trim();
            body.appendChild(pre);
          }
          det.appendChild(body);
          flow.appendChild(det);
          while (flow.children.length > 40) flow.firstChild.remove();
        } else if (t === "plan") {
          setPhase(0);
          add(`📋 plan: ${(ev.steps || []).length} adım`);
        } else if (t === "review") {
          add(ev.verdict === "ok"
            ? "⚖️ DoD-jüri · istek karşılandı ✓"
            : "⚖️ DoD-jüri · eksik: " + (ev.detail || ""),
            ev.verdict === "ok" ? "done" : "warn");
        } else {
          if (t === "llm" && toolCount > 0) setPhase(2);
          const ctx = ev.ctx_est
            ? ` · ~${Math.round(ev.ctx_est / 1000)}k ctx` : "";
          const m = {
            llm: ev.round
              ? `⟳ tur ${ev.round}/${ev.max_rounds} — model düşünüyor${ctx}`
              : `⟳ model düşünüyor${ctx}`,
            retry: `↻ yeniden deneme ${ev.attempt || ""}`.trim(),
            continuation: `… devam turu ${ev.n || ""}/${ev.max || ""}`.trim(),
            degenerate: "⚠ " + (ev.detail || "tekrar kırpıldı"),
          };
          if (m[t]) add(m[t],
            (t === "retry" || t === "degenerate") ? "warn" : "");
        }
        if (stickBottom) messages.scrollTop = messages.scrollHeight;
      };
      // Sessizlik bekçisi — sunucu ~15sn'de bir ping basar; 2dk+ hiçbir
      // event gelmezse istek takılmış olabilir (model yüklemesi
      // takılması vb.). Not düşülür; ⏹ akışı kesip gönderi kuyruğunu
      // serbest bırakır.
      let lastEvt = Date.now(), stallWarned = false;
      stallTimer = setInterval(() => {
        if (!stallWarned && node.isConnected &&
            Date.now() - lastEvt > 120000) {
          stallWarned = true;
          const n = document.createElement("div");
          n.className = "error-card";
          n.textContent = "⏳ Yanıt 2+ dakikadır sessiz — model " +
            "yükleniyor veya uzun bir iş sürüyor olabilir. ⏹ ile " +
            "durdurup tekrar deneyebilirsin.";
          node.appendChild(n);
          if (stickBottom) messages.scrollTop = messages.scrollHeight;
        }
      }, 15000);
      const reader = resp.body.getReader(), dec = new TextDecoder();
      while (true) {
        const rd = await reader.read();
        if (rd.done) break;
        buf += dec.decode(rd.value, {stream: true});
        let idx;
        while ((idx = buf.indexOf("\n\n")) >= 0) {
          const evt = buf.slice(0, idx); buf = buf.slice(idx + 2);
          for (const line of evt.split("\n")) {
            if (!line.startsWith("data:")) continue;
            lastEvt = Date.now();
            let d; try { d = JSON.parse(line.slice(5).trim()); } catch (e) { continue; }
            if (d.start && d.stream_id && activeStream) activeStream.stream_id = d.stream_id;
            if (d.step) flowStep(d.step);
            if (d.type === "error") {
              errInfo = d;
              const card = document.createElement("div");
              card.className = "error-card";
              card.innerHTML = `<b>⚠️ ${escapeHtml(d.reason || "Hata")}</b>` +
                `<div>${escapeHtml(d.action || "")}</div>`;
              node.appendChild(card);
            }
            if (d.delta) {
              acc += d.delta;
              // Kullanıcı bu arada başka sohbete geçtiyse node
              // DOM'dan düşmüştür — güncelleme boşa gider, metin
              // sunucuda doğru sohbete yazılmış olur.
              if (node.isConnected) {
                node.textContent = stripToolBlocks(acc);
                if (errInfo) node.appendChild(Object.assign(document.createElement("div"),
                  {className: "error-card", textContent: errInfo.action || ""}));
                if (stickBottom) messages.scrollTop = messages.scrollHeight;
              }
            }
            if (d.done) final = d.payload;
          }
        }
      }
      const replyText = stripToolBlocks(
        (final && final.reply) || acc || "(boş yanıt)");
      flow.classList.add("done");
      setPhase(3);
      // Tur sonu mini-özet — akışta biriken sayaçlar + final trace
      const _tr = (final && final.trace) || {};
      const _ctx = _tr.ctx_used && _tr.ctx_limit
        ? `ctx %${Math.round(100 * _tr.ctx_used / _tr.ctx_limit)}` : "";
      const _hl = (final && final.health) || {};
      const _hi = _hl.level === "ok" ? "🟢" : _hl.level === "bad" ? "🔴"
        : _hl.level ? "🟡" : "";
      const _sum = document.createElement("div");
      _sum.className = "flow-summary";
      _sum.textContent =
        `📊 ${toolCount} araç · ${fileCount} dosya · ${_ctx} ${_hi}`
          .replace(/\s+/g, " ").trim();
      flow.appendChild(_sum);
      if (bot.isConnected) {
        bot.dataset.full = replyText;
        node.textContent = replyText;
        if (errInfo) {
          const card = document.createElement("div");
          card.className = "error-card";
          card.innerHTML = `<b>⚠️ Ne oldu?</b><div>${escapeHtml(errInfo.reason || "")}</div>` +
            `<div><b>Ne yapmalısın:</b> ${escapeHtml(errInfo.action || "")}</div>`;
          node.appendChild(card);
        }
        if (stickBottom) messages.scrollTop = messages.scrollHeight;
        if (final) { botExtras(bot, final, replyText); stampMsgNow(bot); }
      }
    }
  } catch (e) {
    // Akış başlamışsa kopma kullanıcıya haber verilir; istek tekrar
    // gönderilmez (çift yan etki riski).
    if (!streamStarted && e.name !== "AbortError") streamed = false;
    else {
      streamed = true;
      const host = $("#messages");
      if (host && e.name !== "AbortError") {
        const note = document.createElement("div");
        note.className = "error-card";
        note.textContent = "Bağlantı koptu — yanıt kısmi olabilir. "
          + "İstek yeniden gönderilmedi (yan etkileri önlemek için).";
        host.appendChild(note);
      }
    }
  } finally {
    activeStream = null;
    $("#stream-stop")?.classList.remove("on");
    if (stallTimer) { clearInterval(stallTimer); stallTimer = null; }
  }
  try {
    if (!streamed) {
      // 2) Eski tam-yanıt ucu (akış desteklenmiyorsa)
      const r = await api("/api/chat", {
        method: "POST", headers: {"Content-Type": "application/json"},
        body: JSON.stringify(payload)});
      const replyText = r.reply || "(boş yanıt)";
      // Yanıt geldiğinde başka sohbete geçtiyse DOM'a yazma —
      // sunucu yanıtı payload'daki conv'a doğru kaydetti; listeyi
      // tazele ki yeni konuşma görünsün.
      const viewOk = activeConvId === convAtSend;
      if (!viewOk) renderSohbetler?.();
      if (viewOk) {
        const bot = addMsg("", "bot");
        bot.dataset.full = replyText;
        // Backend id'siz sohbette konuşma id'si döner — benimsiyoruz
        if (r.conversation_id && !convAtSend) {
          activeConvId = r.conversation_id;
          refreshChatHead();
          renderSohbetler?.();
        }
        typewrite(bot, replyText, () => botExtras(bot, r, replyText));
      }
    }
  } catch (e) {
    if (activeConvId === convAtSend)
      addMsg("Sunucuya ulaşılamadı: " + e, "bot");
    // İstek hiç tamamlanamadıysa metni geri koy — kullanıcı
    // yeniden yazmak zorunda kalmasın. Sohbet değiştiyse kutuya
    // dokunma (o sohbetin taslağı ezilmesin).
    if (!streamStarted && text && activeConvId === convAtSend) {
      $("#input").value = text;
      draftSave?.();
    }
  } finally {
    stopActivityWatch();
  }
  refreshStatus();
  loadSuggestions?.();
}

function updateProjChip() {
  const sel = $("#project-select");
  const chip = $("#proj-chip");
  const name = sel.selectedOptions[0]?.textContent || "";
  const has = !!sel.value;
  chip.style.display = has ? "" : "none";
  chip.textContent = has ? "📁 " + name : "";
}
let slashCmds = [], slashShown = [], slashSel = 0;
function slashUpdate() {
  const menu = $("#slash-menu");
  const v = $("#input").value;
  if (!v.startsWith("/") || v.includes(" ")) {
    menu.classList.remove("open"); return;
  }
  const prefix = v.toLowerCase();
  slashShown = slashCmds.filter(c => c.startsWith(prefix));
  if (!slashShown.length || slashCmds.length === 0 && v.length > 1) {
    menu.classList.remove("open"); return;
  }
  slashSel = 0;
  menu.innerHTML = slashShown.map((c, i) => {
    const desc = slashMeta[c];
    return `<div class="slash-item${i === 0 ? " sel" : ""}" data-c="${c}">` +
      `<span class="sl-cmd">${c}</span>` +
      (desc ? `<span class="sl-desc">${escapeHtml(desc)}</span>` : "") +
      `</div>`;
  }).join("");
  menu.classList.add("open");
  menu.querySelectorAll(".slash-item").forEach(el =>
    el.onmousedown = e => { e.preventDefault(); slashPick(el.dataset.c); });
}
function slashPick(cmd) {
  $("#input").value = cmd + " ";
  draftSave?.();
  $("#input").focus();
  $("#slash-menu").classList.remove("open");
}

// ---------- 2.2.13 — sohbet mesajlarında sağ tık menüsü ----------
// Link üstünde: kopyala / web'de aç / web'de ara.
// Mesaj üstünde: mesajı kopyala + (seçim varsa) seçimi ara.
document.addEventListener("contextmenu", e => {
  const msg = e.target.closest(".msg");
  if (!msg) return;
  const link = e.target.closest("a[href]");
  const items = [];
  if (link && msg.contains(link)) {
    const url = link.href;
    items.push(
      {icon: "🔗", label: "Linki kopyala",
       fn: () => navigator.clipboard?.writeText(url).catch(() => {})},
      {icon: "↗", label: "Web'de aç",
       fn: () => window.open(url, "_blank")},
      {icon: "🔍", label: "Linki web'de ara",
       fn: () => window.open("https://duckduckgo.com/?q=" +
         encodeURIComponent(url), "_blank")});
  } else {
    const text = msg.dataset.full || msg.textContent || "";
    items.push({icon: "📋", label: "Mesajı kopyala",
      fn: () => navigator.clipboard?.writeText(text).catch(() => {})});
    const sel = (window.getSelection()?.toString() || "").trim();
    if (sel) {
      items.push({icon: "🔍",
        label: `"${sel.slice(0, 40)}${sel.length > 40 ? "…" : ""}" web'de ara`,
        fn: () => window.open("https://duckduckgo.com/?q=" +
          encodeURIComponent(sel), "_blank")});
      items.push({sep: true});
    }
    items.push({icon: "🔍", label: "Mesajı web'de ara",
      fn: () => window.open("https://duckduckgo.com/?q=" +
        encodeURIComponent(text.slice(0, 300)), "_blank")});
  }
  e.preventDefault();
  ctxMenu(e.clientX, e.clientY, items);
});

// chat-head butonlarını bir kez bağla (DOM hazır — script body sonunda)
wireChatHead();
