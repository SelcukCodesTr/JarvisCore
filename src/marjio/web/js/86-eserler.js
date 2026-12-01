// Eserler paneli — data/artifacts deposunun UI'ı (Claude Artifacts
// karşılığı). Liste + detay (önizleme/düzenleme/sürümler/silme).

const _ART_KIND = {
  markdown: ["📝", "#8ab4f8"], html: ["🌐", "#e8a0bf"],
  code: ["💻", "#a8d8a8"], text: ["📄", "#9aa0a6"],
  slides: ["📊", "#f0b35e"]};
let _artSel = null;          // açık eser id
let _artSelTs = 0;           // son görüntüleme zamanı — bayat
                            // canvas bağlamı sohbete sızmasın
let _artView = "preview";    // preview | edit | version
let _artVer = null;          // görüntülenen sürüm no (null = güncel)
let _artSlide = 0;           // slayt görünümü sayfa no
let _artSlides = null;       // ayrıştırılmış slaytlar
let _artPick = null;         // canvas'tan seçilen element
let _artPickBound = false;   // postMessage dinleyicisi kuruldu mu

function _artIcon(kind) {
  const [ic, col] = _ART_KIND[kind] || _ART_KIND.text;
  return `<span style="color:${col}">${ic}</span>`;
}

function _artTime(ts) {
  return ts ? new Date(ts * 1000).toLocaleString("tr-TR",
    {day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit"})
    : "—";
}

// slides içeriği: JSON [{title,bullets,notes}] ya da '---'/'# ' bölmeli md
function _artSlidesOf(content) {
  try {
    let d = JSON.parse(content);
    if (d && !Array.isArray(d)) d = d.slides || [];
    if (Array.isArray(d) && d.length && typeof d[0] === "object")
      return d.slice(0, 60);
  } catch (e) { /* md yedeği */ }
  return String(content || "").split(/\n\s*-{3,}\s*\n|\n(?=#\s)/)
    .map(p => p.trim()).filter(Boolean).map(p => {
      const lines = p.split("\n").map(l => l.trim()).filter(Boolean);
      let title = "", body = lines;
      if (lines[0] && lines[0].startsWith("#")) {
        title = lines[0].replace(/^#+\s*/, ""); body = lines.slice(1);
      } else if (lines[0]) { title = lines[0].slice(0, 80); body = lines.slice(1); }
      const bullets = body.filter(l => /^[-*•]\s/.test(l))
        .map(l => l.replace(/^[-*•]\s*/, ""));
      return {title: title || "Slayt", bullets: (bullets.length ? bullets : body).slice(0, 12), notes: ""};
    }).slice(0, 60);
}

// html eserine görsel düzenleyici enjekte et (sandbox iframe →
// postMessage). Tek tıkla seçim (sohbette düzenlet), çift tıkla
// metin düzenleme, sürükleme = taşıma (CSS `translate` — GSAP
// transform'unu ezmez), sağ-alt 26px köşe = boyutlandırma.
// Her kayıt artedit → PUT → yeni sürüm.
function _artCanvasDoc(content) {
  // Kendini iyileştirme: daha önce kaydedilmiş sürümlere editör
  // script'i gömülebilir (artpick/artedit içeren <script>) — enjekte
  // etmeden temizle, yoksa her açılışta editör çoğalır.
  let html = String(content || "")
    .replace(/<script\b[^>]*>[\s\S]*?(?:artpick|artedit)[\s\S]*?<\/script\s*>/gi, "");
  const picker = `<script data-marjio-ed>(function(){
var MARK='data-marjio-ed';
if(!document.querySelector('style['+MARK+']')){
 var st=document.createElement('style');st.setAttribute(MARK,'');
 st.textContent='*{cursor:crosshair!important} :hover{outline:2px dashed #8ab4f8!important}';
 (document.head||document.documentElement).appendChild(st);}
var sels=[],drag=null,moved=false,skipClick=false,editing=null;
var undoSt=[],redoSt=[];
var gv=null,gh=null,bar=null;
function Z(){return parseFloat(document.body.style.zoom)||1;}
// ── işlem-bazlı undo/redo — DOM reload YOK; GSAP/animasyonlar ve
// scroll konumu korunur. Her op {label,u(),r()} taşır.
function pushOp(label,u,r){
 undoSt.push({label:label,u:u,r:r});
 if(undoSt.length>30)undoSt.shift();
 redoSt=[];}
function doUndo(){var op=undoSt.pop();if(!op)return;
 try{op.u();}catch(e){}saveHtml();}
function doRedo(){var op=redoSt.pop();if(!op)return;
 try{op.r();}catch(e){}saveHtml();}
function tr(el){var p=(el.style.translate||'').split(' ');
 return[parseFloat(p[0])||0,parseFloat(p[1])||0];}
function setTr(el,x,y){el.style.translate=x+'px '+y+'px';}
function paint(el,on,col){el.style.outline=on?
 '2px solid '+(col||'#f0b35e'):'';}
function clearSel(){sels.forEach(function(el){paint(el,false);});
 sels=[];hideBar();}
function isUI(t){return t&&t.closest&&t.closest('[data-marjio-ui]');}
function saveHtml(){
 sels.forEach(function(el){el.style.outline='';});
 var c=document.documentElement.cloneNode(true);
 c.querySelectorAll('['+MARK+']').forEach(function(n){n.remove();});
 parent.postMessage({type:'artedit',
  html:'<!DOCTYPE html>\\n'+c.outerHTML},'*');}
function sendPick(el){parent.postMessage({type:'artpick',
 tag:el.tagName.toLowerCase(),id:el.id||'',
 cls:String(el.className||'').slice(0,80),
 text:(el.textContent||'').trim().slice(0,120),
 html:(el.outerHTML||'').slice(0,600)},'*');}
// seçim araç çubuğu — DOM-seviyesi işlemler (gerçek layout değişimi)
function hideBar(){if(bar)bar.style.display='none';}
function showBar(){
 if(!bar){bar=document.createElement('div');
  bar.setAttribute(MARK,'');bar.setAttribute('data-marjio-ui','');
  bar.style.cssText='position:fixed;z-index:2147483647;display:none;'+
   'gap:3px;background:rgba(20,22,28,.94);border:1px solid #3c4043;'+
   'border-radius:8px;padding:4px;font:12px system-ui';
  bar.innerHTML=
   '<button data-a="up" title="Onceki kardes">⤒</button>'+
   '<button data-a="dn" title="Sonraki kardes">⤓</button>'+
   '<button data-a="cp" title="Kopyala">⧉</button>'+
   '<button data-a="bake" title="Gorsel kaymayi duzene isle (margin)">📌</button>'+
   '<button data-a="del" title="Sil">🗑</button>'+
   '<button data-a="x" title="Secimi birak">✕</button>';
  bar.querySelectorAll('button').forEach(function(b){
   b.style.cssText='background:none;border:0;color:#e8eaed;'+
    'cursor:pointer;padding:2px 7px;font-size:13px';
   b.onclick=function(){barAct(b.dataset.a);};});
  (document.body||document.documentElement).appendChild(bar);}
 if(!sels.length){hideBar();return;}
 var r=sels[0].getBoundingClientRect();
 bar.style.display='flex';
 bar.style.left=Math.max(4,r.left)+'px';
 bar.style.top=(r.top>44?r.top-38:r.bottom+4)+'px';}
function barAct(a){
 var el=sels.length===1?sels[0]:null;
 if(a==='x'){clearSel();return;}
 if(!el)return;
 var par=el.parentNode;
 if(a==='up'){var pv=el.previousElementSibling;
  if(!pv)return;
  var nx=el.nextSibling;
  par.insertBefore(el,pv);
  pushOp('onceki',
   function(){par.insertBefore(el,nx);},
   function(){par.insertBefore(el,pv);});
  saveHtml();
 }else if(a==='dn'){var nv=el.nextElementSibling;
  if(!nv)return;
  var nx2=el.nextSibling;
  par.insertBefore(el,nv.nextSibling);
  pushOp('sonraki',
   function(){par.insertBefore(el,nx2);},
   function(){par.insertBefore(el,nv.nextSibling);});
  saveHtml();
 }else if(a==='cp'){var cl=el.cloneNode(true);
  par.insertBefore(cl,el.nextSibling);
  pushOp('kopya',function(){cl.parentNode&&cl.remove();},
   function(){par.insertBefore(cl,el.nextSibling);});
  saveHtml();
 }else if(a==='bake'){
  // translate → margin: gorsel kayma gercek akıs duzenine donusur
  var rec=sels.map(function(el){var t=tr(el);
   return{el:el,ot:el.style.translate||'',nt:'',
    oml:el.style.marginLeft||'',nml:'',
    omt:el.style.marginTop||'',nmt:'',tx:t[0],ty:t[1]};});
  rec.forEach(function(r){var el=r.el;
   var ml=parseFloat(el.style.marginLeft)||0;
   var mt=parseFloat(el.style.marginTop)||0;
   r.nml=(ml+r.tx)+'px';r.nmt=(mt+r.ty)+'px';r.nt='';
   el.style.marginLeft=r.nml;el.style.marginTop=r.nmt;
   el.style.translate='';});
  pushOp('yerles',
   function(){rec.forEach(function(r){r.el.style.translate=r.ot;
    r.el.style.marginLeft=r.oml;r.el.style.marginTop=r.omt;});},
   function(){rec.forEach(function(r){r.el.style.translate=r.nt;
    r.el.style.marginLeft=r.nml;r.el.style.marginTop=r.nmt;});});
  saveHtml();
 }else if(a==='del'){
  var nx3=el.nextSibling;
  el.remove();
  pushOp('sil',function(){par.insertBefore(el,nx3);},
   function(){el.remove();});
  sels=[];hideBar();saveHtml();
 }}
function mkGuide(v){var d=document.createElement('div');
 d.setAttribute(MARK,'');d.setAttribute('data-marjio-ui','');
 d.setAttribute('data-g',v?'v':'h');
 d.style.cssText='position:fixed;z-index:2147483647;pointer-events:none;'+
  'background:#f0b35e;display:none;'+(v?'left:0;top:0;bottom:0;width:1px;'
  :'top:0;left:0;right:0;height:1px;');
 document.body.appendChild(d);return d;}
gv=document.querySelector('div[data-g="v"]')||mkGuide(true);
gh=document.querySelector('div[data-g="h"]')||mkGuide(false);
function hideGuides(){gv.style.display='none';gh.style.display='none';}
function collectGuides(){
 var v=[],h=[],all=document.querySelectorAll('body *'),n=0;
 for(var i=0;i<all.length&&n<600;i++){var el=all[i],ok=true;
  for(var j=0;j<sels.length;j++){var s=sels[j];
   if(s===el||s.contains(el)||el.contains(s)){ok=false;break;}}
  if(!ok)continue;n++;
  var r=el.getBoundingClientRect();
  v.push(r.left,r.left+r.width/2,r.right);
  h.push(r.top,r.top+r.height/2,r.bottom);}
 return {v:v,h:h};}
function bestSnap(edges,guides,d){
 var bv=d,bl=-1,bd=7;
 for(var i=0;i<edges.length;i++)for(var j=0;j<guides.length;j++){
  var want=guides[j]-edges[i],diff=Math.abs(want-d);
  if(diff<bd){bd=diff;bv=want;bl=guides[j];}}
 return {d:bv,line:bl};}
document.addEventListener('click',function(e){
 if(isUI(e.target))return;
 if(skipClick){skipClick=false;return;}
 e.preventDefault();e.stopPropagation();
 if(editing)return;
 var el=e.target;
 if(e.shiftKey){var i=sels.indexOf(el);
  if(i>=0){paint(el,false);sels.splice(i,1);}
  else{paint(el,true);sels.push(el);}
  sendPick(el);showBar();return;}
 clearSel();paint(el,true);sels=[el];sendPick(el);showBar();
},true);
document.addEventListener('dblclick',function(e){
 if(isUI(e.target)||editing)return;
 e.preventDefault();e.stopPropagation();
 var el=e.target,oldHtml=el.innerHTML;
 el.contentEditable='true';el.focus();
 var r=document.createRange();r.selectNodeContents(el);
 var s=getSelection();s.removeAllRanges();s.addRange(r);
 editing=el;el.style.outline='3px solid #7ee2a8';
 el.addEventListener('blur',function h(){
  el.removeEventListener('blur',h);
  el.contentEditable='false';el.style.outline='';
  var nw=el.innerHTML;editing=null;
  if(nw!==oldHtml)pushOp('metin',
   function(){el.innerHTML=oldHtml;},
   function(){el.innerHTML=nw;});
  saveHtml();
 },{once:true});
},true);
// grup bbox — coklu secimde de kılavuz snap calisir
function groupBBox(){
 var l=1e9,t=1e9,r=-1e9,b=-1e9;
 sels.forEach(function(s){var q=s.getBoundingClientRect();
  l=Math.min(l,q.left);t=Math.min(t,q.top);
  r=Math.max(r,q.right);b=Math.max(b,q.bottom);});
 return{l:l,c:(l+r)/2,r:r,t:t,m:(t+b)/2,b:b};}
// ── reparenting: surukleme sirasinda baska konteynere birakma ──
// INLINE etiketler kap olamaz; el zincirinde yukari ilk blok
// seviychesi host olur. Secimle iliskili dugumler (kendisi,
// atasi, torunu) hedef OLAMAZ.
var INLINE={a:1,span:1,b:1,i:1,em:1,strong:1,code:1,label:1,
 small:1,sub:1,sup:1,u:1,s:1,mark:1,abbr:1,cite:1,q:1,time:1};
function dropHostAt(x,y){
 var h=document.elementFromPoint(x,y);
 if(!h||!sels.length)return null;
 var s=sels[0];
 if(h===s||s.contains(h))return null;
 var el=h,host=null;
 while(el&&el!==document.documentElement){
  if(el===s||s.contains(el)||el.contains(s))return null;
  var tag=el.tagName.toLowerCase();
  if(!INLINE[tag]&&el!==document.body){host=el;break;}
  el=el.parentNode;
 }
 if(!host)host=document.body;
 // ayni ebeveyn = reparent degil, sadece cevrili tasima
 if(host===s.parentNode)return null;
 return host;}
// mousedown oncesi stil anlik goruntusu — undo icin eski degerler
function styleSnap(list){return list.map(function(el){
 return{el:el,
  translate:el.style.translate||'',width:el.style.width||'',
  height:el.style.height||'',boxSizing:el.style.boxSizing||''};});}
function styleApply(list){return function(){
 list.forEach(function(s){s.el.style.translate=s.translate;
  s.el.style.width=s.width;s.el.style.height=s.height;
  s.el.style.boxSizing=s.boxSizing;});};}
document.addEventListener('mousedown',function(e){
 if(!sels.length||editing||isUI(e.target))return;
 moved=false;
 var z=Z(),k=1/z;
 var pre=styleSnap(sels);
 if(sels.length===1){
  var s=sels[0],r=s.getBoundingClientRect();
  var corner=e.clientX>r.right-26&&e.clientY>r.bottom-26;
  var t=(s.style.translate||'').split(' ');
  s.style.pointerEvents='none';   // dropHostAt alttaki elementi gorsun
  drag={mode:corner?'resize':'move',ox:e.clientX,oy:e.clientY,
        bx:parseFloat(t[0])||0,by:parseFloat(t[1])||0,
        base:{l:r.left,c:r.left+r.width/2,r:r.right,
              t:r.top,m:r.top+r.height/2,b:r.bottom},
        guides:corner?null:collectGuides(),
        w:r.width,h:r.height,z:z,k:k,el:s,pre:pre};
 }else{
  var bases=sels.map(function(s){var t=(s.style.translate||'')
   .split(' ');return{el:s,bx:parseFloat(t[0])||0,
   by:parseFloat(t[1])||0};});
  drag={mode:'multi',ox:e.clientX,oy:e.clientY,bases:bases,
        base:groupBBox(),guides:collectGuides(),z:z,k:k,pre:pre};
 }
},true);
document.addEventListener('mousemove',function(e){
 if(!drag)return;
 var dx=e.clientX-drag.ox,dy=e.clientY-drag.oy;
 if(Math.abs(dx)+Math.abs(dy)>3)moved=true;
 if(!moved)return;
 var k=drag.k;
 if(drag.guides&&(drag.mode==='move'||drag.mode==='multi')){
  var sx=bestSnap([drag.base.l,drag.base.c,drag.base.r],
                  drag.guides.v,dx);
  var sy=bestSnap([drag.base.t,drag.base.m,drag.base.b],
                  drag.guides.h,dy);
  dx=sx.d;dy=sy.d;
  if(sx.line>=0){gv.style.display='block';gv.style.left=sx.line+'px';}
  else gv.style.display='none';
  if(sy.line>=0){gh.style.display='block';gh.style.top=sy.line+'px';}
  else gh.style.display='none';
 }
 if(drag.mode==='move'){
  setTr(drag.el,drag.bx+dx*k,drag.by+dy*k);
  // reparent adayı — imlecin altındaki ilk blok konteyner
  var dh=dropHostAt(e.clientX,e.clientY);
  if(dh!==drag.dropHost){
   if(drag.dropHost)paint(drag.dropHost,false);
   drag.dropHost=dh;
   if(dh)paint(dh,true,'#7ee2a8');
  }
 }else if(drag.mode==='resize'){
  var s2=drag.el;
  s2.style.width=Math.max(24,(drag.w+dx)*k)+'px';
  s2.style.height=Math.max(24,(drag.h+dy)*k)+'px';
  s2.style.boxSizing='border-box';
 }else{
  drag.bases.forEach(function(b){
   setTr(b.el,b.bx+dx*k,b.by+dy*k);});
 }
},true);
document.addEventListener('mouseup',function(){
 if(!drag)return;
 hideGuides();
 if(moved&&sels.length){
  skipClick=true;
  if(drag.mode==='move'&&drag.dropHost){
   // GERÇEK REPARENT — DOM'da baska konteynere tasinir,
   // cevrili translate sifirlanir (dogal konuma oturur)
   var s=drag.el,host=drag.dropHost;
   if(drag.dropHost)paint(drag.dropHost,false);
   var par=s.parentNode,nx=s.nextSibling;
   var pt=s.style.translate||'';
   s.style.pointerEvents='';
   host.appendChild(s);
   s.style.translate='';
   pushOp('tasi',
    function(){if(par)par.insertBefore(s,nx);s.style.translate=pt;},
    function(){host.appendChild(s);s.style.translate='';});
   saveHtml();
  }else{
   var post=styleSnap(sels);
   var preFn=styleApply(drag.pre),postFn=styleApply(post);
   pushOp('surukle',preFn,postFn);
   if(drag.el)drag.el.style.pointerEvents='';
   saveHtml();
  }
 }
 if(drag&&drag.el)drag.el.style.pointerEvents='';
 drag=null;moved=false;
},true);
document.addEventListener('keydown',function(e){
 if(editing)return;
 var tag=(document.activeElement||{}).tagName||'';
 if(tag==='INPUT'||tag==='TEXTAREA')return;
 var mod=e.ctrlKey||e.metaKey;
 if(mod&&e.key.toLowerCase()==='z'&&!e.shiftKey){
  e.preventDefault();doUndo();return;}
 if(mod&&(e.key.toLowerCase()==='y'||
    (e.shiftKey&&e.key.toLowerCase()==='z'))){
  e.preventDefault();doRedo();return;}
 if((e.key==='Delete'||e.key==='Backspace')&&sels.length){
  e.preventDefault();
  var rec=sels.map(function(el){return{el:el,
   par:el.parentNode,next:el.nextSibling};});
  rec.forEach(function(r){r.el.remove();});
  sels=[];hideBar();
  pushOp('sil',
   function(){rec.forEach(function(r){
    if(r.par)r.par.insertBefore(r.el,r.next);});},
   function(){rec.forEach(function(r){r.el.remove();});});
  saveHtml();return;}
 // ok tuslari — 1px (shift 10px) gorsel kaydirma
 if(['ArrowLeft','ArrowRight','ArrowUp','ArrowDown'].includes(e.key)
    &&sels.length&&!mod){
  e.preventDefault();
  var st=e.shiftKey?10:1,dx=0,dy=0,z=Z();
  if(e.key==='ArrowLeft')dx=-st;else if(e.key==='ArrowRight')dx=st;
  else if(e.key==='ArrowUp')dy=-st;else dy=st;
  var pre=styleSnap(sels);
  sels.forEach(function(el){var t=tr(el);
   setTr(el,t[0]+dx/z,t[1]+dy/z);});
  var post=styleSnap(sels);
  pushOp('ok',styleApply(pre),styleApply(post));
  saveHtml();
 }
},true);
if(!document.querySelector('div[data-marjio-ui][data-zui]')){
var ui=document.createElement('div');
ui.setAttribute(MARK,'');ui.setAttribute('data-marjio-ui','');
ui.setAttribute('data-zui','');
ui.style.cssText='position:fixed;right:8px;bottom:8px;z-index:2147483647;'+
 'display:flex;gap:3px;background:rgba(20,22,28,.92);border:1px solid #3c4043;'+
 'border-radius:8px;padding:4px;font:11px system-ui';
ui.innerHTML='<button data-z="o" title="Uzaklastir" style="background:none;border:0;color:#e8eaed;cursor:pointer;padding:2px 7px">−</button>'+
 '<button data-z="r" title="Sifirla" style="background:none;border:0;color:#9aa0a6;cursor:pointer;padding:2px 7px">100%</button>'+
 '<button data-z="i" title="Yakinlastir" style="background:none;border:0;color:#e8eaed;cursor:pointer;padding:2px 7px">+</button>';
ui.querySelectorAll('button').forEach(function(b){
 b.onclick=function(){
  var z=parseFloat(document.body.style.zoom)||1;
  if(b.dataset.z==='o')z=Math.max(.4,z*.85);
  else if(b.dataset.z==='i')z=Math.min(2.5,z*1.18);
  else z=1;
  document.body.style.zoom=z;
  ui.querySelector('[data-z="r"]').textContent=Math.round(z*100)+'%';
 };});
(document.body||document.documentElement).appendChild(ui);
}})();</script>`;
  if (/<\/body>/i.test(html)) return html.replace(/<\/body>/i, picker + "</body>");
  return html + picker;
}

function _artBindPick() {
  if (_artPickBound) return;
  _artPickBound = true;
  window.addEventListener("message", ev => {
    const m = ev.data;
    if (!m || activeSec !== "eserler") return;
    if (m.type === "artedit" && m.html && _artSel) {
      // Doğrudan düzenleme — iframe'den gelen tam HTML yeni sürüm olur
      api(`/api/artifacts/${_artSel}`, {method: "PUT",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({content: m.html,
                              note: "tuvalde doğrudan düzenleme"})})
        .then(r => { if (r && r.ok !== false) renderEserler(); });
      return;
    }
    if (m.type !== "artpick") return;
    _artPick = m;
    const box = $("#art-pickbar");
    if (!box) return;
    const sel = m.id ? `#${m.id}` : m.cls ? "." + m.cls.split(/\s+/)[0] : m.tag;
    box.innerHTML = `<div style="display:flex;gap:6px;align-items:center;
      font-size:11.5px;background:var(--bg);border:1px solid var(--accent);
      border-radius:8px;padding:6px 8px">
      <span>🎯 <b>&lt;${escapeHtml(m.tag)}&gt;</b>
      ${escapeHtml(sel)} — “${escapeHtml((m.text||'').slice(0,60))}”</span>
      <button id="art-pick-go" style="font-size:11px">Sohbette düzenle</button>
      <button id="art-pick-x" style="font-size:11px">✕</button></div>`;
    box.style.display = "";
    $("#art-pick-go").onclick = () => {
      const a = _artSel;
      const instr = `Eser ${a} içindeki ${sel} elementini düzenle — ` +
        `istenen değişiklik: `;
      $("#input").value = instr;
      $("#input").focus();
      box.style.display = "none";
    };
    $("#art-pick-x").onclick = () => { box.style.display = "none"; };
  });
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
          <button id="art-tpl" style="font-size:11px"
            title="Hazır web şablonu kur">🧩 Şablon</button>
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
        el.onclick = () => { _artSel = el.dataset.id; _artSelTs = Date.now(); _artView = "preview"; _artVer = null; renderEserler(); });
    }
    $("#art-new").onclick = artNewForm;
    $("#art-tpl").onclick = tplPicker;
  } catch (e) {
    p.innerHTML = `<div class="panel-section">Liste alınamadı: ${escapeHtml(String(e))}</div>`;
  }
}

// Şablon seçici — data/templates kataloğu; seçilen şablon aktif
// projenin köküne tek tıkla kurulur (chat'teki '#project-select').
async function tplPicker() {
  let items = [];
  try {
    const d = await api("/api/templates");
    items = d.templates || [];
  } catch (e) {
    toast("Şablon listesi alınamadı: " + e); return;
  }
  const sel = $("#project-select");
  const projId = sel?.value || "";
  const projName = sel?.selectedOptions?.[0]?.textContent?.trim() || "";
  const ov = document.createElement("div");
  ov.style.cssText = "position:fixed;inset:0;z-index:9998;" +
    "background:rgba(10,12,16,.9);display:flex;align-items:center;" +
    "justify-content:center;padding:24px;box-sizing:border-box";
  const close = () => ov.remove();
  ov.innerHTML = `
    <div style="background:var(--bg,#14171c);border:1px solid var(--border,#2a2f36);
      border-radius:12px;max-width:860px;width:100%;max-height:80vh;
      overflow-y:auto;padding:18px">
      <div style="display:flex;align-items:center;margin-bottom:4px">
        <b style="flex:1">🧩 Web şablonları</b>
        <button id="tpl-x" style="margin-left:10px">✕</button>
      </div>
      <div style="font-size:11.5px;color:var(--text-dim);margin-bottom:12px">
        Hedef proje: <b style="color:var(--text)">${projId
          ? escapeHtml(projName || projId) : "— seçili değil —"}</b>
        ${projId ? "" : "&nbsp;· önce üst bardan proje seç"}
      </div>
      <div id="tpl-grid" style="display:grid;gap:10px;
        grid-template-columns:repeat(auto-fill,minmax(240px,1fr))">
        ${items.map(t => `
        <div style="border:1px solid var(--border,#2a2f36);border-radius:10px;
          padding:12px;display:flex;flex-direction:column;gap:6px">
          <b style="font-size:13px">${escapeHtml(t.title)}</b>
          <small style="color:var(--text-dim)">${escapeHtml(t.desc)}<br>
          ${escapeHtml(t.use)} · ${t.pages} sayfa · ${t.source}</small>
          <button class="tpl-inst" data-id="${escapeHtml(t.id)}"
            ${projId ? "" : "disabled"}
            style="margin-top:auto;font-size:11.5px">Projeye kur</button>
        </div>`).join("")}
      </div>
    </div>`;
  document.body.appendChild(ov);
  ov.querySelector("#tpl-x").onclick = close;
  ov.onclick = e => { if (e.target === ov) close(); };
  ov.querySelectorAll(".tpl-inst").forEach(b => b.onclick = async () => {
    b.disabled = true;
    // Çakışmada otomatik -2/-3 soneki dene (en fazla 3 deneme).
    for (let attempt = 0; attempt < 3; attempt++) {
      const name = attempt === 0 ? "" :
        `${b.dataset.id.split("/").pop()}-${attempt + 1}`;
      try {
        const r = await api(
          `/api/templates/${encodeURIComponent(b.dataset.id)}/install`,
          {method: "POST", headers: {"Content-Type": "application/json"},
           body: JSON.stringify({project_id: projId, name})});
        const err = apiErr(r);
        if (err) {
          if (String(err).includes("zaten var") && attempt < 2) continue;
          toast("Kurulamadı: " + err);
          b.disabled = false; b.textContent = "Projeye kur";
          return;
        }
        toast(`✓ ${b.dataset.id} → ${r.path}`);
        close();
        return;
      } catch (e) {
        toast("Hata: " + e);
        b.disabled = false; b.textContent = "Projeye kur";
        return;
      }
    }
    b.disabled = false; b.textContent = "Projeye kur";
  });
}

function artNewForm() {
  const p = $("#panel");
  p.innerHTML = `
    <div class="panel-section">
      <div style="display:flex;gap:8px;margin-bottom:10px">
        <button id="art-back">‹ Geri</button>
        <b style="flex:1;align-self:center">Yeni eser</b>
      </div>
      <label style="font-size:11px;color:var(--text-dim)">Başlık</label>
      <input id="art-title" placeholder="örn. Ürün tanıtım sayfası"
        style="width:100%;margin:3px 0 10px">
      <label style="font-size:11px;color:var(--text-dim)">Tür</label>
      <select id="art-kind" style="width:100%;margin:3px 0 4px">
        <option value="markdown">📝 Markdown — belge, rapor, not</option>
        <option value="html">🌐 HTML — sayfa, tasarım, mini uygulama</option>
        <option value="slides">📊 Slaytlar — sunum (JSON veya --- bölmeli)</option>
        <option value="code">💻 Kod — snippet, script</option>
        <option value="text">📄 Düz metin</option>
      </select>
      <div id="art-kind-hint" style="font-size:10.5px;color:var(--text-dim);
        margin-bottom:8px;min-height:14px"></div>
      <label style="font-size:11px;color:var(--text-dim)">İçerik</label>
      <textarea id="art-content" rows="14" style="width:100%;margin-top:3px"
        placeholder="İçerik…"></textarea>
      <div style="display:flex;align-items:center;margin-top:8px;gap:10px">
        <button id="art-save">Oluştur</button>
        <span id="art-count" style="font-size:10.5px;color:var(--text-dim)"></span>
      </div>
      <div style="font-size:10.5px;color:var(--text-dim);margin-top:8px">
        💡 Hazır tasarımla başlamak için liste ekranındaki
        <b>🧩 Şablon</b> düğmesini kullan — site iskeletini projene kurar.
      </div>
    </div>`;
  const hints = {
    markdown: "Başlık (#), liste (-), kalın (**), kod (`) desteklenir; önizlemede zengin görünür.",
    html: "Tam HTML belgesi yaz — sandbox'lı önizlemede canlı görünür; tuval ile tıkla-düzenle de çalışır.",
    slides: "Her slayt için '---' ile ayır; ilk satır '# Başlık', alt satırlar '- madde'.",
    code: "Düz kod metni — sözdizimi vurgulaması yok, önizleme <pre> gösterir.",
    text: "Biçimlendirmesiz düz metin."};
  const kindSel = $("#art-kind"), hintEl = $("#art-kind-hint"),
        ta = $("#art-content"), cnt = $("#art-count");
  const upd = () => {
    hintEl.textContent = hints[kindSel.value] || "";
    cnt.textContent = `${ta.value.length.toLocaleString("tr-TR")} kr`;
  };
  kindSel.onchange = upd; ta.oninput = upd; upd();
  $("#art-back").onclick = () => { _artSel = null; renderEserler(); };
  $("#art-save").onclick = async () => {
    const title = $("#art-title").value.trim() || "eser";
    const kind = $("#art-kind").value;
    const content = $("#art-content").value;
    const btn = $("#art-save"); btn.disabled = true;
    btn.textContent = "Oluşturuluyor…";
    const r = await api("/api/artifacts", {method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({title, kind, content})});
    const err = apiErr(r);
    if (err) { toast("Oluşturulamadı: " + err); btn.disabled = false; btn.textContent = "Oluştur"; return; }
    _artSel = r.id; _artSelTs = Date.now(); _artView = "preview"; _artVer = null;
    renderEserler();
  };
}

// Tam ekran sunum modu — ←/→/tıkla gezinme, Esc kapat
function _artPresent() {
  const slides = _artSlides || [];
  if (!slides.length) return;
  let i = 0, dir = 1;
  if (!document.getElementById("ap-anim")) {
    const st = document.createElement("style");
    st.id = "ap-anim";
    st.textContent =
      "@keyframes apInR{from{opacity:0;transform:translateX(46px)}" +
      "to{opacity:1;transform:none}}" +
      "@keyframes apInL{from{opacity:0;transform:translateX(-46px)}" +
      "to{opacity:1;transform:none}}" +
      "#ap-body{animation-duration:.28s;animation-timing-function:ease-out}";
    document.head.appendChild(st);
  }
  const ov = document.createElement("div");
  ov.style.cssText = "position:fixed;inset:0;z-index:9999;" +
    "background:#0b0e14;color:#e8eaed;display:flex;" +
    "flex-direction:column;align-items:center;justify-content:center";
  const onKey = e => {
    if (e.key === "Escape") { cleanup(); return; }
    if (e.key === "ArrowRight" || e.key === " " || e.key === "PageDown") {
      e.preventDefault(); go(1);
    } else if (e.key === "ArrowLeft" || e.key === "PageUp") {
      e.preventDefault(); go(-1);
    }
  };
  const cleanup = () => {
    window.removeEventListener("keydown", onKey);
    ov.remove();
  };
  const go = d => {
    if (d > 0 && i < slides.length - 1) { i++; dir = 1; render(); }
    else if (d < 0 && i > 0) { i--; dir = -1; render(); }
  };
  const render = () => {
    const s = slides[i] || {};
    ov.innerHTML = `
      <button id="ap-x" style="position:absolute;top:14px;right:16px;
        background:none;border:1px solid #3c4043;color:#9aa0a6;
        border-radius:6px;padding:4px 12px;cursor:pointer">✕ Esc</button>
      <div style="position:absolute;top:14px;left:16px;font-size:12px;
        color:#5f6368">${i + 1} / ${slides.length}</div>
      <div id="ap-body" style="max-width:880px;padding:0 48px;
        text-align:center;animation-name:${dir > 0 ? "apInR" : "apInL"}">
        <div style="font-size:34px;font-weight:700;margin-bottom:26px;
          line-height:1.25">${escapeHtml(s.title || "")}</div>
        <ul style="list-style:none;padding:0;margin:0;font-size:20px;
          line-height:2.1;text-align:left;display:inline-block">
        ${(s.bullets || []).map(b =>
          `<li>• ${escapeHtml(String(b))}</li>`).join("")}
        </ul>
        ${s.notes ? `<div style="margin-top:30px;font-size:14px;
          color:#80868b;font-style:italic">📝 ${escapeHtml(s.notes)}</div>` : ""}
      </div>
      <div style="position:absolute;bottom:16px;font-size:11.5px;
        color:#5f6368">← → gezin · sol/sağ tık geri/ileri · Esc kapat</div>`;
    ov.querySelector("#ap-x").onclick = cleanup;
    ov.onclick = e => {
      if (e.target.closest("#ap-x")) return;
      // Sol üçte = geri, gerisi = ileri
      go(e.clientX < window.innerWidth / 3 ? -1 : 1);
    };
  };
  window.addEventListener("keydown", onKey);
  document.body.appendChild(ov);
  render();
}

// Tam ekran eser önizlemesi — dar panelde 380px'e hapsolmuş HTML
// eserlerini viewport'a yakın alanda açar; cihaz genişliği
// geçişi (masaüstü/tablet/mobil) responsive kontrol sağlar.
// iframe sandbox + editör enjeksiyonu aynı kalır — tuval
// düzenlemesi tam ekranda da çalışır (postMessage aynı window'a gider).
function _artFullscreen(content, title) {
  const ov = document.createElement("div");
  ov.style.cssText = "position:fixed;inset:0;z-index:9999;" +
    "background:rgba(10,12,16,.92);display:flex;flex-direction:column;" +
    "padding:14px 18px;box-sizing:border-box";
  let width = "100%";
  const cleanup = () => {
    window.removeEventListener("keydown", onKey);
    ov.remove();
  };
  const onKey = e => { if (e.key === "Escape") cleanup(); };
  const render = () => {
    const w = width === "100%" ? "100%" : width;
    const align = width === "100%" ? "stretch" : "center";
    ov.innerHTML = `
      <div style="display:flex;gap:8px;align-items:center;
        margin-bottom:10px;flex-wrap:wrap">
        <b style="color:#e8eaed;font-size:14px;flex:1;overflow:hidden;
          text-overflow:ellipsis;white-space:nowrap"
          title="${escapeHtml(title || "")}">⤢ ${escapeHtml(title || "Eser")}</b>
        ${[["100%", "🖥 Masaüstü"], ["768px", "📱 Tablet"],
           ["390px", "📱 Mobil"]].map(([w, l]) =>
          `<button data-w="${w}" style="font-size:11.5px;padding:4px 10px;
            border-radius:6px;cursor:pointer;border:1px solid #3c4043;
            background:${width === w ? "#8ab4f8" : "transparent"};
            color:${width === w ? "#1a1a1a" : "#9aa0a6"}">${l}</button>`
        ).join("")}
        <button id="af-x" style="font-size:11.5px;padding:4px 12px;
          border-radius:6px;cursor:pointer;border:1px solid #3c4043;
          background:transparent;color:#9aa0a6">✕ Esc</button>
      </div>
      <div style="flex:1;display:flex;justify-content:${align};
        overflow:hidden">
        <iframe sandbox="allow-scripts"
          srcdoc="${escapeHtml(_artCanvasDoc(content))}"
          style="width:${w};height:100%;border:none;border-radius:10px;
            background:#fff;box-shadow:0 4px 24px rgba(0,0,0,.5)"></iframe>
      </div>`;
    ov.querySelector("#af-x").onclick = cleanup;
    ov.querySelectorAll("[data-w]").forEach(b => b.onclick = () => {
      width = b.dataset.w; render();
    });
  };
  window.addEventListener("keydown", onKey);
  document.body.appendChild(ov);
  render();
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
  _artSlides = null; _artSlide = 0;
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

  if (a.kind === "slides" && _artSlides == null)
    _artSlides = _artSlidesOf(a.content || "");
  const previewHtml = () => {
    if (a.kind === "html") {
      _artBindPick();
      return `<div id="art-pickbar" style="display:none;margin-bottom:6px"></div>
        <iframe sandbox="allow-scripts" srcdoc="${escapeHtml(_artCanvasDoc(content))}"
        style="width:100%;height:min(62vh,560px);border:1px solid var(--border);
        border-radius:8px;background:#fff"></iframe>
        <div style="font-size:10.5px;color:var(--text-dim);margin-top:4px">
        🎨 Tuval: tıkla/shift+tıkla seç · sürükle taşı (kılavuzlu) ·
        başka kutunun üstüne bırak = taşı (yeşil) · köşe boyutlandır ·
        📌 kaymayı margin'e işle · ⤒⤓⧉🗑 araç çubuğu · ok tuşları ·
        Ctrl+Z/Ctrl+Y geri-al/yinele</div>`;
    }
    if (a.kind === "slides") {
      const sl = (_artSlides || [])[Math.min(_artSlide, (_artSlides || []).length - 1)] || {};
      const n = (_artSlides || []).length;
      return `<div style="background:var(--bg);border:1px solid var(--border);
        border-radius:8px;padding:18px;min-height:300px">
        <div style="font-size:11px;color:var(--text-dim);margin-bottom:6px">
        Slayt ${_artSlide + 1} / ${n}</div>
        <div style="font-size:20px;font-weight:700;margin-bottom:12px">
        ${escapeHtml(sl.title || "")}</div>
        <ul style="margin:0;padding-left:20px;font-size:14px;line-height:1.8">
        ${(sl.bullets || []).map(b => `<li>${escapeHtml(String(b))}</li>`).join("")}
        </ul>
        ${sl.notes ? `<div style="margin-top:14px;font-size:11.5px;
          color:var(--text-dim);border-top:1px dashed var(--border);
          padding-top:8px">📝 ${escapeHtml(sl.notes)}</div>` : ""}
        <div style="display:flex;gap:8px;margin-top:14px">
          <button id="art-prev" ${_artSlide <= 0 ? "disabled" : ""}>‹ Önceki</button>
          <button id="art-next" ${_artSlide >= n - 1 ? "disabled" : ""}>Sonraki ›</button>
          <button id="art-present">▶ Sunum</button>
          <span style="align-self:center;font-size:11px;color:var(--text-dim)">
          ${n} slayt</span></div></div>`;
    }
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
        ${a.kind === "html" ? `<button id="art-full"
          style="font-size:11px" title="Tam ekran önizleme + cihaz genişliği">⤢ Büyüt</button>` : ""}
        <button id="art-del" style="font-size:11px;margin-left:auto">🗑 Sil</button>
      </div>
      <div style="display:flex;gap:4px;margin-bottom:8px;flex-wrap:wrap;
        align-items:center">
        <span style="font-size:10.5px;color:var(--text-dim)">Dışa aktar:</span>
        ${["md","html","page","docx","pdf","pptx"].map(f =>
          `<a href="/api/artifacts/${a.id}/export?format=${f}"
            style="font-size:10.5px;color:var(--accent);text-decoration:none;
            border:1px solid var(--border);border-radius:6px;padding:1px 7px"
            title="${f} olarak indir">${f}</a>`).join("")}
        <button id="art-link" style="font-size:10.5px;margin-left:auto"
          title="Paylaşılabilir bağlantıyı kopyala">🔗 Bağlantı</button>
      </div>
      <div id="art-body"></div>
      <div id="art-vers" style="margin-top:10px"></div>
    </div>`;

  const body = $("#art-body");
  const versBox = $("#art-vers");
  const showPreview = () => {
    _artView = "preview";
    body.innerHTML = previewHtml();
    const pv = $("#art-prev"), nx = $("#art-next"),
          pr = $("#art-present");
    if (pv) pv.onclick = () => { _artSlide--; showPreview(); };
    if (nx) nx.onclick = () => { _artSlide++; showPreview(); };
    if (pr) pr.onclick = _artPresent;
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
  const fullBtn = $("#art-full");
  if (fullBtn) fullBtn.onclick = () =>
    _artFullscreen(content, a.title);
  const linkBtn = $("#art-link");
  if (linkBtn) linkBtn.onclick = async () => {
    const url = `${location.origin}/eser/${_artSel}`;
    try {
      await navigator.clipboard.writeText(url);
      toast("Bağlantı kopyalandı — bu cihazda ve aynı ağda açılabilir");
    } catch (e) {
      prompt("Bağlantı:", url);
    }
  };
  $("#art-del").onclick = async () => {
    if (!await uiConfirm(`"${a.title}" eseri silinsin mi?`, {danger: true})) return;
    await api(`/api/artifacts/${_artSel}`, {method: "DELETE"});
    _artSel = null; renderEserler();
  };
  showVersions();
}
