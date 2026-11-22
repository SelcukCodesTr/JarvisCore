// JarvisCore web arayuzu — index.html'den bolunen modul.
// Klasik script: ust seviye let/const/fonksiyonlar dosyalar
// arasinda global kapsamda paylasilir; yukleme sirasi onemli.

let stickBottom = true;
function ctxMenu(x, y, items) {
  hideCtxMenu();
  const m = document.getElementById("ctx-menu");
  m.innerHTML = items.map((it, i) => it.sep
    ? '<div class="ctx-sep"></div>'
    : `<div class="ctx-item${it.danger ? " danger" : ""}" data-i="${i}">
        ${it.icon ? `<span>${it.icon}</span>` : ""}<span>${escapeHtml(it.label)}</span></div>`).join("");
  m.querySelectorAll(".ctx-item").forEach(el => el.onclick = () => {
    hideCtxMenu();
    const it = items[+el.dataset.i];
    if (it && it.fn) it.fn();
  });
  m.classList.add("open");
  const r = m.getBoundingClientRect();
  m.style.left = Math.min(x, innerWidth - r.width - 8) + "px";
  m.style.top = Math.min(y, innerHeight - r.height - 8) + "px";
}
function hideCtxMenu() {
  const m = document.getElementById("ctx-menu");
  if (m) m.classList.remove("open");
}
let toastHistory = [];
function toast(html, ms = 7000) {
  const tmp = document.createElement("div");
  tmp.innerHTML = html;
  toastHistory.push({t: tmp.textContent.trim().replace(/\s+/g, " ").slice(0, 140),
                     ts: Date.now()});
  if (toastHistory.length > 15) toastHistory.shift();
  const t = document.createElement("div");
  t.className = "jc-toast";
  t.innerHTML = html;
  t.style.cursor = "pointer";
  t.onclick = () => { t.classList.add("out"); setTimeout(() => t.remove(), 300); };
  $("#toast-stack").appendChild(t);
  setTimeout(() => { if (t.isConnected) { t.classList.add("out"); setTimeout(() => t.remove(), 300); } }, ms);
  return t;
}

// video işi bitiş bildirimi (os_notifications ayarı)
