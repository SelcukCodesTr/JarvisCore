// Marjio web arayuzu — index.html'den bolunen modul.
// Klasik script: ust seviye let/const/fonksiyonlar dosyalar
// arasinda global kapsamda paylasilir; yukleme sirasi onemli.

let projectsCache = [];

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
  const vis = projectsCache.filter(pr => showArch || !pr.archived)
    .sort((a, b) => (b.updated_at || b.created_at || 0) -
                    (a.updated_at || a.created_at || 0));
  const list = vis.length ? vis.map(pr => {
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
         max-width:100%;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;
         font-size:11px">${escapeHtml(pr.root_path || "yol yok")}${ntask ? ` · ${ntask} görev` : ""}</small>
     </div>`;}).join("")
    : `<div style="text-align:center;color:var(--text-dim);padding:20px 0">📁<br><small>${showArch ? "Proje yok" : "Henüz proje yok — aşağıdan oluştur"}</small></div>`;
  if (!panelAlive(g)) return;
  p.innerHTML = `
    <div class="panel-section"><h3>Projeler</h3>
      ${hasArch ? `<label style="font-size:11.5px;color:var(--text-dim);display:flex;gap:6px;align-items:center;margin-bottom:6px">
        <input type="checkbox" id="show-arch" ${showArch ? "checked" : ""}> arşivlileri göster</label>` : ""}
      ${list}</div>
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
      `<div class="file-row">${f.type === "dir" ? "📁" : "📄"} ${esc(f.name)}</div>`).join("");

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

    body.innerHTML = `
      <h4>Görevler (${c.tasks.open} açık / ${c.tasks.done} tamam)</h4>
      ${tasks}
      <div class="mini-input">
        <input id="ck-task-input" placeholder="Yeni görev…">
        <button id="ck-task-add" style="padding:6px 12px; font-size:12px">Ekle</button>
      </div>
      <h4>Dosyalar (${c.files_total ?? c.files.length}${(c.files_total ?? 0) > c.files.length ? "+" : ""})</h4>${files}
      <h4>Hafıza</h4>${mem}
      <div class="mini-input" style="margin-top:6px">
        <input id="ck-mem-input" placeholder="Projeye not ekle…">
        <button id="ck-mem-add" style="padding:6px 12px; font-size:12px">Ekle</button>
      </div>
      ${vmem}
      <h4>Konum</h4>
      <div class="kv"><span>Sınıf</span><b>${c.location.class}</b></div>
      <div class="kv"><span>Kural</span><b style="font-size:11px">${esc(c.location.rule)}</b></div>`;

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
  } catch (e) {
    body.innerHTML = "Kokpit yüklenemedi: " + e;
  }
}

// ---------- durum paneli ----------
