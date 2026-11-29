// Marjio web arayuzu — index.html'den bolunen modul.
// Klasik script: ust seviye let/const/fonksiyonlar dosyalar
// arasinda global kapsamda paylasilir; yukleme sirasi onemli.

async function renderMedya() {
  if (activeSec !== "medya") return;   // geç kalan render paneli ezmesin
  const p = $("#panel");
  const g = panelStart();
  p.innerHTML = '<div class="panel-section">Yükleniyor…</div>';
  try {
    const [m, jobsRes, tqRes, outsRes, histRes] = await Promise.all([
      api("/api/media/status"),
      api("/api/media/jobs"),
      api("/api/tasks"),
      api("/api/media/outputs?limit=200"),
      api("/api/media/history?limit=8"),
    ]);
    const jobs = jobsRes.jobs || {};
    const fmtDur = s => s == null ? "" :
      s < 60 ? Math.round(s) + "sn" :
      s < 3600 ? Math.floor(s / 60) + "dk " + Math.round(s % 60) + "sn" :
      Math.floor(s / 3600) + "sa " + Math.floor(s % 3600 / 60) + "dk";
    const now = Date.now() / 1000;
    const jobRows = Object.values(jobs).slice(-5).reverse().map(j => {
      const jid = String(j.id || "");
      const jkind = j.kind === "image" ? "🖼" : "🎬";
      const jlabel = j.kind === "image" ? "görsel" : "video";
      const dur = j.finished_at ? fmtDur(j.finished_at - j.started_at)
              : j.started_at ? fmtDur(now - j.started_at) : "";
      const outDir = (j.out || "").replace(/[\\/][^\\/]*$/, "");
      const jerr = (j.status === "error" || j.status === "cancelled") &&
        j.result && j.result.error
        ? ` <small style="color:var(--err,#e06c75)">${escapeHtml(
            String(j.result.error).slice(0, 60))}</small>` : "";
      return `<div class="kv"><span>${jkind} ${escapeHtml(
        (j.prompt || jid || "").slice(0, 40))}</span>
       <b>${escapeHtml(String(j.status || ""))}${dur ? " · " + dur : ""}${jerr}
         ${outDir ? ` <button style="padding:1px 8px;font-size:11px" title="Klasörü aç" data-fsdir="${escapeHtml(outDir)}">📂</button>` : ""}
         ${j.status === "running" || j.status === "queued"
           ? ` <button style="padding:1px 8px;font-size:11px" data-jobcancel="${escapeHtml(jid)}" data-jlabel="${jlabel}">iptal</button>` : ""}</b></div>`;
    }).join("") || '<div style="text-align:center;color:var(--text-dim);padding:14px 0">🎬<br><small>İş yok</small></div>';
    // son promptlar — tıklayınca composer'a kind-uygun komut olarak
    // düşer ("video oluştur …" / "görsel çiz …")
    const recentPrompts = [...new Map(Object.values(jobs)
      .filter(j => j.prompt)
      .map(j => [j.prompt + "|" + (j.kind || "video"),
                 {prompt: j.prompt, kind: j.kind || "video"}]))
      .values()].slice(0, 5);
    const promptChips = recentPrompts.map((pr, i) =>
      `<button class="pal-item media-prompt" data-pi="${i}" style="display:inline-block;margin:2px 4px 2px 0;padding:2px 10px;font-size:11px"
        title="${escapeHtml(pr.prompt.slice(0, 120))}">${pr.kind === "image" ? "🖼" : "🎬"} ${escapeHtml(pr.prompt.slice(0, 34))}${pr.prompt.length > 34 ? "…" : ""}</button>`).join("");
    _mediaPromptMap = recentPrompts;
    // Kalıcı kuyruk — restart'a dayanıklı işler
    const tq = tqRes.items || [];
    const live = tq.filter(t => ["queued","running","interrupted"].includes(t.status));
    const tqRows = live.slice(0,8).map(t =>
      `<div class="kv"><span>${escapeHtml(t.kind)} · ${escapeHtml(t.id)}</span>
       <b>${escapeHtml(t.status)}${t.status === "queued" ?
         ` <button style="padding:1px 8px;font-size:11px" data-tcancel="${escapeHtml(t.id)}">iptal</button>` : ""}</b></div>`).join("")
      || '<small style="color:var(--text-dim)">Kuyruk boş</small>';
    // Üretim hafızası — son başarılı işin parametre/süre notu
    const hist = (histRes.items || []).filter(h => h.ok).slice(0, 3);
    const histNote = hist.length ? hist.map(h => {
      const p = h.params || {};
      const bits = [];
      if (p.steps != null) bits.push(`steps=${p.steps}`);
      if (p.frames != null) bits.push(`${p.frames} kare`);
      if (p.width && p.height) bits.push(`${p.width}×${p.height}`);
      if (h.duration_s != null)
        bits.push(`~${h.duration_s < 60 ? Math.round(h.duration_s) + "sn"
          : Math.floor(h.duration_s / 60) + "dk"}`);
      return `<div class="kv"><span>${h.kind === "image" ? "🖼" : "🎬"} ` +
        `${escapeHtml((h.prompt || "").slice(0, 36))}</span>` +
        `<b>${escapeHtml(bits.join(" · ") || "—")}</b></div>`;
    }).join("") : "";
    // Fizibilite — boş VRAM'e göre video/görsel sığar mı
    const lim = m.limits || {};
    const vf = m.vram_free_mb;
    const fitRow = vf != null ? (() => {
      const okV = lim.video_mb ? vf >= lim.video_mb : null;
      const okI = lim.image_mb ? vf >= lim.image_mb : null;
      const cell = (ok, need, name) => ok == null ? "" :
        `<span style="color:${ok ? "var(--ok,#3fb950)" : "var(--danger,#e06c75)"}">` +
        `${ok ? "✓" : "✗"} ${name} (~${Math.round(need / 1024 * 10) / 10}GB)</span>`;
      return `<div class="kv"><span>Boş VRAM</span><b>${(vf / 1024).toFixed(1)} GB — ` +
        `${cell(okV, lim.video_mb, "video")} ${cell(okI, lim.image_mb, "görsel")}</b></div>`;
    })() : "";
    // Üretilen medya çıktıları — galeri (filtre + lightbox)
    const outs = outsRes.items || [];
    _mediaOuts = outs;
    if (!panelAlive(g)) return;
    p.innerHTML = `
      <div class="panel-section"><h3>Medya Hazırlığı</h3>
        <div class="kv"><span>STT (whisper)</span><b>${m.stt?.ready ? "✓ hazır" : "—"}</b></div>
        <div class="kv"><span>STT modeli</span>
          <b><select id="stt-model" style="font-size:12px">
            ${(() => {
              const cur = localStorage.getItem("jc_stt_model");
              const known = new Set([...(m.stt?.models || []), "large-v3"]);
              // listede olmayan kayıtlı değer — seçili görünsün diye fallback
              const extra = cur && !known.has(cur)
                ? `<option value="${escapeHtml(cur)}" selected>${escapeHtml(cur)} (kayıtlı)</option>` : "";
              return extra +
                (m.stt?.models || []).map(x => `<option value="${escapeHtml(x)}" ${x === cur ? "selected" : ""}>${escapeHtml(x)}</option>`).join("") +
                `<option value="large-v3" ${cur === "large-v3" ? "selected" : ""}>large-v3 ★ kalite</option>`;
            })()}
          </select></b></div>
        <div class="kv"><span>TTS (piper)</span><b>${m.tts?.ready ? "✓ hazır" : "—"}</b></div>
        <div class="kv"><span>Video (wan)</span><b>${m.video?.ready ? "✓ hazır" : "iniyor"}</b></div>
        <div class="kv"><span>Görsel (z-image)</span><b>${m.image?.ready ? "✓ hazır" : "—"}${
          m.image?.engine === "comfyui"
            ? (m.image.reachable ? " · comfyui ✓" : " · <span style='color:var(--danger)'>comfyui kapalı</span>") : ""
        }${m.image?.engine === "comfyui" && m.image?.reachable ?
          ` <button id="comfy-free" style="padding:1px 8px;font-size:10.5px"
             title="ComfyUI'deki yüklü modelleri ve VRAM'i boşalt">VRAM boşalt</button>` : ""
        }${m.image?.engine === "comfyui" && !m.image?.reachable &&
             m.image?.ready ?
          ` <button id="comfy-start" style="padding:1px 8px;font-size:10.5px"
             title="ComfyUI'yi başlat">▶ başlat</button>` : ""
        }</b></div>
        ${fitRow}
      </div>
      <div class="panel-section"><h3>Video işleri</h3>${jobRows}
        ${histNote ? `<div style="margin-top:4px">${histNote}</div>` : ""}
        ${promptChips ? `<div style="margin-top:6px">${promptChips}</div>` : ""}</div>
      <div class="panel-section"><h3>Çıktılar</h3>
        <div class="mg-filters" id="mg-filters"></div>
        <div class="mg-grid" id="media-grid"></div></div>
      <div class="panel-section"><h3>Kalıcı kuyruk</h3>${tqRows}
        <small style="color:var(--text-dim);display:block;margin-top:6px">
        Restart'ta 'interrupted' işler otomatik yeniden başlar.</small></div>
      <div class="readonly-note">Komutlar: <code>/konus</code>, <code>/dinle</code>,
        <code>/video</code>, <code>/resim</code> — ya da doğal dil:
        "seslendir …", "video oluştur …", "görsel çiz …"</div>`;
    const sm = $("#stt-model");
    if (sm) sm.onchange = () =>
      localStorage.setItem("jc_stt_model", sm.value);
    // data-attr butonları — escapeHtml zaten attribute-context'te
    // güvenli; JS-string onclick hack'ine gerek yok
    p.querySelectorAll("[data-fsdir]").forEach(b => b.onclick = () =>
      fsOpen(b.dataset.fsdir));
    p.querySelectorAll("[data-jobcancel]").forEach(b => b.onclick = () =>
      mediaJobCancel(b.dataset.jobcancel));
    p.querySelectorAll(".media-prompt").forEach(b => b.onclick = () => {
      const pr = _mediaPromptMap[+b.dataset.pi];
      if (pr && pr.prompt != null) {
        const verb = pr.kind === "image" ? "görsel çiz " : "video oluştur ";
        $("#input").value = verb + pr.prompt.slice(0, 300);
        $("#input").focus();
      }
    });
    p.querySelectorAll("[data-tcancel]").forEach(b => b.onclick = () =>
      taskCancel(b.dataset.tcancel));
    const cf = $("#comfy-free");
    if (cf) cf.onclick = async () => {
      cf.disabled = true; cf.textContent = "boşaltılıyor…";
      try {
        const r = await api("/api/media/comfy-free", {method: "POST"});
        const err = apiErr(r);
        toast(err ? "VRAM boşaltılamadı: " + err : "✅ ComfyUI VRAM boşaltıldı");
      } catch (e) { toast("VRAM boşaltma hatası: " + e); }
      cf.disabled = false; cf.textContent = "VRAM boşalt";
    };
    const cs = $("#comfy-start");
    if (cs) cs.onclick = async () => {
      cs.disabled = true; cs.textContent = "başlatılıyor…";
      try {
        const r = await api("/api/media/comfy-start", {method: "POST"});
        const err = apiErr(r);
        toast(err ? "Başlatılamadı: " + err : "✅ ComfyUI hazır");
      } catch (e) { toast("Başlatma hatası: " + e); }
      cs.disabled = false; cs.textContent = "▶ başlat";
    };
    renderMediaGallery();
  } catch (e) { if (panelAlive(g)) p.innerHTML = "Medya durumu alınamadı: " + e; }
}

// ---- medya galerisi: tür filtresi + lightbox ----
let _mediaPromptMap = [];
const _MG_IMG = new Set(["png", "jpg", "jpeg", "webp", "gif", "bmp"]);
const _MG_VID = new Set(["mp4", "webm", "mov", "mkv", "avi", "m4v"]);
const _MG_AUD = new Set(["mp3", "wav", "ogg", "flac", "m4a", "aac"]);
let _mediaOuts = [];
let _mediaFilter = localStorage.getItem("jc_mg_filter") || "all";
let _mediaShown = 6;   // M2: 3×2 ilk görünüm

function mediaKind(k) {
  return _MG_IMG.has(k) ? "img" : _MG_VID.has(k) ? "vid"
       : _MG_AUD.has(k) ? "aud" : "file";
}
const _MG_LABEL = {all: "Tümü", img: "🖼 Görsel", vid: "🎬 Video",
                   aud: "🔊 Ses", file: "📄 Diğer"};

function renderMediaGallery() {
  const f = $("#mg-filters"), g = $("#media-grid");
  if (!f || !g) return;
  const counts = {all: _mediaOuts.length};
  for (const o of _mediaOuts) {
    const c = mediaKind(o.kind);
    counts[c] = (counts[c] || 0) + 1;
  }
  f.innerHTML = Object.keys(_MG_LABEL)
    .filter(k => k === "all" || counts[k])
    .map(k => `<button class="mg-chip${_mediaFilter === k ? " on" : ""}"
      data-f="${k}">${_MG_LABEL[k]} (${counts[k] || 0})</button>`).join("");
  f.querySelectorAll(".mg-chip").forEach(b => b.onclick = () => {
    _mediaFilter = b.dataset.f;
    _mediaShown = 6;
    localStorage.setItem("jc_mg_filter", _mediaFilter);
    renderMediaGallery();
  });
  const items = _mediaOuts.filter(o =>
    _mediaFilter === "all" || mediaKind(o.kind) === _mediaFilter);
  const shown = items.slice(0, _mediaShown);
  g.innerHTML = shown.map(o => {
    const cat = mediaKind(o.kind);
    const thumb = cat === "img"
      ? `<img src="${fileUrl(o.path)}" loading="lazy" alt="">`
      : cat === "vid" && o.thumb
        ? `<img src="${fileUrl(o.thumb)}" loading="lazy" alt="">`
        : `<span class="mg-ico">${cat === "vid" ? "🎬" : cat === "aud" ? "🔊" : "📄"}</span>`;
    const when = new Date(o.mtime * 1000).toLocaleDateString("tr-TR");
    return `<div class="mg-tile" data-path="${escapeHtml(o.path)}"
      data-kind="${o.kind}" title="${escapeHtml(o.name)}">
      ${thumb}<span class="mg-kind">${o.kind}</span>
      <span class="mg-meta">${escapeHtml(o.name)} · ${when}</span></div>`;
  }).join("") ||
    '<small style="color:var(--text-dim);grid-column:1/-1;text-align:center;padding:16px 0">Çıktı yok</small>';
  if (items.length > shown.length) {
    const more = document.createElement("button");
    more.className = "mg-more";
    more.textContent = `Daha fazla göster (${items.length - shown.length})`;
    more.onclick = () => { _mediaShown += 6; renderMediaGallery(); };
    g.appendChild(more);
  }
  g.querySelectorAll(".mg-tile").forEach(t => t.onclick = () => {
    const o = _mediaOuts.find(x => x.path === t.dataset.path);
    if (o) mediaLightbox(o);
  });
}

function mediaLightbox(o) {
  let lb = $("#media-lb");
  if (!lb) {
    lb = document.createElement("div");
    lb.id = "media-lb";
    lb.innerHTML = `<button class="lb-x" title="Kapat">✕</button>
      <div class="lb-stage"></div><div class="lb-cap"></div>`;
    document.body.appendChild(lb);
    lb.querySelector(".lb-x").onclick = () => lb.classList.remove("open");
    lb.addEventListener("click", e => { if (e.target === lb) lb.classList.remove("open"); });
    document.addEventListener("keydown", e => {
      if (e.key === "Escape") lb.classList.remove("open");
    });
  }
  const stage = lb.querySelector(".lb-stage");
  const cat = mediaKind(o.kind);
  stage.innerHTML = "";
  if (cat === "img") {
    const im = document.createElement("img");
    im.src = fileUrl(o.path);
    stage.appendChild(im);
  } else if (cat === "vid") {
    const v = document.createElement("video");
    v.controls = true; v.autoplay = true; v.src = fileUrl(o.path);
    stage.appendChild(v);
  } else if (cat === "aud") {
    const au = document.createElement("audio");
    au.controls = true; au.autoplay = true; au.src = fileUrl(o.path);
    stage.appendChild(au);
  } else {
    const a = document.createElement("a");
    a.href = fileUrl(o.path); a.target = "_blank"; a.textContent = "İndir ↗";
    stage.appendChild(a);
  }
  const size = o.size > 1048576 ? (o.size / 1048576).toFixed(1) + " MB"
             : Math.round(o.size / 1024) + " KB";
  const when = new Date(o.mtime * 1000).toLocaleString("tr-TR");
  lb.querySelector(".lb-cap").innerHTML = "";
  const capText = document.createElement("span");
  capText.textContent =
    `${o.name} · ${size} · ${when} · ${o.path}`;
  lb.querySelector(".lb-cap").appendChild(capText);
  const dir = String(o.path).replace(/[\\/][^\\/]*$/, "");
  if (dir) {
    const fb = document.createElement("button");
    fb.textContent = "📂 Klasörü aç";
    fb.style.cssText = "margin-left:8px;font-size:10.5px;padding:1px 8px";
    fb.onclick = () => fsOpen(dir);
    lb.querySelector(".lb-cap").appendChild(fb);
  }
  lb.classList.add("open");
}

async function taskCancel(tid) {
  await api(`/api/tasks/${tid}/cancel`, {method: "POST"});
  renderMedya();
}

async function mediaJobCancel(jid) {
  await api(`/api/media/jobs/${jid}/cancel`, {method: "POST"});
  renderMedya();
}

let knownJobs = {};
async function pollJobs() {
  try {
    const j = await api("/api/media/jobs");
    const jobs = j.jobs || {};
    const osNotify = appSettings?.ui?.os_notifications;
    const osOk = osNotify && "Notification" in window && Notification.permission === "granted";
    for (const [id, job] of Object.entries(jobs)) {
      const prev = knownJobs[id];
      if (["running", "queued"].includes(prev) &&
          ["done", "error", "cancelled"].includes(job.status)) {
        const kindIcon = job.kind === "image" ? "🖼" : "🎬";
        const kindLabel = job.kind === "image" ? "görsel" : "video";
        const jstate = job.status === "done" ? "hazır"
          : job.status === "cancelled" ? "iptal edildi" : "hata";
        if (appSettings?.ui?.notifications !== false)
          toast(`<b>${kindIcon} ${kindLabel} ${jstate}</b><br>
            <small>${(job.prompt || "").slice(0, 90)}</small>`);
        if (osOk) {
          new Notification(`Marjio — ${kindLabel} ${jstate}`,
            {body: (job.prompt || "").slice(0, 80)});
        }
      }
    }
    knownJobs = Object.fromEntries(Object.entries(jobs).map(([k, v]) => [k, v.status]));
    const running = Object.values(jobs).filter(j => j.status === "running").length;
    const queued = Object.values(jobs).filter(j => j.status === "queued").length;
    $("#sb-jobs").textContent = (running || queued)
      ? `işler: ${running} çalışıyor${queued ? ", " + queued + " sırada" : ""}` : "";
  } catch (e) {}
}

function videoJobCard(jobId) {
  const card = document.createElement("div");
  card.className = "job-card";
  card.innerHTML = `<div>🎬 Video üretiliyor… <span class="jp">başlatılıyor</span></div>` +
    `<div class="bar"><i></i></div>`;
  const bar = card.querySelector(".bar i");
  let ticks = 0;
  const poll = setInterval(async () => {
    // kart DOM'dan düştüyse veya ~20dk geçtiyse interval'i bırak —
    // sonsuz API poll'u ve closure sızıntısı olmasın
    if (!card.isConnected || ++ticks > 300) { clearInterval(poll); return; }
    try {
      const j = await api("/api/media/video/" + jobId);
      const pct = j.total ? Math.round(100 * (j.step || 0) / j.total) : null;
      card.querySelector(".jp").textContent =
        j.status === "done" ? "✓ tamamlandı" :
        j.status === "error" ? "✗ " + (j.result?.error || "hata") :
        pct != null ? `adım ${j.step}/${j.total} (%${pct})` : "çalışıyor…";
      bar.style.width = (pct || (j.status === "done" ? 100 : 0)) + "%";
      if (j.status === "done" || j.status === "error") {
        clearInterval(poll);
        if (j.status === "done" && j.result?.path) {
          if (j.kind === "image") {
            const im = document.createElement("img");
            im.src = fileUrl(j.result.path);
            im.style.cssText = "max-width:100%;border-radius:8px;display:block;margin-top:6px";
            card.appendChild(im);
          } else {
            const v = document.createElement("video");
            v.controls = true; v.src = fileUrl(j.result.path);
            card.appendChild(v);
          }
        }
      }
    } catch (e) {}
  }, 4000);
  return card;
}

function openPreview(path) {
  const ov = $("#preview-ov");
  const url = "/api/preview?path=" + encodeURIComponent(path);
  $("#preview-frame").src = url;
  $("#preview-open").href = url;
  $("#preview-title").textContent = path;
  ov.classList.add("open");
}
function addArtifacts(msgEl, artifacts) {
  for (const a of artifacts || []) {
    const wrap = document.createElement("div");
    wrap.className = "artifact";
    if (a.type === "audio" && a.path) {
      const au = document.createElement("audio");
      au.controls = true; au.src = fileUrl(a.path);
      wrap.appendChild(au);
    } else if ((a.type === "video_job" || a.type === "image_job")
               && a.job_id) {
      wrap.appendChild(videoJobCard(a.job_id));
    } else if (a.type === "preview" && a.path) {
      const btn = document.createElement("button");
      btn.className = "preview-btn";
      btn.textContent = "🖥 Önizle: " + a.path.split(/[\\/]/).pop();
      btn.onclick = () => openPreview(a.path);
      wrap.appendChild(btn);
    }
    msgEl.appendChild(wrap);
  }
}

// markdown-lite: ``` bloklarını kopyalanabilir kod kutusuna çevirir
// uicard canlı veri kaynakları — spec.live alanına göre periyodik yenilenir
const _uicardSpecs = new Map();
let _uicardUid = 0;
const _liveCards = new Set();
let _liveTimer = null;
const LIVE_SRC = {
  gpu: async () => {
    const g = await api("/api/gpu");
    const mb = v => v == null ? "—" :
      (v >= 1024 ? (v / 1024).toFixed(1) + " GB" : v + " MB");
    return [["GPU Util", g.util != null ? g.util + "%" : "—"],
            ["Sıcaklık", g.temp_c != null ? g.temp_c + "°C" : "—"],
            ["VRAM", mb(g.mem_used) + " / " + mb(g.mem_total)],
            ["Güç", g.power_w != null ? g.power_w + "W" : "—"],
            ["Dış GPU yükü", (g.external_gpu || []).length + " proses"]];
  },
  status: async () => {
    const s = await api("/api/status");
    const r = s.resources || {};
    const mb = v => v == null ? "—" : Math.round(v / 1024) + " GB";
    return [["Model", s.active_model || "—"],
            ["Backend", (s.llm || {}).backend || "—"],
            ["Mod", s.mode || "—"],
            ["RAM boş", mb(r.ram_free_mb)],
            ["VRAM boş", mb(r.vram_free_mb)]];
  },
  pending: async () => {
    const p = await api("/api/pending");
    return [["Bekleyen onay", p.count ?? 0]];
  },
  telemetry: async () => {
    const t = await api("/api/telemetry");
    const ram = t.ram || {}, g = t.gpu || {}, llm = t.llm || {};
    return [["RAM doluluk", ram.used_pct != null ? ram.used_pct + "%" : "—"],
            ["RAM boş", ram.free_gb != null ? ram.free_gb + " GB" : "—"],
            ["VRAM", g.vram_used_mb != null && g.vram_total_mb != null
              ? Math.round(g.vram_used_mb / 1024 * 10) / 10 + " / " +
                Math.round(g.vram_total_mb / 1024) + " GB" : "—"],
            ["GPU", g.gpu_util_pct != null ? g.gpu_util_pct + "% · " +
              (g.gpu_temp_c ?? "?") + "°C" : "—"],
            ["Model sunucusu", llm.reachable ? "çalışıyor" : "kapalı"]];
  },
  tasks: async () => {
    const t = await api("/api/tasks");
    const items = t.items || [];
    const cnt = s => items.filter(i => i.status === s).length;
    const running = items.filter(i => i.status === "running")
      .map(i => i.kind || i.id).slice(0, 3).join(", ");
    return [["Sırada", cnt("queued")], ["Çalışıyor", cnt("running")],
            ["Biten", cnt("done")], ["Hata", cnt("failed")],
            ["Aktif işler", running || "—"]];
  },
  journal: async () => {
    const j = await api("/api/journal?limit=200");
    const es = (j.entries || []).slice(-5).reverse();
    if (!es.length) return [["Kayıt", "henüz yok"]];
    const fmt = ts => new Date(ts * 1000)
      .toLocaleTimeString("tr-TR", {hour: "2-digit", minute: "2-digit"});
    return es.map(e => [fmt(e.ts), (e.summary || e.kind || "").slice(0, 42)]);
  },
  media: async () => {
    const j = await api("/api/media/jobs");
    const jobs = Object.values(j.jobs || {});
    const act = jobs.filter(x => !["done", "failed", "error"].includes(
      (x.status || x.state || "").toLowerCase()));
    const last = jobs[jobs.length - 1];
    return [["Aktif iş", act.length],
            ["Son iş", last ? (last.status || last.state || "?") : "—"],
            ["Çıktı klasörü", j.out_dir || "—"]];
  },
};
async function updateLiveCards() {
  for (const c of [..._liveCards]) {
    if (!c.isConnected) { _liveCards.delete(c); continue; }
    const spec = _uicardSpecs.get(+c.dataset.uid);
    const fn = spec && LIVE_SRC[spec.live];
    const box = c.querySelector(".uc-live-rows");
    if (!fn || !box) continue;
    try {
      const rows = await fn();
      const E = s => String(s ?? "").replace(/[&<>"]/g,
        ch => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"}[ch]));
      box.innerHTML = rows.map(([k, v]) =>
        `<div class="uc-row"><span>${E(k)}</span><b>${E(v)}</b></div>`
      ).join("");
    } catch (e) { /* sessiz — sonraki tick tekrar dener */ }
  }
  if (!_liveCards.size && _liveTimer) {
    clearInterval(_liveTimer); _liveTimer = null;
  }
}
function registerLiveCards(root) {
  root.querySelectorAll?.(".uicard[data-live]").forEach(c =>
    _liveCards.add(c));
  if (_liveCards.size && !_liveTimer) {
    _liveTimer = setInterval(updateLiveCards, 5000);
    updateLiveCards();
  }
}

