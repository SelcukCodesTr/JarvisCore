// Marjio web arayuzu — index.html'den bolunen modul.
// Klasik script: ust seviye let/const/fonksiyonlar dosyalar
// arasinda global kapsamda paylasilir; yukleme sirasi onemli.

let projectsCache = [];
let pjQuery = "";
let pjSort = localStorage.getItem("jc_pj_sort") || "updated";
let pjShowAll = false;
const PJ_PAGE = 5;

// Son 7 gün aktivite çubukları — health.pulse dizisi (7 int)
function _pulseBars(pulse) {
  const arr = Array.isArray(pulse) ? pulse : [];
  if (!arr.some(v => v > 0)) return "";
  const mx = Math.max(1, ...arr);
  return `<span title="Son 7 gün aktivite" style="display:inline-flex;flex:none;` +
    `align-items:flex-end;gap:1px;height:12px;vertical-align:middle">` +
    arr.map(v => `<i style="width:3px;height:${Math.max(1, Math.round(v / mx * 12))}px;` +
      `background:var(--accent,#4fc3f7);border-radius:1px;display:inline-block"></i>`).join("") +
    `</span>`;
}

function _ago(ts) {
  if (!ts) return "";
  const d = Date.now() / 1000 - Number(ts);
  if (d < 60) return "az önce";
  if (d < 3600) return Math.floor(d / 60) + "dk";
  if (d < 86400) return Math.floor(d / 3600) + "s";
  return Math.floor(d / 86400) + "g";
}

async function loadProjects() {
  try {
    const r = await api("/api/projects");
    projectsCache = r.projects;
    const sel = $("#project-select");
    const cur = sel.value;
    sel.innerHTML = '<option value="">Proje yok</option>' +
      r.projects.map(p => `<option value="${escapeHtml(p.id)}">${escapeHtml(p.name)}</option>`).join("");
    if (cur) sel.value = cur;
    // Aktif sohbetin projesi listede yoksa (silinmiş/arşivli) bile
    // seçim korunur — sohbetin proje bağı sessizce kaybolmasın.
    if (typeof _convProject !== "undefined" && _convProject &&
        ![...sel.options].some(o => o.value === _convProject)) {
      const o = document.createElement("option");
      o.value = _convProject; o.textContent = "🗂 " + _convProject;
      sel.appendChild(o);
    }
    if (typeof _convProject !== "undefined" && _convProject)
      sel.value = _convProject;
  } catch (e) {}
}

async function renderProjeler() {
  if (activeSec !== "projeler") return;   // geç kalan render paneli ezmesin
  await loadProjects();
  const p = $("#panel");
  const g = panelStart();
  const showArch = localStorage.getItem("jc_show_archived") === "1";
  const hasArch = projectsCache.some(pr => pr.archived);
  const q = (pjQuery || "").toLowerCase();
  let vis = projectsCache.filter(pr => showArch || !pr.archived);
  if (q) vis = vis.filter(pr =>
    (pr.name || "").toLowerCase().includes(q) ||
    (pr.root_path || "").toLowerCase().includes(q) ||
    (pr.id || "").toLowerCase().includes(q));
  const _score = pr => (pr.health && typeof pr.health.score === "number")
    ? pr.health.score : null;
  if (pjSort === "name")
    vis.sort((a, b) => (a.name || "").localeCompare(b.name || "", "tr"));
  else if (pjSort === "health")
    vis.sort((a, b) => (_score(a) ?? 101) - (_score(b) ?? 101));
  else if (pjSort === "activity")
    vis.sort((a, b) =>
      ((b.health && b.health.activity_7d) || 0) -
      ((a.health && a.health.activity_7d) || 0));
  else
    vis.sort((a, b) => (b.updated_at || b.created_at || 0) -
                       (a.updated_at || a.created_at || 0));
  // Karşılaştırma — sağlık skoruna göre (en riskli üstte), en çok 6.
  const cmp = vis.filter(pr => pr.health)
    .sort((a, b) => a.health.score - b.health.score).slice(0, 6);
  const cmpHtml = cmp.length >= 2 ? `<div class="panel-section"><h3>Karşılaştırma</h3>` +
    cmp.map(pr => {
      const h = pr.health;
      const hcol = h.score >= 70 ? "var(--ok,#4caf50)"
        : h.score >= 40 ? "var(--accent-warm,#ff9800)"
        : "var(--danger,#f44336)";
      return `<div class="pj-cmp" data-id="${pr.id}" title="Kokpiti aç"
        style="display:grid;grid-template-columns:minmax(0,1fr) auto;gap:2px 8px;
          padding:4px 2px;border-bottom:1px solid var(--border,#333);cursor:pointer">
        <span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap">
          ${escapeHtml(pr.name)}</span>
        <span style="font-size:11px;color:${hcol};white-space:nowrap">
          ${h.score} · ${h.activity_7d} olay · ${h.errors} hata ·
          ${h.tasks_done}/${h.tasks_total} görev</span>
        <span style="grid-column:1/-1">${_pulseBars(h.pulse)}</span>
      </div>`;
    }).join("") + `</div>` : "";
  // Liste 5'le sınırlı — gerisi "daha fazlasını gör" ile açılır
  const shown = pjShowAll ? vis : vis.slice(0, PJ_PAGE);
  const moreBtn = vis.length > PJ_PAGE ?
    `<button id="pj-more" style="width:100%;margin-top:6px;font-size:11.5px;` +
    `padding:6px;background:none;border:1px dashed var(--border);` +
    `border-radius:8px;color:var(--text-dim);cursor:pointer">` +
    `${pjShowAll ? "▲ daralt" : `▾ ${vis.length - PJ_PAGE} proje daha — göster`}</button>` : "";
  const list = shown.length ? shown.map(pr => {
    const ntask = (pr.tasks || []).length;
    const h = pr.health;
    const hcol = h ? (h.score >= 70 ? "var(--ok,#4caf50)" : h.score >= 40 ? "var(--accent-warm,#ff9800)" : "var(--danger,#f44336)") : "";
    const dot = pr.color
      ? `<span style="display:inline-block;width:9px;height:9px;border-radius:50%;background:${escapeHtml(pr.color)};margin-right:6px"></span>` : "";
    const hbadge = h ? ` <span title="Sağlık: ${h.score}/100 — ${h.level} · 7g aktivite:${h.activity_7d} · dosya:${h.files} · hata:${h.errors} · görev:${h.tasks_done}/${h.tasks_total}"
      style="font-size:10px;color:${hcol};border:1px solid ${hcol};border-radius:8px;padding:0 5px;margin-left:4px">${h.score}</span>` : "";
    return `<div class="proj-item" data-id="${pr.id}"
        style="display:grid;grid-template-columns:minmax(0,1fr) auto;align-items:center;gap:2px 8px">
       <span style="display:flex;align-items:center;gap:2px;min-width:0;
         overflow:hidden;text-overflow:ellipsis;white-space:nowrap">
         ${dot}${pr.archived ? "🗄 " : ""}<b style="font-weight:600;overflow:hidden;
           text-overflow:ellipsis;white-space:nowrap">${escapeHtml(pr.name)}</b>${hbadge}</span>
       <span style="display:flex;gap:2px;flex:none">
         <button class="pj-arch" data-id="${pr.id}" title="${pr.archived ? "Arşivden çıkar" : "Arşivle"}"
           style="background:none;border:none;cursor:pointer;font-size:12px">${pr.archived ? "📤" : "🗄"}</button>
         <button class="pj-del" data-id="${pr.id}" title="Kaydı sil (klasör korunur)"
           style="background:none;border:none;color:var(--text-dim);cursor:pointer;font-size:12px">🗑</button>
       </span>
       <small title="${escapeHtml(pr.root_path || "")}" style="grid-column:1/-1;
         display:flex;align-items:center;gap:8px;max-width:100%;
         overflow:hidden;text-overflow:ellipsis;white-space:nowrap;
         font-size:11px"><span style="flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${escapeHtml(pr.root_path || "yol yok")}${ntask ? ` · ${ntask} görev` : ""}</span>${h ? _pulseBars(h.pulse) : ""}</small>
     </div>`;}).join("")
    : `<div style="text-align:center;color:var(--text-dim);padding:20px 0">📁<br><small>${showArch ? "Proje yok" : "Henüz proje yok — aşağıdan oluştur"}</small></div>`;
  if (!panelAlive(g)) return;
  p.innerHTML = `
    ${cmpHtml}
    <div class="panel-section"><h3>Projeler</h3>
      <div class="mini-input" style="display:flex;gap:6px;margin-bottom:6px">
        <input id="pj-search" placeholder="Ara: ad / yol…" value="${escapeHtml(pjQuery)}" style="flex:1">
        <select id="pj-sort" style="font-size:11.5px;max-width:44%">
          <option value="updated" ${pjSort === "updated" ? "selected" : ""}>son aktivite</option>
          <option value="health" ${pjSort === "health" ? "selected" : ""}>sağlık</option>
          <option value="activity" ${pjSort === "activity" ? "selected" : ""}>7g aktivite</option>
          <option value="name" ${pjSort === "name" ? "selected" : ""}>isim</option>
        </select>
      </div>
      ${hasArch ? `<label style="font-size:11.5px;color:var(--text-dim);display:flex;gap:6px;align-items:center;margin-bottom:6px">
        <input type="checkbox" id="show-arch" ${showArch ? "checked" : ""}> arşivlileri göster</label>` : ""}
      ${list}${moreBtn}</div>
    <div class="panel-section"><h3>Yeni proje</h3>
      <div class="mini-input"><input id="np-name" placeholder="Proje adı"></div>
      <div class="mini-input"><input id="np-path" placeholder="Klasör yolu (herhangi bir yer)"></div>
      <div class="mini-input"><input id="np-desc" placeholder="Açıklama (opsiyonel)"></div>
      <button id="np-btn" style="margin-top:8px; width:100%; font-size:12.5px">+ Proje oluştur</button>
      <div class="readonly-note">Herhangi bir klasöre proje açılabilir.
        Sistem/finansal konumlar politika tarafından korunur.</div>
    </div>`;
  p.querySelectorAll(".proj-item").forEach(el =>
    el.onclick = ev => {
      if (ev.target.closest(".pj-arch,.pj-del")) return;
      closePanel(); openCockpit(el.dataset.id);
    });
  p.querySelectorAll(".pj-cmp").forEach(el =>
    el.onclick = () => { closePanel(); openCockpit(el.dataset.id); });
  const _ps = $("#pj-search");
  if (_ps) _ps.oninput = e => {
    pjQuery = e.target.value;
    // DOM'u yeniden kurmadan listeyi filtrele — renderProjeler
    // tüm paneli yeniden çizer; arama sırasında scroll zıplamasın
    // diye hafif yaklaşım: state güncellenir, re-render debounce'suz
    // ama input korumalı (value'yu koruyoruz).
    renderProjeler();
    const el2 = $("#pj-search");
    if (el2) { el2.focus(); el2.setSelectionRange(el2.value.length, el2.value.length); }
  };
  const _po = $("#pj-sort");
  if (_po) _po.onchange = e => {
    pjSort = e.target.value;
    localStorage.setItem("jc_pj_sort", pjSort);
    renderProjeler();
  };
  const _pm = $("#pj-more");
  if (_pm) _pm.onclick = () => { pjShowAll = !pjShowAll; renderProjeler(); };
  $("#show-arch") && ($("#show-arch").onchange = e => {
    localStorage.setItem("jc_show_archived", e.target.checked ? "1" : "0");
    renderProjeler();
  });
  p.querySelectorAll(".pj-arch").forEach(b => b.onclick = async e => {
    e.stopPropagation();
    const pr = projectsCache.find(x => x.id === b.dataset.id);
    await api(`/api/projects/${b.dataset.id}`, {method: "PATCH",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({archived: !pr?.archived})});
    renderProjeler();
  });
  p.querySelectorAll(".pj-del").forEach(b => b.onclick = async e => {
    e.stopPropagation();
    const pr = projectsCache.find(x => x.id === b.dataset.id);
    // projeye bağlı sohbet sayısı — silme uyarısına eklenir
    let nconv = 0;
    try {
      const cv = await api("/api/conversations");
      nconv = (cv.items || []).filter(c => c.project_id === b.dataset.id).length;
    } catch (err) {}
    if (!await uiConfirm(`"${pr?.name}" projesinin kaydı silinsin mi?\n\n` +
                 `Klasör ve dosyalar SİLİNMEZ — sadece Marjio kaydı gider.` +
                 (pr?.tasks?.length ? `\n⚠ ${pr.tasks.length} görev kaybolur.` : "") +
                 (nconv ? `\n💬 ${nconv} sohbet "Projesiz" olur.` : ""), {danger:true})) return;
    await api(`/api/projects/${b.dataset.id}`, {method: "DELETE"});
    if (cockpitPid === b.dataset.id) $("#cockpit").classList.remove("open");
    await loadProjects(); renderProjeler();
  });
  $("#np-btn").onclick = async () => {
    const name = $("#np-name").value.trim();
    const path = $("#np-path").value.trim();
    if (!name || !path) return;
    const r = await api("/api/projects", {
      method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify({name, root_path: path,
                            description: $("#np-desc").value.trim()}),
    });
    if (r.id) {
      $("#np-name").value = ""; $("#np-path").value = "";
      await loadProjects(); renderProjeler();
      openCockpit(r.id);
    } else {
      toast("Proje oluşturulamadı: " +
            (apiErr(r) || JSON.stringify(r)));
    }
  };
}

// ---------- kokpit ----------
let cockpitPid = null;

async function openCockpit(pid) {
  cockpitPid = pid;
  $("#cockpit").classList.add("open");
  await renderCockpit();
}
async function renderCockpit() {
  // Kokpit panel değil, overlay — activeSec'e bağlı değil. Proje
  // satırına tıklayınca closePanel() activeSec'i null yapar; guard
  // olsaydı "Yükleniyor…"da takılırdı (gerçek bug).
  if (!cockpitPid) return;
  const body = $("#ck-body");
  body.innerHTML = "Yükleniyor…";
  try {
    const c = await api(`/api/projects/${cockpitPid}/cockpit`);
    $("#ck-name").textContent = c.project.name;
    $("#ck-path").textContent = c.project.root_path;
    if (c.project.color) $("#ck-color").value = c.project.color;
    const esc = s => escapeHtml(s);  // E1: tek kaçış kaynağı (00-core.js)

    const tasks = c.tasks.items.map(t => `
      <div class="task-row ${t.status === "tamamlandi" ? "done" : ""}">
        <span class="t">${esc(t.title)}</span>
        <select data-tid="${t.id}">
          ${["acik","suruyor","tamamlandi","iptal"].map(s =>
            `<option ${s === t.status ? "selected" : ""}>${s}</option>`).join("")}
        </select>
        <button class="tk-del" data-tid="${t.id}" title="Görevi sil"
          style="background:none;border:none;color:var(--text-dim);cursor:pointer;font-size:11px">✕</button>
      </div>`).join("") || '<small style="color:var(--text-dim)">Görev yok</small>';

    const files = c.files.map(f =>
      `<div class="file-row"><span style="flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${f.type === "dir" ? "📁" : "📄"} ${esc(f.name)}</span></div>`).join("");

    const mem = c.memory.map(m =>
      `<div class="mem-row" style="display:flex;align-items:center;gap:6px">
         <span style="flex:1"><b>${esc(m.kind)}</b> · ${esc(m.content.slice(0, 140))}</span>
         <button class="mem-del" data-mid="${m.id}" title="Sil"
           style="background:none;border:none;color:var(--text-dim);cursor:pointer">✕</button>
       </div>`).join("")
      || '<small style="color:var(--text-dim)">Kayıt yok</small>';

    // Vektör hafızası — projeye ait semantik indekslenmiş anılar
    let vmem = "";
    try {
      const vr = await api(`/api/vectormem/recent?project_id=` +
        `${encodeURIComponent(cockpitPid)}&limit=10`);
      const items = vr.results || [];
      if (items.length) {
        vmem = `<h4>Vektör Anılar (${items.length})</h4>` + items.map(v =>
          `<div class="mem-row" style="display:flex;align-items:center;gap:6px">` +
          `<span style="flex:1"><b>${esc(v.kind || "not")}</b> · ` +
          `${esc((v.text || "").slice(0, 140))}</span></div>`).join("");
      }
    } catch (e) { /* vektör katmanı opsiyonel */ }

    // Prosedürel bellek — bu projede işe yaramış ajan kalıpları
    const procs = (c.procedures || []).map(pr =>
      `<div class="mem-row"><b>${esc(pr.title || pr.id)}</b>` +
      ` <small style="color:var(--text-dim)">×${pr.uses || 1} kullanım</small>` +
      `<br><small style="color:var(--text-dim)">${esc((pr.message_sample || "").slice(0, 110))}</small></div>`).join("");

    // Son aktivite akışı + 7g nabız — span'e flex:1+min-width:0
    // şart: yoksa uzun özet flex öğesini şişirir ve kokpitten taşar
    const act = (c.activity || []).map(a =>
      `<div class="file-row" style="display:flex;gap:8px;align-items:baseline">` +
      `<small style="color:var(--text-dim);flex:none">${_ago(a.ts)}</small>` +
      `<span style="flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(a.summary || a.kind || "")}</span></div>`).join("")
      || '<small style="color:var(--text-dim)">Kayıt yok</small>';

    // Sık değişen dosyalar — journal file_change'lerinden
    const hot = (c.hot_files || []).map(f =>
      `<div class="file-row"><span style="flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">🔥 ${esc(f.rel)}</span> <small style="color:var(--text-dim);flex:none">×${f.count}</small></div>`).join("");

    // Sıradaki görev çipi — composer'a hazır prompt düşer
    const nxt = c.next_task ?
      `<div id="ck-next" style="display:flex;align-items:center;gap:8px;` +
      `background:var(--accent-dim,rgba(79,195,247,.08));border:1px solid var(--accent,#4fc3f7);` +
      `border-radius:8px;padding:7px 10px;margin-bottom:8px;font-size:12.5px">` +
      `<span style="flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">` +
      `🎯 Sıradaki: <b>${esc(c.next_task.title)}</b></span>` +
      `<button id="ck-next-go" style="flex:none;font-size:11.5px;padding:4px 10px">Başlayalım</button></div>` : "";

    const risk = (c.location && c.location.risk_note) ?
      `<div class="kv"><span>⚠</span><b style="color:var(--accent-warm,#ff9800);font-size:11px;font-weight:400">${esc(c.location.risk_note)}</b></div>` : "";

    body.innerHTML = `
      ${nxt}
      <h4>Görevler (${c.tasks.open} açık / ${c.tasks.done} tamam)</h4>
      ${tasks}
      <div class="mini-input">
        <input id="ck-task-input" placeholder="Yeni görev…">
        <button id="ck-task-add" style="padding:6px 12px; font-size:12px">Ekle</button>
      </div>
      <h4>Dosyalar (${c.files_total ?? c.files.length}${(c.files_total ?? 0) > c.files.length ? "+" : ""})</h4>${files}
      ${hot ? `<h4>Sık değişen dosyalar</h4>${hot}` : ""}
      <h4 style="display:flex;align-items:center;gap:8px">Aktivite ${_pulseBars(c.pulse)}</h4>${act}
      <h4>Hafıza</h4>${mem}
      <div class="mini-input" style="margin-top:6px">
        <input id="ck-mem-input" placeholder="Projeye not ekle…">
        <button id="ck-mem-add" style="padding:6px 12px; font-size:12px">Ekle</button>
      </div>
      ${vmem}
      ${procs ? `<h4>Prosedürler</h4>${procs}` : ""}
      <h4>Konum</h4>
      <div class="kv"><span>Sınıf</span><b>${c.location.class}</b></div>
      <div class="kv"><span>Kural</span><b style="font-size:11px">${esc(c.location.rule)}</b></div>
      ${risk}`;

    body.querySelectorAll(".mem-del").forEach(btn =>
      btn.onclick = async () => {
        const row = btn.closest(".mem-row");
        const txt = (row?.querySelector("span")?.textContent || "").slice(0, 60);
        if (!await uiConfirm(`"${txt}…" silinsin mi?`, {danger: true})) return;
        await api(`/api/projects/${cockpitPid}/memory/${btn.dataset.mid}`,
                  {method: "DELETE"});
        renderCockpit();
      });
    $("#ck-mem-add") && ($("#ck-mem-add").onclick = async () => {
      const v = $("#ck-mem-input").value.trim();
      if (!v) return;
      const r = await api(`/api/projects/${cockpitPid}/memory`, {
        method: "POST", headers: {"Content-Type": "application/json"},
        body: JSON.stringify({kind: "not", content: v})});
      if (r.ok) { $("#ck-mem-input").value = ""; renderCockpit(); }
      else toast("Eklenemedi: " + (r.detail || "hata"));
    });
    body.querySelectorAll(".tk-del").forEach(btn =>
      btn.onclick = async () => {
        const title = btn.closest(".task-row")?.querySelector(".t")?.textContent || "";
        if (!await uiConfirm(`"${title}" görevi silinsin mi?`, {danger: true})) return;
        await api(`/api/projects/${cockpitPid}/tasks/${btn.dataset.tid}`,
                  {method: "DELETE"});
        renderCockpit();
      });

    body.querySelectorAll(".task-row select").forEach(sel =>
      sel.onchange = async () => {
        await api(`/api/projects/${cockpitPid}/tasks/${sel.dataset.tid}/status`, {
          method: "POST", headers: {"Content-Type": "application/json"},
          body: JSON.stringify({status: sel.value}),
        });
        renderCockpit();
      });
    $("#ck-task-add").onclick = async () => {
      const v = $("#ck-task-input").value.trim();
      if (!v) return;
      await api(`/api/projects/${cockpitPid}/tasks`, {
        method: "POST", headers: {"Content-Type": "application/json"},
        body: JSON.stringify({title: v}),
      });
      renderCockpit();
    };
    const _ng = $("#ck-next-go");
    if (_ng && c.next_task) _ng.onclick = () => {
      const inp = $("#input");
      if (inp) {
        inp.value = `“${c.next_task.title}” görevine devam edelim`;
        inp.focus();
      }
      closePanel();
    };
    // Başlıkta arşivle/geri-al — satırdaki 🗄 ile aynı PATCH
    const _ab = $("#ck-arch");
    if (_ab) {
      const wasArch = !!c.project.archived;
      _ab.textContent = wasArch ? "📤" : "🗄";
      _ab.title = wasArch ? "Arşivden çıkar" : "Arşivle";
      _ab.onclick = async () => {
        await api(`/api/projects/${cockpitPid}`, {method: "PATCH",
          headers: {"Content-Type": "application/json"},
          body: JSON.stringify({archived: !wasArch})});
        toast(wasArch ? "Arşivden çıkarıldı" : "Arşivlendi");
        loadProjects();
        if (activeSec === "projeler") renderProjeler();
        renderCockpit();
      };
    }
  } catch (e) {
    body.innerHTML = "Kokpit yüklenemedi: " + e;
  }
}

// ---------- durum paneli ----------
