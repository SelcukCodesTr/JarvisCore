// Marjio web arayuzu — index.html'den bolunen modul.
// Klasik script: ust seviye let/const/fonksiyonlar dosyalar
// arasinda global kapsamda paylasilir; yukleme sirasi onemli.

const $ = s => document.querySelector(s);
const $$ = s => document.querySelectorAll(s);
const messages = $("#messages");
let appSettings = null;

async function api(path, opts) {
  const r = await fetch(path, opts);
  let body;
  try { body = await r.json(); } catch (e) { body = {}; }
  // S22/F7 — HTTP hata kodu artık yanıtta görünür (throw edilmez; yüzlerce
  // çağrı yeri mevcut). Yazma yolları apiErr() ile kontrol etmeli.
  if (body && typeof body === "object") {
    try {
      Object.defineProperty(body, "_status", {value: r.status, enumerable: false});
      Object.defineProperty(body, "_ok", {value: r.ok, enumerable: false});
    } catch (e) { /* donmuş obje */ }
  }
  return body;
}

// API hata ayıklayıcı: FastAPI {detail} veya {ok:false,error} dönerse
// mesajı verir, yoksa null. api() HTTP hatasında throw etmez — mutlaka kontrol et.
function apiErr(r) {
  if (!r || typeof r !== "object") return null;
  if (r._status && r._status >= 400) {
    if (r.detail) return typeof r.detail === "string" ? r.detail : JSON.stringify(r.detail);
    return r.error || r.reason || `HTTP ${r._status}`;
  }
  if (r.ok === false) return r.error || r.reason || "bilinmeyen hata";
  if (r.detail) return typeof r.detail === "string" ? r.detail : JSON.stringify(r.detail);
  return null;
}

// S30 — onay jetonu: kullanıcı onayı sonrası sunucudan tek kullanımlık
// jeton alınır; istemci `approved:true` göndererek kapıyı açamaz.
async function apiApprovalToken(payload) {
  try {
    const r = await api("/api/tools/approve", {
      method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify(payload)});
    return r?.approval_token || null;
  } catch (e) { return null; }
}

// E1: tek HTML-kaçış kaynağı. Tüm modüller bu global fonksiyonu kullanır
// (10-chat.js'den taşındı). Sunucu/ model kaynaklı metinler içinnerHTML'e
// girmeden önce mutlaka buradan geçmeli.
function escapeHtml(s) {
  return String(s ?? "").replace(/[&<>"']/g,
    ch => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[ch]));
}

// uygulama içi onay kartı — window.confirm yerine (async)
let _confirmResolve = null;
function uiConfirm(msg, opts) {
  return new Promise(resolve => {
    const ov = $("#confirm-ov");
    $("#confirm-msg").textContent = msg;
    const ok = $("#confirm-ok");
    ok.textContent = (opts && opts.okText) || "Onayla";
    ok.classList.toggle("danger", !!(opts && opts.danger));
    $("#confirm-no").textContent = (opts && opts.noText) || "Vazgeç";
    _confirmResolve = resolve;
    ov.classList.add("open");
    ok.focus();
  });
}
(function _bindConfirm() {
  const ov = $("#confirm-ov");
  if (!ov) return;
  const done = v => {
    ov.classList.remove("open");
    const r = _confirmResolve; _confirmResolve = null;
    if (r) r(v);
  };
  $("#confirm-ok").onclick = () => done(true);
  $("#confirm-no").onclick = () => done(false);
  ov.addEventListener("click", e => { if (e.target === ov) done(false); });
  document.addEventListener("keydown", e => {
    if (!ov.classList.contains("open")) return;
    if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); done(false); }
    else if (e.key === "Enter") { e.preventDefault(); e.stopPropagation(); done(true); }
  }, true);
})();

// ---------- panel navigasyonu ----------
const SECTIONS = {
  chat: () => { closePanel(); $("#input").focus(); },
  sohbetler: () => renderSohbetler(),
  durum: () => renderDurum(), modeller: () => renderModeller(), medya: () => renderMedya(), projeler: () => renderProjeler(),
  ayarlar: () => renderAyarlar(), gunluk: () => renderGunluk(),
  karantina: () => renderKarantina(), yetenekler: () => renderYetenekler(),
  eserler: () => renderEserler(),
  profil: () => renderProfil(), bildirimler: () => renderBildirimler(),
  botlar: () => renderBotlar(), sosyal: () => renderSosyal(),
  isler: () => renderIsler(), terminal: () => renderTerminal(),
};
let activeSec = null;
// Son açılan bölüm — rail-collapse paneli geri açarken bunu hatırlar.
let _lastSec = null;
// Ürün profili gating — /api/profile'daki sections_hidden seti;
// 99-init.js doldurur, openSection gizli bölümü reddeder.
let _profileHidden = new Set();
// Panel çizim nesli: async render'lar geç tamamlanınca başka bölümün
// panelini ezmesin (M0 harness'inin yakaladığı yarış).
let _panelGid = 0;
function panelStart() { return ++_panelGid; }
function panelAlive(g) { return g === _panelGid; }

function openSection(name) {
  const render = SECTIONS[name];
  // S16/F1 — palet/eski bağlantılar artık var olmayan bölüm adları
  // çağırabilir; panel durumunu bozmadan güvenle reddet.
  if (typeof render !== "function") return false;
  if (_profileHidden.has(name)) return false;
  if (activeSec === name) { closePanel(); return true; }
  activeSec = name;
  _lastSec = name;
  // kullanım sıklığı + son-bölüm kalıcılığı (palet sıralaması ve
  // açılışta kaldığı yerden devam için)
  try {
    const u = JSON.parse(localStorage.getItem("jc_sec_usage") || "{}");
    u[name] = (u[name] || 0) + 1;
    localStorage.setItem("jc_sec_usage", JSON.stringify(u));
    localStorage.setItem("jc_last_sec",
      JSON.stringify({sec: name, open: true}));
  } catch (_) {}
  _panelGid++;   // bekleyen render'ları geçersiz kıl
  $$(".rail-btn[data-sec]").forEach(b =>
    b.classList.toggle("active", b.dataset.sec === name));
  $("#panel").classList.add("open");
  render();
  // N4 — boş panellere "ilk yapılacak 3 şey" önerisi
  if (typeof injectEmptyState === "function") {
    setTimeout(() => injectEmptyState(name), 120);
  }
  return true;
}
function closePanel() {
  activeSec = null;
  _panelGid++;
  // panel kapandı — açılışta geri açılmasın
  try {
    const ls = JSON.parse(localStorage.getItem("jc_last_sec") || "null");
    if (ls && ls.sec === _lastSec) {
      ls.open = false;
      localStorage.setItem("jc_last_sec", JSON.stringify(ls));
    }
  } catch (_) {}
  $$(".rail-btn[data-sec]").forEach(b => b.classList.remove("active"));
  $("#panel").classList.remove("open");
}
