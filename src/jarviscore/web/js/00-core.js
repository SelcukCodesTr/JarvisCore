// JarvisCore web arayuzu — index.html'den bolunen modul.
// Klasik script: ust seviye let/const/fonksiyonlar dosyalar
// arasinda global kapsamda paylasilir; yukleme sirasi onemli.

const $ = s => document.querySelector(s);
const $$ = s => document.querySelectorAll(s);
const messages = $("#messages");
let appSettings = null;

async function api(path, opts) {
  const r = await fetch(path, opts);
  return r.json();
}

// API hata ayıklayıcı: FastAPI {detail} veya {ok:false,error} dönerse
// mesajı verir, yoksa null. api() HTTP hatasında throw etmez — mutlaka kontrol et.
function apiErr(r) {
  if (!r || typeof r !== "object") return null;
  if (r.ok === false) return r.error || r.reason || "bilinmeyen hata";
  if (r.detail) return typeof r.detail === "string" ? r.detail : JSON.stringify(r.detail);
  return null;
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
  profil: () => renderProfil(), bildirimler: () => renderBildirimler(),
  botlar: () => renderBotlar(), sosyal: () => renderSosyal(),
};
let activeSec = null;
// Panel çizim nesli: async render'lar geç tamamlanınca başka bölümün
// panelini ezmesin (M0 harness'inin yakaladığı yarış).
let _panelGid = 0;
function panelStart() { return ++_panelGid; }
function panelAlive(g) { return g === _panelGid; }

function openSection(name) {
  if (activeSec === name) { closePanel(); return; }
  activeSec = name;
  _panelGid++;   // bekleyen render'ları geçersiz kıl
  $$(".rail-btn[data-sec]").forEach(b =>
    b.classList.toggle("active", b.dataset.sec === name));
  $("#panel").classList.add("open");
  SECTIONS[name]();
  // N4 — boş panellere "ilk yapılacak 3 şey" önerisi
  if (typeof injectEmptyState === "function") {
    setTimeout(() => injectEmptyState(name), 120);
  }
}
function closePanel() {
  activeSec = null;
  _panelGid++;
  $$(".rail-btn[data-sec]").forEach(b => b.classList.remove("active"));
  $("#panel").classList.remove("open");
}
