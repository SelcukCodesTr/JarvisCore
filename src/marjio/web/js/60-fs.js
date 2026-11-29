// Marjio web arayuzu — index.html'den bolunen modul.
// Klasik script: ust seviye let/const/fonksiyonlar dosyalar
// arasinda global kapsamda paylasilir; yukleme sirasi onemli.

async function fsOpen(path) {
  try {
    await api("/api/fs/open", {method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({path})});
  } catch (e) { toast("Klasör açılamadı: " + escapeHtml(String(e))); }
}

// ---------- dosya gezgini (genişletilebilir ağaç) ----------
let fsPath = "C:\\JarvisCore";

function joinPath(base, name) {
  return base.replace(/[\\/]+$/, "") + "\\" + name;
}

async function fsTree(path, depth, container) {
  const r = await api("/api/fs/list?path=" + encodeURIComponent(path));
  if (!r.ok) {
    container.innerHTML =
      `<div class="warn-box" style="margin-left:${depth*16}px">${escapeHtml(r.data?.error || r.decision?.reason || "Hata")}</div>`;
    return;
  }
  const entries = (r.data.entries || [])
    .sort((a, b) => ((a.type === "dir" ? 0 : 1) - (b.type === "dir" ? 0 : 1))
                 || a.name.localeCompare(b.name, "tr"));
  const frag = document.createElement("div");
  for (const en of entries) {
    const row = document.createElement("div");
    row.className = "fs-item" + (en.type === "dir" ? " dir" : "");
    row.style.paddingLeft = (8 + depth * 16) + "px";
    if (en.type === "dir") {
      row.innerHTML = `<span class="fs-arrow" style="width:14px">▸</span>
        <span>📁</span><span style="flex:1">${escapeHtml(en.name)}</span>`;
      const child = document.createElement("div");
      child.style.display = "none";
      row.onclick = async () => {
        const arrow = row.querySelector(".fs-arrow");
        if (child.style.display === "none") {
          child.style.display = "";
          arrow.textContent = "▾";
          if (!child.dataset.loaded) {
            child.dataset.loaded = "1";
            child.innerHTML = '<small style="color:var(--text-dim)">…</small>';
            await fsTree(joinPath(r.data.path, en.name), depth + 1, child);
          }
        } else {
          child.style.display = "none";
          arrow.textContent = "▸";
        }
      };
      frag.appendChild(row);
      frag.appendChild(child);
    } else {
      row.innerHTML = `<span style="width:14px"></span><span>📄</span>
        <span style="flex:1">${escapeHtml(en.name)}</span>
        ${en.size != null ? `<small style="color:var(--text-dim)">${Math.round(en.size/1024)} KB</small>` : ""}`;
      row.onclick = () => fsRead(joinPath(r.data.path, en.name));
      frag.appendChild(row);
    }
  }
  container.innerHTML = "";
  container.appendChild(frag);
  if (!entries.length)
    container.innerHTML = '<small style="color:var(--text-dim)">Boş klasör</small>';
}

// ---------- dosya sekmeleri ----------
const openFiles = new Map();   // path -> {media?, content?, dirty, size}
let activeFile = null;

const fsBaseName = p => p.split(/[\\/]/).pop();

function renderFsTabs() {
  const bar = $("#fs-tabs");
  if (!bar) return;
  bar.innerHTML = "";
  for (const [path, st] of openFiles) {
    const t = document.createElement("div");
    t.className = "fs-tab" + (path === activeFile ? " active" : "");
    t.innerHTML = `<span>${st.media ? "🖼" : "📄"} ${escapeHtml(fsBaseName(path))}${st.dirty ? " ●" : ""}</span><span class="x">×</span>`;
    t.onclick = ev => {
      if (ev.target.classList.contains("x")) fsCloseTab(path);
      else fsShowTab(path);
    };
    bar.appendChild(t);
  }
}

async function fsShowTab(path) {
  const st = openFiles.get(path);
  if (!st) { await fsRead(path); return; }
  activeFile = path;
  renderFsTabs();
  renderFsEditor(path, st);
}

async function fsCloseTab(path) {
  const st = openFiles.get(path);
  if (st && st.dirty &&
      !await uiConfirm("Kaydedilmemiş değişiklikler var — sekme kapatılsın mı?")) return;
  openFiles.delete(path);
  if (activeFile === path)
    activeFile = openFiles.keys().next().value || null;
  renderFsTabs();
  const box = $("#fs-preview");
  if (activeFile) fsShowTab(activeFile);
  else if (box) box.innerHTML = "";
}

async function fsRead(path) {
  if (openFiles.has(path)) { await fsShowTab(path); return; }
  const r = await api("/api/fs/read?path=" + encodeURIComponent(path));
  if (!r.ok) {
    $("#fs-preview").innerHTML =
      `<div class="warn-box">${escapeHtml(r.data?.error || "Okunamadı")}</div>`;
    return;
  }
  const mediaExt = /\.(png|jpe?g|gif|webp|bmp|svg|pdf|mp4|webm|mp3|wav)$/i.test(path);
  const st = mediaExt
    ? {media: true, size: r.data.size}
    : {media: false, content: r.data.content || "", dirty: false,
       size: r.data.size};
  openFiles.set(path, st);
  activeFile = path;
  renderFsTabs();
  renderFsEditor(path, st);
}

function renderFsEditor(path, st) {
  const box = $("#fs-preview");
  if (st.media) {
    const url = "/api/fs/file?path=" + encodeURIComponent(path);
    const kind = path.split(".").pop().toLowerCase();
    let view = "";
    if (["png","jpg","jpeg","gif","webp","bmp","svg"].includes(kind))
      view = `<img src="${url}" style="max-width:100%;border-radius:8px;display:block;margin:8px auto">`;
    else if (kind === "pdf")
      view = `<iframe src="${url}" style="width:100%;height:50vh;border:1px solid var(--border);border-radius:8px"></iframe>`;
    else if (["mp4","webm"].includes(kind))
      view = `<video src="${url}" controls style="max-width:100%"></video>`;
    else if (["mp3","wav"].includes(kind))
      view = `<audio src="${url}" controls style="width:100%"></audio>`;
    box.innerHTML = `<div class="fs-preview">
      <div class="kv"><span>${path}</span><b>${st.size} B</b></div>${view}
      <div class="fs-actions">
        <a href="${url}" target="_blank" style="font-size:12px">↗ Yeni sekmede aç</a>
      </div></div>`;
    return;
  }
  box.innerHTML = `
    <div class="fs-preview">
      <div class="kv"><span>${path}</span><b>${st.size} B</b></div>
      <textarea id="fs-editor">${(st.content || "").replace(/</g, "&lt;")}</textarea>
      <div class="fs-actions">
        <button id="fs-save" class="primary" style="font-size:12px">Kaydet</button>
        <button id="fs-reload" style="font-size:12px">Yenile</button>
        <span id="fs-dirty">${st.dirty ? "● kaydedilmedi" : ""}</span>
      </div>
    </div>`;
  $("#fs-editor").addEventListener("input", () => {
    st.dirty = true;
    st.content = $("#fs-editor").value;
    $("#fs-dirty").textContent = "● kaydedilmedi";
    renderFsTabs();
  });
  $("#fs-save").onclick = async () => {
    const content = $("#fs-editor").value;
    let wr = await api("/api/fs/write", {
      method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify({path, content}),
    });
    if (wr.data?.pending_approval) {
      if (await uiConfirm("Onay gerekiyor:\n" + (wr.data.reason || "") +
                  "\n\nYine de yazılsın mı?")) {
        wr = await api("/api/fs/write", {
          method: "POST", headers: {"Content-Type": "application/json"},
          body: JSON.stringify({path, content, approved: true}),
        });
      }
    }
    if (wr.ok) {
      st.dirty = false; st.content = content;
      $("#fs-dirty").textContent = "";
      renderFsTabs();
    }
    alert(wr.ok ? "Kaydedildi ✓" : "Hata: " + (wr.data?.error || wr.decision?.reason));
  };
  $("#fs-reload").onclick = async () => {
    if (st.dirty && !await uiConfirm("Kaydedilmemiş değişiklikler var — yenilensin mi?"))
      return;
    const r = await api("/api/fs/read?path=" + encodeURIComponent(path));
    if (r.ok && r.data.content !== undefined) {
      st.content = r.data.content; st.dirty = false;
      renderFsEditor(path, st);
      renderFsTabs();
    }
  };
}

function renderDosyalar() {
  const p = $("#panel");
  p.innerHTML = `
    <div class="panel-section"><h3>Dosya Gezgini</h3>
      <div class="fs-path">
        <input id="fs-path-input" value="${fsPath}">
        <button id="fs-go" style="padding:6px 12px; font-size:12px">Git</button>
        <button id="fs-newfile" style="padding:6px 10px; font-size:12px" title="Yeni dosya">＋ Dosya</button>
        <button id="fs-newdir" style="padding:6px 10px; font-size:12px" title="Yeni klasör">＋ Klasör</button>
      </div>
      <div id="fs-tree" style="max-height:50vh;overflow-y:auto"></div>
      <div id="fs-tabs"></div>
      <div id="fs-preview"></div>
    </div>`;
  $("#fs-go").onclick = () => {
    fsPath = $("#fs-path-input").value.trim() || fsPath;
    fsTree(fsPath, 0, $("#fs-tree"));
  };
  $("#fs-path-input").onkeydown = e => {
    if (e.key === "Enter") $("#fs-go").click();
  };
  fsTree(fsPath, 0, $("#fs-tree"));
  // yeni dosya / klasör (politika onaylı)
  $("#fs-newfile").onclick = async () => {
    const name = prompt("Dosya adı:", "yeni.txt");
    if (!name || !name.trim()) return;
    const path = joinPath(fsPath, name.trim());
    let wr = await api("/api/fs/write", {
      method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify({path, content: ""})});
    if (wr.data?.pending_approval) {
      if (await uiConfirm("Onay gerekiyor:\n" + (wr.data.reason || "") +
                  "\n\nYine de yazılsın mı?")) {
        // S30 — onay kararı sunucuda üretilir; jetonu iletmeden
        // `approved:true` göndermek artık kapıyı açmıyor.
        const tok = await apiApprovalToken(
          {tool: "write_file", path, content: ""});
        wr = await api("/api/fs/write", {
          method: "POST", headers: {"Content-Type": "application/json"},
          body: JSON.stringify({path, content: "", approved: true,
                                approval_token: tok})});
      }
    }
    toast(wr.ok ? `✓ ${escapeHtml(name.trim())}` :
      "❌ " + escapeHtml(wr.data?.error || wr.decision?.reason || "hata"));
    fsTree(fsPath, 0, $("#fs-tree"));
  };
  $("#fs-newdir").onclick = async () => {
    const name = prompt("Klasör adı:");
    if (!name || !name.trim()) return;
    const path = joinPath(fsPath, name.trim());
    const payload = {tool: "run_command", command: `mkdir "${path}"`};
    const call = (approved, approval_token) => api("/api/tools/call", {
      method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify({...payload, approved, approval_token})});
    let r = await call(false);
    const d = r.data || r;
    if (d?.pending_approval) {
      if (await uiConfirm("Onay gerekiyor:\n" + (d.reason || "") +
                  "\n\nYine de yapılsın mı?")) {
        r = await call(true, await apiApprovalToken(payload));
      }
    }
    const rd = r.data || r;
    toast(rd?.ok === false ? "❌ " + escapeHtml(rd.error || "hata")
                           : `📁 ${escapeHtml(name.trim())}`);
    fsTree(fsPath, 0, $("#fs-tree"));
  };
}

// ---------- günlük paneli ----------
async function archOpen(cid) {
  await openConversation(cid);
  closePanel();
}

// ---------- karantina paneli ----------
async function renderKarantina() {
  if (activeSec !== "karantina") return;   // geç kalan render paneli ezmesin
  const p = $("#panel");
  const g = panelStart();
  p.innerHTML = '<div class="panel-section">Yükleniyor…</div>';
  try {
    const d = await api("/api/quarantine");
    if (!panelAlive(g)) return;
    const items = d.items || [];
    const rows = items.map(r => {
      const badge = {pending: "⏳ bekliyor", approved: "✓ onaylı",
                     rejected: "✕ reddedildi"}[r.verdict] || r.verdict;
      const findings = (r.findings || []).map(f =>
        `<div style="color:var(--warn,#e0a050);font-size:11px">⚠ ${escapeHtml(f)}</div>`).join("");
      const actions = r.verdict === "pending"
        ? `<div style="display:flex;gap:6px;margin-top:6px">
             <button class="primary" style="padding:3px 10px;font-size:12px"
               onclick="karar('${r.id}',true)">Onayla</button>
             <button style="padding:3px 10px;font-size:12px"
               onclick="karar('${r.id}',false)">Reddet</button></div>` : "";
      const delBtn = r.verdict !== "pending"
        ? `<button title="Kaydı sil" style="background:none;border:none;color:var(--text-dim);cursor:pointer;font-size:12px"
             onclick="karantinaSil('${r.id}')">🗑</button>` : "";
      const hist = (r.history || []).map(h =>
        `<small style="color:var(--text-dim)">· ${new Date(h.ts*1000)
          .toLocaleString("tr-TR", {day:"2-digit",month:"2-digit",
            hour:"2-digit",minute:"2-digit"})} ${h.event}${h.findings != null ? " (" + h.findings + " bulgu)" : ""}</small>`).join("<br>");
      return `<div class="proj-item" style="flex-direction:column;align-items:stretch;gap:4px">
        <div style="display:flex;justify-content:space-between;align-items:flex-start">
          <div style="flex:1">
            <b style="font-size:12.5px">${escapeHtml(r.name)}</b>
            <button title="İçeriği önizle" style="background:none;border:1px solid var(--border);border-radius:4px;padding:0 6px;margin-left:6px;cursor:pointer;font-size:11px"
              onclick="karantinaOnizle('${r.id}',this)">👁</button>${delBtn}
          </div>
          <small>${badge}</small></div>
        <small style="color:var(--text-dim)">${r.bytes ? Math.round(r.bytes/1024)+" KB" : ""}
          ${r.origin ? "· " + escapeHtml(r.origin) : ""}</small>
        <div class="quar-preview" data-qid="${r.id}" style="display:none;margin-top:4px"></div>
        ${findings}${actions}${hist ? `<div style="margin-top:2px">${hist}</div>` : ""}</div>`;
    }).join("");
    const decidedCount = items.filter(r => r.verdict !== "pending").length;
    p.innerHTML = `<div class="panel-section"><h3>Karantina — Kod Onayları</h3>
      <div id="quar-drop" style="border:1px dashed var(--border);border-radius:8px;
        padding:10px;text-align:center;color:var(--text-dim);font-size:12px;
        cursor:pointer;margin-bottom:10px">📥 Kod dosyası sürükle-bırak veya tıkla</div>
      <input type="file" id="quar-file" multiple style="display:none">
      ${decidedCount ? `<div style="margin-bottom:8px"><button id="quar-purge" style="font-size:11.5px">🧹 Kararı verilmiş ${decidedCount} kaydı temizle</button></div>` : ""}
      <small style="color:var(--text-dim);display:block;margin-bottom:8px">
      Üçüncü taraf/indirilen kodlar burada taranır; onaylanmadan çalıştırılmaz.
      👁 ile onaylamadan önce içeriği görebilirsin.</small>
      <div>${rows || '<small style="color:var(--text-dim)">Karantinada kayıt yok</small>'}</div></div>`;
    const qp = $("#quar-purge");
    if (qp) qp.onclick = async () => {
      if (!await uiConfirm(`${decidedCount} karar verilmiş kayıt silinsin mi? (bekleyenler korunur)`, {danger:true})) return;
      const r = await api("/api/quarantine/purge", {method: "POST",
        headers: {"Content-Type": "application/json"}, body: "{}"});
      toast(r.ok ? `🧹 ${r.removed} kayıt temizlendi` : "Temizleme hatası");
      renderKarantina();
    };
    // sürükle-bırak + dosya seçici → karantina yükleme
    const dz = $("#quar-drop");
    const quarUpload = async f => {
      const fd = new FormData(); fd.append("file", f);
      const r = await fetch("/api/quarantine/upload", {method: "POST", body: fd});
      const j = await r.json();
      if (!j.ok && !j.record) toast("❌ Karantina yüklenemedi: " + escapeHtml(j.detail || "hata"));
      renderKarantina();
    };
    dz.onclick = () => $("#quar-file").click();
    $("#quar-file").onchange = e => {
      [...e.target.files].forEach(quarUpload); e.target.value = "";
    };
    ["dragenter", "dragover"].forEach(ev => dz.addEventListener(ev, e => {
      e.preventDefault(); dz.style.borderColor = "var(--accent)";
    }));
    ["dragleave", "drop"].forEach(ev => dz.addEventListener(ev, e => {
      e.preventDefault(); dz.style.borderColor = "var(--border)";
    }));
    dz.addEventListener("drop", e => {
      [...(e.dataTransfer?.files || [])].forEach(quarUpload);
    });
    // klavye kısayolları: A = ilk bekleyeni onayla, R = reddet (onaylı)
    window._quarPending = items.filter(r => r.verdict === "pending")
      .map(r => r.id);
    if (!window._quarKeyBound) {
      window._quarKeyBound = true;
      document.addEventListener("keydown", async e => {
        if (activeSec !== "karantina") return;
        if (/INPUT|TEXTAREA|SELECT/.test(document.activeElement?.tagName || "")) return;
        const id = (window._quarPending || [])[0];
        if (!id) return;
        if (e.key === "a" || e.key === "A") { e.preventDefault(); karar(id, true); }
        else if (e.key === "r" || e.key === "R") {
          e.preventDefault();
          if (await uiConfirm("İlk bekleyen kaydı reddet? (dosya silinir)", {danger:true}))
            karar(id, false);
        }
      });
    }
  } catch (e) { if (panelAlive(g)) p.innerHTML = "Karantina alınamadı: " + escapeHtml(String(e)); }
}

// karantina dosya önizlemesi — ilk tıkta içerik çekilir, sonraki tıklar aç/kapat
window.karantinaOnizle = async (qid, btn) => {
  const box = document.querySelector(`.quar-preview[data-qid="${qid}"]`);
  if (!box) return;
  if (box.dataset.loaded) {
    box.style.display = box.style.display === "none" ? "" : "none";
    return;
  }
  box.dataset.loaded = "1";
  box.innerHTML = '<small style="color:var(--text-dim)">Yükleniyor…</small>';
  box.style.display = "";
  try {
    const d = await api(`/api/quarantine/${qid}/content`);
    if (d.binary) {
      box.innerHTML = `<small style="color:var(--text-dim)">İkili dosya — önizleme yok (${d.bytes ? Math.round(d.bytes/1024)+" KB" : ""})</small>`;
      return;
    }
    box.innerHTML = `<pre style="background:var(--bg-2,#14161c);border:1px solid var(--border);border-radius:6px;padding:8px;font-size:11px;max-height:220px;overflow:auto;white-space:pre-wrap;word-break:break-all;margin:0">${escapeHtml(d.text || "")}${d.truncated ? "\n… (kısaltıldı)" : ""}</pre>`;
  } catch (e) {
    box.innerHTML = `<small style="color:var(--warn,#e0a050)">Önizleme alınamadı: ${escapeHtml(String(e))}</small>`;
  }
};

window.karantinaSil = async qid => {
  if (!await uiConfirm("Karantina kaydı ve dosyası silinsin mi?", {danger: true})) return;
  const r = await api(`/api/quarantine/${qid}`, {method: "DELETE"});
  if (r.ok) { toast("🗑 Karantina kaydı silindi"); renderKarantina(); }
  else toast("Silinemedi: " + escapeHtml(JSON.stringify(r.detail || r)));
};
// ---------- yetenekler (capabilities) ----------
