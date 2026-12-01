// Marjio web arayuzu — index.html'den bolunen modul.
// Klasik script: ust seviye let/const/fonksiyonlar dosyalar
// arasinda global kapsamda paylasilir; yukleme sirasi onemli.

$$(".rail-btn[data-sec]").forEach(b =>
  b.onclick = () => openSection(b.dataset.sec));
$("#rail-collapse").onclick = () => {
  if ($("#panel").classList.contains("open")) { closePanel(); return; }
  // Boş panel açma — son görüntülenen bölümü geri getir.
  if (!openSection(_lastSec || "chat")) openSection("chat");
};
$("#ck-settings").onclick = () => openSection("ayarlar");
$("#files-btn")?.addEventListener("click", openFilePicker);

// Ürün profili gating — /api/profile'daki gizli bölümleri rail'den
// kaldır; openSection da reddeder (palet/klavye yolu dahil).
(async () => {
  try {
    const d = await api("/api/profile");
    for (const s of (d.sections_hidden || [])) {
      _profileHidden.add(s);
      const b = document.querySelector(`.rail-btn[data-sec="${s}"]`);
      if (b) b.style.display = "none";
    }
    if (d.profile && d.profile !== "pro")
      document.title = `Marjio · ${d.profile}`;
  } catch (_) { /* profil yoksa tam sürüm varsay */ }
})();

// ---------- sohbet oturumları ----------
$("#sources-x").onclick = () => $("#sources-panel").classList.remove("open");

$("#attach").onclick = () => $("#file-input").click();
$("#file-input").onchange = async e => {
  // Paralel yükleme — çoklu seçimde sırayla beklemek yavaştı.
  await Promise.all([...e.target.files].map(uploadImageFile));
  e.target.value = "";
};
// Ctrl+V — panodaki görseli ek olarak al; metin dosyası
// (kind=file) beyaz listedeyse içeriğini ekle. Düz metin
// yapıştırma varsayılan davranışına bırakılır.
$("#input").addEventListener("paste", e => {
  const items = [...(e.clipboardData?.items || [])];
  const img = items.find(i => i.kind === "file" &&
    i.type.startsWith("image/"));
  if (img) {
    e.preventDefault();
    const f = img.getAsFile();
    if (f) uploadImageFile(f);
    return;
  }
  const file = items.find(i => i.kind === "file");
  if (file) {
    const f = file.getAsFile();
    if (f && _FILE_EXT_OK(f.name)) {
      e.preventDefault();
      const rd = new FileReader();
      rd.onload = () => _pushTextFile(f.name, String(rd.result));
      rd.readAsText(f);
    }
  }
});
// sürükle-bırak: görseli chat alanına bırak
["dragenter", "dragover"].forEach(ev =>
  chatCol.addEventListener(ev, e => { e.preventDefault(); chatCol.classList.add("drop-hint"); }));
["dragleave", "drop"].forEach(ev =>
  chatCol.addEventListener(ev, e => { e.preventDefault(); chatCol.classList.remove("drop-hint"); }));
chatCol.addEventListener("drop", e => {
  const files = [...(e.dataTransfer?.files || [])];
  const imgs = files.filter(x => x.type.startsWith("image/"));
  if (imgs.length) { imgs.forEach(uploadImageFile); return; }
  files.forEach(f => {
    // binary/tanınmayan türler mojibake olarak modele gitmesin
    if (!_FILE_EXT_OK(f.name)) {
      toast(`${f.name}: desteklenmeyen dosya türü`); return;
    }
    if (f.size > 256 * 1024) { toast(`${f.name}: 256KB üstü — eklenemedi`); return; }
    const rd = new FileReader();
    rd.onload = () => _pushTextFile(f.name, String(rd.result));
    rd.readAsText(f);
  });
});
// metin/dosya ekleri — sohbete sürüklenen resim-olmayan dosyalar
$("#fp-x").onclick = () => $("#fp-ov").classList.remove("open");
$("#fp-ov").addEventListener("click", e => {
  if (e.target.id === "fp-ov") $("#fp-ov").classList.remove("open");
});
$("#fp-go").onclick = () => {
  fpPath = $("#fp-path").value.trim() || fpPath;
  fpList();
};

// ---------- projeler ----------
$("#ck-close").onclick = () => $("#cockpit").classList.remove("open");
$("#ck-color").onchange = async e => {
  if (!cockpitPid) return;
  await api(`/api/projects/${cockpitPid}`, {method: "PATCH",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify({color: e.target.value})});
  toast("🎨 Proje rengi güncellendi");
};

setInterval(updateNotifBadge, 60000);
updateNotifBadge();

// Proaktif brifing: günde bir kez sohbette banner göster
maybeBriefBanner();

$("#cap-modal-more").onclick = () => { capShown += 20; renderCapModal($("#cap-modal-q").value); };
$("#cap-modal-q").addEventListener("input", e => { capShown = 20; renderCapModal(e.target.value); });
$("#cap-modal-x").onclick = () => $("#cap-modal-ov").classList.remove("open");
$("#cap-modal-ov").addEventListener("click", e => {
  if (e.target.id === "cap-modal-ov") $("#cap-modal-ov").classList.remove("open");
});

pollGpu(); setInterval(pollGpu, 5000);

// telemetri — RAM boş + token/s (5sn)
pollTelemetry(); setInterval(pollTelemetry, 5000);

// "yeni mesajlara dön" — yukarı kaydırınca belirir.
// stickBottom: kullanıcı dipteyken akışta otomatik kaydır; yukarı
// okurken gelen delta'lar scroll'u zorlamasın.
let _lastMsgScroll = messages.scrollTop;
messages.addEventListener("scroll", () => {
  const st = messages.scrollTop;
  const away = messages.scrollHeight - st - messages.clientHeight;
  // Elle yukarı kaydırma (programatik snap'ler scrollTop'u BÜYÜTÜR,
  // küçülmez) → takip kapansın. Eski kural sadece >120px mesafeye
  // bakıyordu; küçük yukarı kaydırmalar stickBottom=true kalıp
  // her delta'da dibe çekiyordu.
  if (st < _lastMsgScroll - 4) stickBottom = false;
  else if (away < 120) stickBottom = true;
  _lastMsgScroll = st;
  $("#jump-newest")?.classList.toggle("show", away > 300);
});
$("#jump-newest")?.addEventListener("click", () => {
  stickBottom = true;
  messages.scrollTo({top: messages.scrollHeight, behavior: "smooth"});
});

setInterval(() => {
  const d = new Date();
  $("#sb-clock").textContent = d.toLocaleTimeString("tr-TR", {hour: "2-digit", minute: "2-digit"});
}, 1000);

// sağ tık bağlam menüsü — items: [{icon,label,fn,danger,sep}]
document.addEventListener("click", hideCtxMenu);
document.addEventListener("contextmenu", e => {
  // satır dinleyicileri menüyü açıp preventDefault yaptığı için
  // burada defaultPrevented kontrolü olmadan menü anında kapanırdı
  if (!e.defaultPrevented && !e.target.closest("#ctx-menu")) hideCtxMenu();
});
document.addEventListener("keydown", e => { if (e.key === "Escape") hideCtxMenu(); });

// yetenekler sağ tık menüleri — veri haritaları render sırasında dolar
document.addEventListener("contextmenu", e => {
  const pk = e.target.closest("#packs-list [data-pk]");
  if (pk && window._packsMap) {
    const p = window._packsMap[pk.dataset.pk];
    if (!p) return;
    e.preventDefault();
    ctxMenu(e.clientX, e.clientY, [
      {icon: "📄", label: "Detaylar", fn: () => detailModal("Skill paketi",
        `<div class="kv"><span>Ad</span><b>${escapeHtml(p.name)}</b></div>
         <div class="kv"><span>Açıklama</span><b>${escapeHtml(p.description || "—")}</b></div>
         <div class="kv"><span>Tetikleyiciler</span><b>${escapeHtml((p.triggers || []).join(", ") || "—")}</b></div>`)},
      {icon: "⬇", label: "SKILL.md yolundan kur…", fn: async () => {
        const path = prompt("SKILL.md veya klasör yolu:", "");
        if (!path) return;
        try {
          const r = await api("/api/skillpacks/install", {method: "POST",
            headers: {"Content-Type": "application/json"},
            body: JSON.stringify({path})});
          if (r && r.ok) { toast("Paket kuruldu: " + r.name); renderYetenekler(); }
          else toast("Kurulamadı: " + ((r && (r.detail || r.error)) || "bilinmeyen hata"));
        } catch (err) { toast("Kurulamadı: " + err); }
      }},
      {icon: p.enabled === false ? "▶" : "⏸",
       label: p.enabled === false ? "Etkinleştir" : "Devre dışı bırak",
       fn: async () => {
         const r = await api(`/api/skillpacks/${encodeURIComponent(p.name)}/enable`,
           {method: "POST", headers: {"Content-Type": "application/json"},
            body: JSON.stringify({enabled: p.enabled === false})});
         const err = apiErr(r);
         if (err) toast("Güncellenemedi: " + err);
         renderYetenekler();
       }},
      {sep: true},
      {icon: "🗑", label: "Sil", danger: true, fn: async () => {
        if (await uiConfirm(`"${p.name}" paketi silinsin mi?`, {danger:true})) {
          const r = await api(`/api/skillpacks/${encodeURIComponent(p.name)}`, {method: "DELETE"});
          const err = apiErr(r);
          if (err) toast("Paket silinemedi: " + err);
          renderYetenekler();
        }
      }},
    ]);
    return;
  }
  const sk = e.target.closest("#skills-list [data-sk]");
  if (sk && window._skillsMap) {
    const s = window._skillsMap[sk.dataset.sk];
    if (!s) return;
    e.preventDefault();
    ctxMenu(e.clientX, e.clientY, capSkillMenu(s));
    return;
  }
  const ct = e.target.closest("#ct-list [data-ct], #ct-rest [data-ct]");
  if (ct && window._ctMap) {
    const t = window._ctMap[ct.dataset.ct];
    if (!t) return;
    e.preventDefault();
    ctxMenu(e.clientX, e.clientY, [
      {icon: "📄", label: "Detaylar", fn: () => detailModal("Özel araç",
        `<div class="kv"><span>Ad</span><b>${escapeHtml(t.name)}</b></div>
         <div class="kv"><span>Durum</span><b>${t.enabled ? "açık" : "kapalı"}</b></div>
         <div class="kv"><span>Komut</span><b><code>${escapeHtml(t.command || "")}</code></b></div>
         ${t.description ? `<div class="kv"><span>Açıklama</span><b>${escapeHtml(t.description)}</b></div>` : ""}`)},
      {icon: "▶", label: "Test et / Çalıştır", fn: () => ctTest(t.id)},
      {icon: t.enabled ? "⏸" : "▶", label: t.enabled ? "Kapat" : "Aç",
       fn: () => ctToggle(t.id, !t.enabled)},
      {sep: true},
      {icon: "🗑", label: "Sil", danger: true, fn: async () => {
        if (await uiConfirm(`"${t.name}" aracı silinsin mi?`, {danger:true})) ctDel(t.id);
      }},
    ]);
    return;
  }
  const mc = e.target.closest("#mcp-list [data-mcp]");
  if (mc && window._mcpMap) {
    const s = window._mcpMap[mc.dataset.mcp];
    if (!s) return;
    e.preventDefault();
    ctxMenu(e.clientX, e.clientY, [
      {icon: "📄", label: "Detaylar", fn: () => detailModal("MCP sunucusu",
        `<div class="kv"><span>Ad</span><b>${escapeHtml(s.name || s.id)}</b></div>
         <div class="kv"><span>Durum</span><b>${s.enabled ? "açık" : "kapalı"}${s.connected ? " · bağlı" : ""}</b></div>
         <div class="kv"><span>Araç sayısı</span><b>${s.tools ?? "?"}</b></div>
         <div class="kv"><span>Komut</span><b><code>${escapeHtml(s.command || "")} ${(s.args || []).map(escapeHtml).join(" ")}</code></b></div>`)},
      {icon: s.enabled ? "⏸" : "▶", label: s.enabled ? "Kapat" : "Aç", fn: async () => {
        const r = await api(`/api/mcp/servers/${s.id}/enable`, {method: "POST",
          headers: {"Content-Type": "application/json"},
          body: JSON.stringify({enabled: !s.enabled})});
        const err = apiErr(r);
        if (err) toast("MCP güncellenemedi: " + err);
        renderYetenekler();
      }},
      {icon: "🔧", label: "Onar / Yeniden keşfet", fn: async () => {
        try {
          await api("/api/mcp/refresh", {method: "POST"});
          toast("MCP araçları yeniden keşfedildi"); renderYetenekler();
        } catch (err) { toast("Yenileme başarısız: " + err); }
      }},
      {sep: true},
      {icon: "🗑", label: "Sil", danger: true, fn: async () => {
        if (await uiConfirm(`"${s.name || s.id}" MCP sunucusu silinsin mi?`, {danger:true})) {
          const r = await api(`/api/mcp/servers/${s.id}`, {method: "DELETE"});
          const err = apiErr(r);
          if (err) toast("MCP silinemedi: " + err);
          renderYetenekler();
        }
      }},
    ]);
    return;
  }
});

// uygulama içi toast — #toast-stack'te birikir, tıklayınca kapanır
$("#preview-x")?.addEventListener("click", () => {
  $("#preview-ov").classList.remove("open");
  $("#preview-frame").src = "about:blank";
});
$("#preview-ov")?.addEventListener("click", e => {
  if (e.target.id === "preview-ov") {
    $("#preview-ov").classList.remove("open");
    $("#preview-frame").src = "about:blank";
  }
});

try { pinnedMsgs = JSON.parse(localStorage.getItem("jc-pins") || "{}"); } catch (e) {}
$("#send").onclick = send;

// ---------- aktif proje rozeti ----------
$("#project-select").addEventListener("change", updateProjChip);
updateProjChip();

// STT dil parametresi — media.stt_language ayarı "auto"/boşsa
// parametre hiç gönderilmez, backend ayara göre karar verir
// (backend tarafında da 'auto' → Whisper kendisi algılar).
function _sttQuery(sttModel) {
  const q = new URLSearchParams();
  const lv = String(appSettings?.media?.stt_language || "").trim();
  if (lv && lv !== "auto") q.set("language", lv);
  if (sttModel) q.set("model", sttModel);
  const s = q.toString();
  return s ? "?" + s : "";
}

// Sesli komut: mikrofon → Whisper STT → input'a yaz
$("#mic").onclick = async () => {
  const btn = $("#mic");
  if (micRec && micRec.state === "recording") {
    micRec.stop(); return;
  }
  try {
    const stream = await navigator.mediaDevices.getUserMedia({audio: true});
    localStorage.setItem("jc_mic_ok", "1");
    micChunks = [];
    micRec = new MediaRecorder(stream);
    micRec.ondataavailable = e => micChunks.push(e.data);
    micRec.onstop = async () => {
      stream.getTracks().forEach(t => t.stop());
      btn.textContent = "⏳";
      const blob = new Blob(micChunks, {type: micRec.mimeType || "audio/webm"});
      const fd = new FormData();
      fd.append("file", blob, "kayit.webm");
      try {
        const sttModel = localStorage.getItem("jc_stt_model");
        const r = await fetch("/api/media/transcribe_upload" +
          _sttQuery(sttModel), {method: "POST", body: fd});
        const j = await r.json();
        if (j.ok && j.text) {
          $("#input").value = j.text;
          $("#input").focus();
        } else {
          addMsg("Ses anlaşılamadı: " + (j.error || j.detail || "?"), "bot");
        }
      } catch (e) {
        addMsg("STT hatası: " + e, "bot");
      }
      btn.textContent = "🎤";
    };
    micRec.start();
    btn.textContent = "⏺";
  } catch (e) {
    addMsg("Mikrofon izni verilmedi: " + e, "bot");
  }
};
// ---------- sürekli sesli sohbet (voice mode) ----------
// Açıkken: sessizlik algılayarak kayıt → Whisper → mesaj gönder →
// cevap TTS ile okunur → ses bitince tekrar dinler.
let voiceMode = false, voiceRec = null, voiceAwaitReply = false;

async function voiceRecordOnce() {
  const stream = await navigator.mediaDevices.getUserMedia({audio: true});
  localStorage.setItem("jc_mic_ok", "1");
  const rec = new MediaRecorder(stream);
  voiceRec = rec;
  const chunks = [];
  rec.ondataavailable = e => chunks.push(e.data);
  const stopped = new Promise(res => { rec.onstop = res; });
  // sessizlik algılama — konuşma başlayınca ~1.4sn sessizlikte durur
  const actx = new (window.AudioContext || window.webkitAudioContext)();
  const an = actx.createAnalyser();
  an.fftSize = 512;
  actx.createMediaStreamSource(stream).connect(an);
  const buf = new Uint8Array(an.frequencyBinCount);
  rec.start();
  setVoiceState?.("listening");
  let speaking = false, silentMs = 0;
  const t0 = Date.now();
  await new Promise(res => {
    const iv = setInterval(() => {
      an.getByteTimeDomainData(buf);
      let peak = 0;
      for (const v of buf) peak = Math.max(peak, Math.abs(v - 128));
      if (peak > 12) { speaking = true; silentMs = 0; }
      else if (speaking) silentMs += 100;
      const dur = Date.now() - t0;
      if ((speaking && silentMs > 1400 && dur > 800) || dur > 25000) {
        clearInterval(iv); res();
      }
    }, 100);
  });
  rec.stop();
  setVoiceState?.("transcribing");
  await stopped;
  voiceRec = null;
  stream.getTracks().forEach(t => t.stop());
  actx.close().catch(() => {});
  return new Blob(chunks, {type: rec.mimeType || "audio/webm"});
}

async function voiceTranscribe(blob) {
  const sttModel = localStorage.getItem("jc_stt_model");
  const fd = new FormData();
  fd.append("file", blob, "ses.webm");
  const r = await fetch("/api/media/transcribe_upload" +
    _sttQuery(sttModel), {method: "POST", body: fd});
  const j = await r.json();
  return j.ok ? (j.text || "") : "";
}

async function voiceLoopStep() {
  if (!voiceMode) return;
  // Yanıt akarken kayıt başlatma — gönderim kuyrukta beklerken
  // beklenmedik takip mesajları çıkmasın.
  if (typeof _sendBusy !== "undefined" && _sendBusy) {
    setTimeout(voiceLoopStep, 2500);
    return;
  }
  try {
    const blob = await voiceRecordOnce();
    const text = await voiceTranscribe(blob);
    if (!voiceMode) return;
    if (text && text.trim().length > 1) {
      voiceAwaitReply = true;
      $("#input").value = text.trim();
      send();
    } else {
      setVoiceState?.("idle");
      voiceLoopStep();   // boş/gürültülü kayıt — tekrar dinle
    }
  } catch (e) {
    voiceMode = false;
    const b = $("#voice-mode");
    if (b) { b.classList.remove("on"); b.textContent = "🔁"; }
    addMsg("Sesli mod kapandı: " + e, "bot");
  }
}

// botExtras'tan çağrılır — cevap hazır olunca TTS + sonraki dinleme
function voiceReplyHook(replyText) {
  if (!voiceMode || !voiceAwaitReply || !replyText) return;
  voiceAwaitReply = false;
  setVoiceState?.("answering");
  const au = speakText(null, replyText);
  const next = () => { if (voiceMode) voiceLoopStep(); else setVoiceState?.(null); };
  if (au && au.addEventListener) {
    au.addEventListener("ended", next, {once: true});
    au.addEventListener("error", next, {once: true});
  } else next();
}

$("#voice-mode").onclick = async () => {
  const b = $("#voice-mode");
  voiceMode = !voiceMode;
  b.classList.toggle("on", voiceMode);
  b.textContent = voiceMode ? "🔴" : "🔁";
  b.title = voiceMode
    ? "Sesli mod AÇIK — konuşunca cevaplar, bitince tekrar dinler (kapatmak için tıkla)"
    : "Sürekli sesli sohbet";
  if (voiceMode) {
    addMsg("🎙️ Sesli mod açık — konuşmaya başlayabilirsin.", "bot");
    voiceLoopStep();
  } else {
    voiceAwaitReply = false;
    setVoiceState?.(null);
    if (voiceRec && voiceRec.state === "recording") voiceRec.stop();
  }
};

// ---------- docked tarayıcı paneli: boyut/taraf + link yakalama ----------
function bpSetWidth(pct) {
  const bp = $("#browser-panel"), lay = $("#layout");
  if (!bp || !lay) return;
  pct = Math.min(75, Math.max(25, pct));
  bp.style.width = pct + "%";
  localStorage.setItem("jc_bp_w", pct);
}
(function initBrowserPanel() {
  const bp = $("#browser-panel");
  if (!bp) return;
  // kayıtlı taraf + genişlik
  if (localStorage.getItem("jc_bp_side") === "l") bp.classList.add("left");
  const w = +localStorage.getItem("jc_bp_w");
  if (w > 20 && w < 80) bp.style.width = w + "%";
  // kapat / yeni sekme / taraf değiştir
  $("#bp-x").onclick = bpClose;
  $("#bp-ext").onclick = () => {
    const t = bp.dataset.target;
    if (!t) return;
    window.open(/^https?:\/\//i.test(t) ? t : fileUrl(t), "_blank");
  };
  $("#bp-side").onclick = () => {
    bp.classList.toggle("left");
    localStorage.setItem("jc_bp_side",
      bp.classList.contains("left") ? "l" : "r");
  };
  // kenar sürükleme — genişliği layout'a göre yüzde olarak ayarlar
  const rs = $("#bp-resize"), lay = $("#layout");
  rs.addEventListener("pointerdown", e => {
    e.preventDefault();
    rs.setPointerCapture(e.pointerId);
    rs.classList.add("drag");
    const move = ev => {
      const r = lay.getBoundingClientRect();
      const pct = bp.classList.contains("left")
        ? (ev.clientX - r.left) / r.width * 100
        : (r.right - ev.clientX) / r.width * 100;
      bpSetWidth(pct);
    };
    const up = () => {
      rs.classList.remove("drag");
      rs.removeEventListener("pointermove", move);
      rs.removeEventListener("pointerup", up);
    };
    rs.addEventListener("pointermove", move);
    rs.addEventListener("pointerup", up);
  });
  // sohbet içi numaralı seçenekler → tıkla-seç (mesaj gönderir)
  $("#messages").addEventListener("click", e => {
    const op = e.target.closest(".opt-pick");
    if (op) {
      e.preventDefault();
      const t = (op.textContent || "")
        .replace(/^\s*\d{1,2}[.)]\s*/, "").replace(/\*\*/g, "").trim();
      if (t && $("#input")) { $("#input").value = t; send(); }
      return;
    }
  });
  // sohbet içi web linkleri → panelde aç (Ctrl/Cmd+tık yeni sekme)
  $("#messages").addEventListener("click", e => {
    const a = e.target.closest("a[href^='http']");
    if (!a || e.ctrlKey || e.metaKey || e.shiftKey) return;
    e.preventDefault();
    bpOpen(a.href);
  });
})();

// Madde (liste) düzenleme — satır "- ", "* ", "1. " ile başlıyorsa:
//   Enter       → aynı maddeyi sürdürür; boş maddede işareti silip
//                 listeden çıkar
//   Shift+Enter → maddesiz devam satırı (listeden çık)
//   Tab         → boş maddede alt seviyeye girinti, dolu maddede
//                 tüm satırı bir seviye girintiler
//   Shift+Tab   → girintiyi bir seviye geri alır
// Liste dışındaki satırlarda davranış değişmez (Enter gönderir,
// Tab tamamlama menüsüne gider).
const _LI_RE = /^(\s*)([-*+]|\d{1,9}[.)])(\s+)(.*)$/;
function _listLineCtx(ta) {
  const pos = ta.selectionStart, v = ta.value;
  const ls = v.lastIndexOf("\n", Math.max(0, pos - 1)) + 1;
  let le = v.indexOf("\n", pos);
  if (le === -1) le = v.length;
  const line = v.slice(ls, le);
  const m = line.match(_LI_RE);
  return m ? {v, pos, ls, le, line, m} : null;
}
function _liHandle(ta, e, c) {
  e.preventDefault();   // tüm yollar ele alınır — varsayılan newline yok
  const {v, pos, ls, le, line, m} = c;
  const indent = m[1], marker = m[2], sp = m[3], content = m[4];
  const set = (nv, np) => {
    ta.value = nv;
    ta.selectionStart = ta.selectionEnd = np;
    ta.dispatchEvent(new Event("input"));
  };
  if (e.key === "Tab") {
    e.preventDefault();
    if (e.shiftKey) {
      const rm = Math.min(2, indent.length);
      if (!rm) return true;                    // geri alınacak yok
      set(v.slice(0, ls) + indent.slice(rm)
          + line.slice(indent.length) + v.slice(le), pos - rm);
      return true;
    }
    const add = "  ";
    const np = pos + (pos - ls > indent.length ? add.length : 0);
    set(v.slice(0, ls) + indent + add
        + line.slice(indent.length) + v.slice(le), np);
    return true;
  }
  if (e.shiftKey) {
    // listeden çık — aynı girintide işaretsiz devam satırı
    const ins = "\n" + indent;
    set(v.slice(0, pos) + ins + v.slice(pos), pos + ins.length);
    return true;
  }
  if (!content.trim()) {
    // boş madde → işareti sil, listeyi kapat
    set(v.slice(0, ls) + indent + v.slice(le), ls + indent.length);
    return true;
  }
  // dolu madde → aynısını sürdür; sıralıysa numarayı artır
  let mk = marker;
  const om = marker.match(/^(\d+)([.)])$/);
  if (om) mk = String(parseInt(om[1], 10) + 1) + om[2];
  const ins = "\n" + indent + mk + " ";
  const rel = pos - ls;
  const before = line.slice(0, rel), after = line.slice(rel);
  set(v.slice(0, ls) + before + ins + after + v.slice(le),
      ls + before.length + ins.length);
  return true;
}

$("#input").addEventListener("keydown", e => {
  // IME kompozisyonu (CJK/emoji) sırasında Enter erken gönderim yapmasın
  if (e.isComposing) return;
  const menuOpen = $("#slash-menu").classList.contains("open") && slashShown.length;
  if (menuOpen && (e.key === "ArrowDown" || e.key === "ArrowUp")) {
    e.preventDefault();
    slashSel = (slashSel + (e.key === "ArrowDown" ? 1 : -1) + slashShown.length) % slashShown.length;
    $$("#slash-menu .slash-item").forEach((el, i) => el.classList.toggle("sel", i === slashSel));
    return;
  }
  if (menuOpen && (e.key === "Tab" || e.key === "Enter")) {
    e.preventDefault(); slashPick(slashShown[slashSel]); return;
  }
  if (menuOpen && e.key === "Escape") {
    $("#slash-menu").classList.remove("open"); return;
  }
  // Liste içindeyken Enter/Tab listeyi yönetir — mesaj GÖNDERİLMEZ.
  // Not: arrow handler'da `this` pencereyi gösterir — currentTarget şart.
  const _ta = e.currentTarget;
  const _lc = (e.key === "Enter" || e.key === "Tab")
    ? _listLineCtx(_ta) : null;
  if (_lc && _liHandle(_ta, e, _lc)) return;
  if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); }
});
$("#mode-select").onchange = async e => {
  const mode = e.target.value;
  // İyimser güncelleme — status yanıtını beklemeden etiket değişir;
  // /api/status ~1-2sn sürdüğü için await'li akış mod geçişini
  // hissedilir şekilde yavaşlatıyordu.
  const ml = $("#mode-label"), sb = $("#sb-mode");
  if (ml) ml.textContent = mode;
  if (sb) sb.textContent = "mod: " + mode;
  try {
    await api("/api/policy/mode", {
      method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify({mode: mode}),
    });
  } catch (_) {}
  refreshStatus();  // arka planda tazelenir — await yok
};
$("#input").addEventListener("input", function() {
  this.style.height = "auto";
  this.style.height = Math.min(this.scrollHeight, 160) + "px";
  draftSave?.();
});
draftLoad?.(activeConvId);   // önceki oturumdan kalan taslak

loadSettings();
refreshStatus();
loadProjects().then(() => { if (activeSec === "projeler") renderProjeler(); });

// ---------- canlı güncelleme bildirimi ----------
// ui_build değişirse → sayfa yenileme yeter; code_build → uygulama restart
// 5 temalı döngü — eskiden sadece dark↔light geziyordu; morlak/
// okyanus/sepya seçiliyken bile light'a atlıyordu.
const _THEMES = ["dark", "light", "morlak", "okyanus", "sepya"];
const _THEME_ICONS = {dark: "🌙", light: "☀", morlak: "🔮",
                      okyanus: "🌊", sepya: "📜"};
const _themeIcon = t => _THEME_ICONS[t] || "🌙";
$("#theme-toggle").onclick = async () => {
  const cur = document.documentElement.dataset.theme || "dark";
  const idx = _THEMES.indexOf(cur);
  const next = _THEMES[(idx < 0 ? 0 : idx + 1) % _THEMES.length];
  try {
    await api("/api/settings/ui", {method: "PUT",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({theme: next})});
  } catch (e) {}
  window._themeManual = true;   // bu oturumda auto_theme'i ez
  if (appSettings?.ui) appSettings.ui.theme = next;
  applyThemeAndScale();
  $("#theme-toggle").textContent = _themeIcon(next);
};
$("#theme-toggle").textContent =
  _themeIcon(appSettings?.ui?.theme || "dark");

// Gece teması — uygulama açıkken 20:00/07:00 sınırı geçilirse
// temanın kendiliğinden değişmesi için dakikada bir yeniden uygula.
setInterval(() => {
  const at = appSettings?.ui?.auto_theme;
  if (at && at !== "kapalı") applyThemeAndScale();
}, 60000);

// ---------- slash komut tamamlama ----------
let slashMeta = {};
api("/api/capabilities").then(c => {
  slashCmds = c.slash_commands || [];
  slashMeta = c.slash_command_meta || {};
}).catch(() => {});
$("#input").addEventListener("input", slashUpdate);

// ---------- bildirim merkezi ----------
$("#notify-chip").onclick = e => { e.stopPropagation(); renderNotifyMenu(); };
document.addEventListener("click", e => {
  if (!e.target.closest("#notify-menu") && e.target.id !== "notify-chip")
    $("#notify-menu").classList.remove("open");
});

// ---------- komut paleti (Ctrl+K) ----------
$("#palette-q").addEventListener("input", e => { palSel = 0; palRender(e.target.value); });
$("#palette-q").addEventListener("keydown", e => {
  const shown = palItems._shown || [];
  if (e.key === "ArrowDown") { e.preventDefault(); palSel = Math.min(palSel + 1, shown.length - 1); palRender($("#palette-q").value); }
  else if (e.key === "ArrowUp") { e.preventDefault(); palSel = Math.max(palSel - 1, 0); palRender($("#palette-q").value); }
  else if (e.key === "Enter" && shown[palSel]) { e.preventDefault(); const it = shown[palSel].it; palClose(); it.run(); }
  else if (e.key === "Escape") palClose();
});
$("#palette-ov").addEventListener("click", e => { if (e.target.id === "palette-ov") palClose(); });
document.addEventListener("keydown", e => {
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
    e.preventDefault();
    $("#palette-ov").classList.contains("open") ? palClose() : palOpen();
    return;
  }
  // Ctrl+F → sohbet içi arama
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "f") {
    e.preventDefault();
    const bar = $("#conv-search");
    bar.style.display = bar.style.display === "none" ? "flex" : "none";
    if (bar.style.display === "flex") $("#conv-search-q").focus();
    return;
  }
  // Ctrl+. → çalışan akışı durdur (N3)
  if ((e.ctrlKey || e.metaKey) && e.key === ".") {
    e.preventDefault(); $("#stream-stop")?.click(); return;
  }
  // Ctrl+Space → mikrofonu aç/kapat (bas-konuş değil, toggle)
  if ((e.ctrlKey || e.metaKey) && e.key === " ") {
    if (/INPUT|TEXTAREA|SELECT/.test(document.activeElement?.tagName || "")) return;
    e.preventDefault(); $("#mic")?.click(); return;
  }
  // "?" → kısayol overlay'i (Q6)
  if (e.key === "?" && !/INPUT|TEXTAREA|SELECT/.test(document.activeElement?.tagName || "")) {
    e.preventDefault();
    if (typeof openShortcuts === "function") openShortcuts();
    else { palOpen(); $("#palette-q").value = "kısayol"; palRender("kısayol"); }
    return;
  }
  if (e.key === "Escape" && $("#shortcut-ov")?.classList.contains("open")) {
    closeShortcuts?.(); return;
  }
  // Alt+1..9 → panel geçişi (sol ray sırası)
  if (e.altKey && /^[1-9]$/.test(e.key)) {
    const secs = [...$$(".rail-btn[data-sec]")].map(b => b.dataset.sec);
    const s = secs[+e.key - 1];
    if (s) { e.preventDefault(); openSection(s); }
    return;
  }
  // Ctrl+1..9 → hızlı proje geçişi
  if (e.ctrlKey && /^[1-9]$/.test(e.key) && projectsCache.length) {
    const p = projectsCache[+e.key - 1];
    if (p) {
      e.preventDefault();
      $("#project-select").value = p.id;
      updateProjChip();
      toast("📁 Proje: " + p.name);
    }
  }
});

// sohbet içi arama — eşleşen mesajlara sırayla atlar
$("#conv-search-q")?.addEventListener("input", () => { csIndex = -1; csRun(1); });
$("#conv-search-q")?.addEventListener("keydown", e => {
  if (e.key === "Enter") { e.preventDefault(); csRun(e.shiftKey ? -1 : 1); }
  if (e.key === "Escape") {
    $("#conv-search").style.display = "none";
    _csArchClose?.();
  }
  e.stopPropagation();
});
$("#conv-search-x")?.addEventListener("click", () => {
  $("#conv-search").style.display = "none";
  _csArchClose?.();
});

// ---------- gömülü terminal ----------
(function () {
  const land = $("#landing");
  // Karşılama sihirbazı yalnızca ilk çalıştırmada (veya kullanıcı
  // "her açılışta göster" derse). Karar sunucudaki first_run_done
  // bayrağına dayanır — localStorage silinse/geri yüklense bile
  // sihirbaz her açılışta karşımıza çıkmaz (2.3.1).
  (async () => {
    let firstDone = false, wizOnStart = false;
    try { firstDone = !!(await api("/api/first-run")).done; }
    catch (e) { /* backend yoksa localStorage'a düş */ }
    try {
      const st = await api("/api/settings");
      wizOnStart = !!(st.values?.ui?.show_wizard_on_start);
    } catch (e) { /* ayar okunamazsa kapalı say */ }
    const always = localStorage.getItem("jc_land_always") === "1";
    const seen = localStorage.getItem("jc_land_seen");
    // Geriye dönük köprü: localStorage'da görülmüş ama backend bayrağı
    // hiç yazılmamış eski kullanıcılar — bayrağı tamamla, sorma.
    if (seen && !firstDone && !always && !wizOnStart) {
      try { await api("/api/first-run/done", {method: "POST"}); }
      catch (e) { /* yoksay */ }
      firstDone = true;
    }
    if (firstDone && !always && !wizOnStart) return;
    land.classList.add("show");
    localStorage.setItem("jc_land_seen", "1");
    bootLanding(always, wizOnStart);
  })();
})();

function bootLanding(always, wizOnStart) {
  const land = $("#landing");
  const close = () => {
    land.classList.remove("show"); $("#input").focus();
    // Erken kapatma da "görüldü" sayılır — yoksa sihirbaz her
    // açılışta geri gelir.
    try { api("/api/first-run/done", {method: "POST"}); } catch (e) {}
  };
  $("#land-go").onclick = close;
  // Satış demosu — arka planda adım adım örnek akış üretir,
  // konuşma bitince sohbet bölümüne geçilir.
  $("#land-demo")?.addEventListener("click", async () => {
    close();
    try {
      const r = await api("/api/demo/run", {method: "POST"});
      toast("▶ Demo başladı — örnek akış sohbeti dolduruluyor");
      openSection("chat");
      if (r.conversation_id && typeof openConversation === "function") {
        setTimeout(() => openConversation(r.conversation_id), 400);
      }
    } catch (e) {
      toast("Demo başlatılamadı: " + (e.message || e));
    }
  });
  land.addEventListener("click", e => { if (e.target === land) close(); });
  document.addEventListener("keydown", function esc(e) {
    if (land.classList.contains("show") &&
        !["INPUT", "BUTTON", "TEXTAREA"].includes(document.activeElement?.tagName || "") &&
        ["Enter", "Escape", " "].includes(e.key)) { close(); }
  });
  // P1 — sihirbaz akışı (eski statik landing yerine)
  if (typeof initWizard === "function") initWizard(close, always);
  $$("#landing .land-btn[data-cmd]").forEach(b => b.onclick = () => {
    close();
    const cmd = b.dataset.cmd;
    if (cmd === "/yardim") $("#input").value = cmd;
    else openSection(cmd === "/modeller" ? "modeller" :
                     cmd === "/durum" ? "durum" : "sohbetler");
  });
  const cb = $("#land-always");
  cb.checked = always || wizOnStart;
  cb.onchange = () => {
    const on = cb.checked;
    localStorage.setItem("jc_land_always", on ? "1" : "0");
    // Tek doğruluk kaynağı backend ayarı — sonraki açılışlarda da geçerli
    api("/api/settings/ui", {method: "PUT",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({show_wizard_on_start: on})}).catch(() => {});
  };

  // canlı özet
  (async () => {
    try {
      const [s, n] = await Promise.all([
        api("/api/status"), api("/api/notifications?unread=true")]);
      const h = new Date().getHours();
      const selam = h < 6 ? "İyi geceler" : h < 12 ? "Günaydın" :
                    h < 18 ? "İyi günler" : "İyi akşamlar";
      $("#land-sub").textContent =
        `${selam} — ${s.active_model || "model yok"} hazır` +
        (s.resources?.gpu?.busy ? " · GPU meşgul" : "");
      const unread = (n.notifications || []).length;
      $("#land-stats").innerHTML = [
        ["Model", s.active_model || "—"],
        ["GPU", s.resources?.gpu?.util != null ?
          `%${s.resources.gpu.util}` +
          (s.resources.gpu.temp_c ? ` · ${s.resources.gpu.temp_c}°C` : "")
          : "—"],
        ["RAM boş", s.resources?.ram_free_mb != null ?
          `${Math.round(s.resources.ram_free_mb / 1024)} GB` : "—"],
        ["Bildirim", unread ? `${unread} okunmamış` : "yok"],
        ["Sohbet", `${s.conversations?.total ?? "—"}`],
      ].map(([k, v]) =>
        `<div class="land-stat">${k}<b>${escapeHtml(String(v))}</b></div>`
      ).join("");
    } catch (_) {
      $("#land-sub").textContent = "Marjio hazır";
    }
  })();
}

initUX?.();      // N/P/Q arayüz davranışları (98-ux.js)
checkVersion();  // açılışta + periyodik — UI güncellemesi sayfa yenilemeyle gelir
setInterval(checkVersion, 60000);
// olay güdümlü tazeleme — sunucu değişince SSE ile haber verir,
// istemci yalnızca ilgili açık paneli yeniden çizer (periyodik yok)
(function () {
  const KIND2SEC = {journal: "gunluk", notify: "bildirimler",
                    skills: "yetenekler", mcp: "yetenekler",
                    quarantine: "karantina", watch: "durum",
                    model: "modeller", media: "medya",
                    // journal data.kind → hedef panel (günlüğe ek olarak)
                    security: "durum", policy_decision: "durum",
                    health: "durum", error_pattern: "durum",
                    // canlı işlem şeridi ajan/araç akışını tazelesin
                    agent: ["durum", "isler"], tool: "durum",
                    customtool: "yetenekler",
                    bot: "botlar", backup: "botlar", snapshot: "botlar",
                    social: "sosyal",
                    // model olayları hem modeller hem yetenekler
                    // sayaçlarını değiştirir (enabled/active/total)
                    model: ["modeller", "yetenekler"]};
  // KIND2SEC değerleri tek bölüm veya bölüm listesi olabilir.
  const _k2s = v => Array.isArray(v) ? v : (v ? [v] : []);
  const AUTO = ["yetenekler", "karantina", "durum", "gunluk",
                "bildirimler", "modeller", "medya", "sohbetler",
                "projeler", "profil", "botlar", "sosyal", "isler"];
  const _deb = {};
  const refresh = sec => {
    if (!sec || !SECTIONS[sec]) return;
    clearTimeout(_deb[sec]);
    // durum paneli ağır (journal taraması + 3 grafik) — seyrek debounce
    const delay = sec === "durum" ? 2500 : 600;
    _deb[sec] = setTimeout(() => {
      const st = $("#panel").scrollTop;
      // durum açıkken hafif canlı tazeleme — tam rebuild değil
      const fn = sec === "durum" && typeof refreshDurumLive === "function"
        ? refreshDurumLive : SECTIONS[sec];
      fn();
      requestAnimationFrame(() => { $("#panel").scrollTop = st; });
    }, delay);
  };
  // E2: EventSource kendiliğinden yeniden bağlanır ama üstel backoff yok ve
  // kalıcı kesintide arayüz sessiz kalır. Kontrollü reconnect + backoff ekle.
  let es = null, backoff = 1000, retryTimer = null;
  const MAX_BACKOFF = 30000;
  function connect() {
    if (es) { try { es.close(); } catch (_) {} es = null; }
    es = new EventSource("/api/events");
    es.onopen = () => { backoff = 1000; };  // bağlantı kuruldu → sayacı sıfırla
    es.onmessage = e => {
      try {
        const ev = JSON.parse(e.data);
        // hatırlatma/bildirim olayları → anlık toast (panel beklemeden)
        if (ev.kind === "notify" && ev.data) {
          const d = ev.data;
          // okunmamış rozeti SSE'i beklemeden tazelensin (60sn poll'a
          // kalmasın); panel zaten kendi debounce'uyla yeniden çizer
          if (typeof updateNotifBadge === "function") updateNotifBadge();
          // sessiz saatler — uygulama içi toast'u da sustur
          // (onay bildirimleri her zaman geçer)
          const _q = String(appSettings?.ui?.quiet_hours || "");
          const _qm = _q.match(/^\s*(\d{1,2}):(\d{2})\s*-\s*(\d{1,2}):(\d{2})\s*$/);
          let _quiet = false;
          if (_qm) {
            const _n = new Date(), _cur = _n.getHours() * 60 + _n.getMinutes();
            const _a = +_qm[1] * 60 + +_qm[2], _b = +_qm[3] * 60 + +_qm[4];
            _quiet = _a <= _b ? (_cur >= _a && _cur <= _b)
                              : (_cur >= _a || _cur <= _b);
          }
          if (appSettings?.ui?.notifications !== false && d.title &&
              !(_quiet && d.kind !== "approval")) {
            // hatırlatmada kısa bip — Web Audio, dosya gerektirmez
            if (d.kind === "reminder") {
              try {
                const AC = window.AudioContext || window.webkitAudioContext;
                if (AC) {
                  const ac = new AC();
                  const o = ac.createOscillator(), g = ac.createGain();
                  o.frequency.value = 880; o.type = "sine";
                  g.gain.setValueAtTime(0.15, ac.currentTime);
                  g.gain.exponentialRampToValueAtTime(0.001,
                    ac.currentTime + 0.4);
                  o.connect(g); g.connect(ac.destination);
                  o.start(); o.stop(ac.currentTime + 0.4);
                  o.onended = () => ac.close();
                }
              } catch (_) {}
            }
            toast(`<b>${escapeHtml(d.title)}</b><br>
              <small>${escapeHtml((d.body || "").slice(0, 120))}</small>`,
              d.kind === "reminder" ? 12000 : 7000);
            if (appSettings?.ui?.os_notifications &&
                "Notification" in window &&
                Notification.permission === "granted") {
              try { new Notification(d.title, {body: (d.body || "").slice(0, 120)}); }
              catch (_) {}
            }
          }
        }
        // yalnızca ilgili bölüm tazelenir — alakasız olaylar paneli
        // yeniden çizmez (titreme yükünün kök nedeni buydu).
        // journal olayında asıl tür data.kind'dadır (security, model…);
        // günlük her journal'da tazelenir, domain paneli de eklenir.
        const secs = new Set();
        if (ev.kind === "notify") {
          secs.add("bildirimler");
          for (const s of _k2s(KIND2SEC[(ev.data || {}).kind]))
            secs.add(s);
        } else if (ev.kind === "journal") {
          secs.add("gunluk");
          const jd = ev.data || {};
          // data.domain doğrudan bölüm id'si taşıyabilir (panel
          // hedefi); yoksa kind üzerinden KIND2SEC'e bakılır.
          const dom = jd.domain;
          if (dom && AUTO.includes(dom)) secs.add(dom);
          for (const s of _k2s(KIND2SEC[jd.domain || jd.kind]))
            secs.add(s);
        }
        for (const s of secs)
          if (activeSec === s && AUTO.includes(s)) refresh(s);
      } catch (_) {}
    };
    es.onerror = () => {
      try { es.close(); } catch (_) {}
      es = null;
      if (retryTimer) clearTimeout(retryTimer);
      // üstel backoff + jitter (eşzamanlı istemcilerde thundering herd önlenir)
      retryTimer = setTimeout(connect, backoff);
      backoff = Math.min(MAX_BACKOFF,
                         Math.round(backoff * 1.7) + Math.floor(Math.random() * 500));
    };
  }
  try { connect(); } catch (_) {}
})();
// Faz 17: proaktif şerit — bugünün programı/onay/yarım görevler.
// Günde bir kez kapatılabilir; tıklayınca tam brifing (/ozet) gelir.
$("#pro-strip").onclick = (e) => {
  if (e.target.id === "pro-x") return;
  $("#input").value = "/ozet";
  send();
};
$("#pro-x").onclick = (e) => {
  e.stopPropagation();
  localStorage.setItem("pro-dismiss",
                       new Date().toISOString().slice(0, 10));
  $("#pro-strip").style.display = "none";
};
loadProactive();
setInterval(loadProactive, 300000);

setInterval(() => { refreshStatus(); pollNotify(); }, 15000);
pollNotify();
setInterval(pollJobs, 20000);

// PWA — masaüstü UI da kurulabilir olsun (sw.js ağ-önce,
// statik kabuk cache'ler; API isteklerine dokunmaz).
if ("serviceWorker" in navigator) {
  navigator.serviceWorker.register("/sw.js").catch(() => {});
}

// Son oturumda panel AÇIK kapanmışsa aynı bölümü geri aç.
// Değer SAYFA YÜKLENİRKEN alınır — openSection jc_last_sec'i canlı
// güncellediği için sonradan okumak kullanıcının yeni tıklamasını
// yakalayıp toggle'ı tersine çevirebilirdi (E2E'de yakalandı).
const _bootLastSec = (() => {
  try { return JSON.parse(localStorage.getItem("jc_last_sec") || "null"); }
  catch (_) { return null; }
})();
setTimeout(() => {
  try {
    // kullanıcı bu arada bir bölüme zaten girdiyse dokunma
    if (activeSec || $("#landing")?.classList.contains("show")) return;
    if (_bootLastSec?.open && _bootLastSec.sec) openSection(_bootLastSec.sec);
  } catch (_) {}
}, 700);
