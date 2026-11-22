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

// ---------- panel navigasyonu ----------
const SECTIONS = {
  chat: () => { closePanel(); $("#input").focus(); },
  sohbetler: () => renderSohbetler(),
  durum: () => renderDurum(), modeller: () => renderModeller(), medya: () => renderMedya(), projeler: () => renderProjeler(),
  ayarlar: () => renderAyarlar(), gunluk: () => renderGunluk(),
  karantina: () => renderKarantina(), yetenekler: () => renderYetenekler(),
  profil: () => renderProfil(), bildirimler: () => renderBildirimler(),
  botlar: () => renderBotlar(),
};
let activeSec = null;

function openSection(name) {
  if (activeSec === name) { closePanel(); return; }
  activeSec = name;
  $$(".rail-btn[data-sec]").forEach(b =>
    b.classList.toggle("active", b.dataset.sec === name));
  $("#panel").classList.add("open");
  SECTIONS[name]();
}
function closePanel() {
  activeSec = null;
  $$(".rail-btn[data-sec]").forEach(b => b.classList.remove("active"));
  $("#panel").classList.remove("open");
}
