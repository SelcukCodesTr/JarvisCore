// Eserler paneli — data/artifacts deposunun UI'ı (Claude Artifacts
// karşılığı). Liste + detay (önizleme/düzenleme/sürümler/silme).

const _ART_KIND = {
  markdown: ["📝", "#8ab4f8"], html: ["🌐", "#e8a0bf"],
  code: ["💻", "#a8d8a8"], text: ["📄", "#9aa0a6"]};
let _artSel = null;          // açık eser id
let _artView = "preview";    // preview | edit | version
let _artVer = null;          // görüntülenen sürüm no (null = güncel)

function _artIcon(kind) {
  const [ic, col] = _ART_KIND[kind] || _ART_KIND.text;
  return `<span style="color:${col}">${ic}</span>`;
}

function _artTime(ts) {
  return ts ? new Date(ts * 1000).toLocaleString("tr-TR",
    {day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit"})
    : "—";
}

async function renderEserler() {
  if (activeSec !== "eserler") return;
  const p = $("#panel");
  const g = panelStart();
  if (_artSel) return renderEserDetay(p, g);
  p.innerHTML = '<div class="panel-section">Yükleniyor…</div>';
  try {
    const d = await api("/api/artifacts?limit=300");
    if (!panelAlive(g)) return;
    const items = d.artifacts || [];
    p.innerHTML = `
      <div class="panel-section">
        <div style="display:flex;align-items:center;gap:8px;margin-bottom:10px">
          <b style="flex:1">Eserler</b>
          <span style="color:var(--text-dim);font-size:11px">${items.length} kayıt</span>
          <button id="art-new" style="font-size:11px">＋ Yeni eser</button>
        </div>
        <div id="art-list"></div>
      </div>`;
    const list = $("#art-list");
    if (!items.length) {
      list.innerHTML = `<div class="panel-section" style="color:var(--text-dim)">
        Henüz eser yok. Model'e "bunu belge/eser olarak kaydet" dediğinde
        ya da aşağıdan elle oluşturabilirsin.</div>`;
    } else {
      list.innerHTML = items.map(a => `
        <div class="kv art-row" data-id="${a.id}" style="cursor:pointer">
          <span>${_artIcon(a.kind)} <b>${escapeHtml(a.title)}</b>
            <br><small style="color:var(--text-dim)">
            ${a.kind} · ${a.versions || 0} sürüm · ${_artTime(a.updated_ts)}
            ${a.conversation_id ? " · 💬" + escapeHtml(String(a.conversation_id).slice(0, 8)) : ""}
            </small></span>
          <b style="color:var(--text-dim)">›</b>
        </div>`).join("");
      list.querySelectorAll(".art-row").forEach(el =>
        el.onclick = () => { _artSel = el.dataset.id; _artView = "preview"; _artVer = null; renderEserler(); });
    }
    $("#art-new").onclick = artNewForm;
  } catch (e) {
    p.innerHTML = `<div class="panel-section">Liste alınamadı: ${escapeHtml(String(e))}</div>`;
  }
}

function artNewForm() {
  const p = $("#panel");
  p.innerHTML = `
    <div class="panel-section">
      <div style="display:flex;gap:8px;margin-bottom:8px">
        <button id="art-back">‹ Geri</button>
        <b style="flex:1;align-self:center">Yeni eser</b>
      </div>
      <input id="art-title" placeholder="Başlık" style="width:100%;margin-bottom:6px">
      <select id="art-kind" style="width:100%;margin-bottom:6px">
        <option value="markdown">markdown (belge)</option>
        <option value="html">html (tasarım/uygulama)</option>
        <option value="code">code</option>
        <option value="text">text</option>
      </select>
      <textarea id="art-content" rows="14" style="width:100%"
        placeholder="İçerik…"></textarea>
      <button id="art-save" style="margin-top:8px">Oluştur</button>
    </div>`;
  $("#art-back").onclick = () => { _artSel = null; renderEserler(); };
  $("#art-save").onclick = async () => {
    const title = $("#art-title").value.trim() || "eser";
    const kind = $("#art-kind").value;
    const content = $("#art-content").value;
    const r = await api("/api/artifacts", {method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({title, kind, content})});
    if (r.error) { toast("Oluşturulamadı: " + r.error); return; }
    _artSel = r.id; _artView = "preview"; _artVer = null;
    renderEserler();
  };
}

async function renderEserDetay(p, g) {
  p.innerHTML = '<div class="panel-section">Yükleniyor…</div>';
  let a;
  try {
    const d = await api(`/api/artifacts/${_artSel}`);
    a = d.artifact;
  } catch (e) {
    if (panelAlive(g)) p.innerHTML =
      `<div class="panel-section">Yüklenemedi: ${escapeHtml(String(e))}</div>`;
    return;
  }
  if (!panelAlive(g)) return;
  // sürüm görünümü
  let content = a.content || "", viewingVer = null;
  if (_artVer != null) {
    try {
      const vd = await api(`/api/artifacts/${_artSel}/versions/${_artVer}`);
      content = vd.content || "";
      viewingVer = _artVer;
    } catch (e) { /* sürüm yoksa güncele düş */ _artVer = null; }
  }
  if (!panelAlive(g)) return;

  const previewHtml = () => {
    if (a.kind === "html")
      return `<iframe sandbox="allow-scripts" srcdoc="${escapeHtml(content)}"
        style="width:100%;height:380px;border:1px solid var(--border);
        border-radius:8px;background:#fff"></iframe>`;
    if (a.kind === "markdown")
      return `<div class="msg-text" style="background:var(--bg);
        border:1px solid var(--border);border-radius:8px;
        padding:12px;max-height:420px;overflow-y:auto">${richHtml(content)}</div>`;
    return `<pre style="background:var(--bg);border:1px solid var(--border);
      border-radius:8px;padding:12px;max-height:420px;overflow:auto;
      font-size:12px;white-space:pre-wrap">${escapeHtml(content)}</pre>`;
  };

  p.innerHTML = `
    <div class="panel-section">
      <div style="display:flex;gap:6px;margin-bottom:8px;flex-wrap:wrap">
        <button id="art-back2">‹ Eserler</button>
        <b style="flex:1;align-self:center;overflow:hidden;
          text-overflow:ellipsis">${_artIcon(a.kind)} ${escapeHtml(a.title)}</b>
      </div>
      <div style="font-size:11px;color:var(--text-dim);margin-bottom:8px">
        ${a.kind} · ${a.versions || 0} sürüm · güncel: v${a.current}
        ${viewingVer ? ` · <b style="color:var(--accent)">v${viewingVer} görüntüleniyor</b>` : ""}
        · ${_artTime(a.updated_ts)}
      </div>
      <div style="display:flex;gap:6px;margin-bottom:8px;flex-wrap:wrap">
        <button class="art-mode" data-m="preview"
          style="font-size:11px">👁 Önizleme</button>
        <button class="art-mode" data-m="edit"
          style="font-size:11px">✎ Düzenle</button>
        <button id="art-del" style="font-size:11px;margin-left:auto">🗑 Sil</button>
      </div>
      <div id="art-body"></div>
      <div id="art-vers" style="margin-top:10px"></div>
    </div>`;

  const body = $("#art-body");
  const versBox = $("#art-vers");
  const showPreview = () => {
    _artView = "preview";
    body.innerHTML = previewHtml();
  };
  const showEdit = () => {
    _artView = "edit";
    body.innerHTML = `
      <textarea id="art-edit" rows="16" style="width:100%">${escapeHtml(a.content || "")}</textarea>
      <div style="display:flex;gap:6px;margin-top:6px">
        <button id="art-save2">Kaydet (yeni sürüm)</button>
        <button id="art-cancel">Vazgeç</button>
      </div>`;
    $("#art-save2").onclick = async () => {
      const r = await api(`/api/artifacts/${_artSel}`, {method: "PUT",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({content: $("#art-edit").value,
                              note: "panel düzenlemesi"})});
      if (r.error) { toast("Kaydedilemedi: " + r.error); return; }
      _artVer = null; renderEserler();
    };
    $("#art-cancel").onclick = showPreview;
  };
  const showVersions = async () => {
    try {
      const vd = await api(`/api/artifacts/${_artSel}/versions`);
      const vs = vd.versions || [];
      versBox.innerHTML = `<div style="font-size:11px;color:var(--text-dim);
        margin-bottom:4px">Sürümler:</div>` + vs.slice().reverse().map(v => `
        <div class="kv" data-v="${v.v}" style="cursor:pointer;font-size:11.5px">
          <span>v${v.v} · ${v.note || ""}</span>
          <small style="color:var(--text-dim)">${_artTime(v.ts)} · ${v.size}B</small>
        </div>`).join("");
      versBox.querySelectorAll(".kv").forEach(el => el.onclick = () => {
        _artVer = parseInt(el.dataset.v, 10);
        if (_artVer === a.current) _artVer = null;
        renderEserler();
      });
    } catch (e) { versBox.innerHTML = ""; }
  };

  if (_artView === "edit" && viewingVer == null) showEdit(); else showPreview();
  p.querySelectorAll(".art-mode").forEach(b => b.onclick = () =>
    b.dataset.m === "edit" ? showEdit() : showPreview());
  $("#art-back2").onclick = () => { _artSel = null; renderEserler(); };
  $("#art-del").onclick = async () => {
    if (!await uiConfirm(`"${a.title}" eseri silinsin mi?`, {danger: true})) return;
    await api(`/api/artifacts/${_artSel}`, {method: "DELETE"});
    _artSel = null; renderEserler();
  };
  showVersions();
}
