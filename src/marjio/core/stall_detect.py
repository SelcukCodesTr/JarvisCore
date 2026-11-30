"""Anlamsal duraksama dedektörü — regex kalıpları yerine bge-m3
embedding benzerliği ile istek/yanıt sınıflandırması.

Neden: regex dedektörler modelin söz-verme KALIPLARINA bağlıydı; her
yeni kalıpta kaçıyordu ("kontrol edeyim", plan+"oluşturuyorum:").
Anlamsal sınıflandırma "mail at" ile "şu adrese test gönder"i aynı
kovaya koyar — kalıp ezberi yok, doğal dil anlaşılırlığı ölçülür.

Altyapı: ``embeddings.embedder`` (bge-m3, port 8086, CPU-only) —
semantik bellek için zaten çalışan servis. ``_embed`` çağrısı YALNIZCA
/health 200 iken yapılır; aksi halde None döner ve çağıran regex
yoluna düşer (regresyon yok — dedektör eskisi gibi çalışır).
"""

from __future__ import annotations

import math
import time
import urllib.request

_PORT = 8086
_HEALTH_TTL = 10.0
_health = {"ts": 0.0, "ok": False}

# İstek tarafı — kullanıcının NE istediği. "action" = dünya-eylemi
# (dosya/sistem/web/hesap — araç gerekir), "question"/"chat"/
# "write_text" = metin cevabı meşru teslimat.
_REQUEST_PROTOS: dict[str, list[str]] = {
    "action": [
        "şu dosyaları oluştur",
        "ornek.kullanici@example.com adresine mail gönder",
        "proje klasörünü analiz et",
        "siteye gir ve bakiyemi göster",
        "bu kodu düzelt ve test et",
        "şu dosyayı indir",
        "yeni klasör oluştur",
        "listedeki işleri yap",
        "ayarları güncelle",
        "bu scripti çalıştır",
        "değişiklikleri kaydet",
        "okunmamış maillerimi listele",
        "şu klasördeki dağınık dosyaları toparla",
        "bugünkü hareketleri kontrol et ve raporla",
        "şu siteyi ziyaret edip içeriğini çıkar",
        "bu resmi düzenle",
        "veritabanını yedekle",
        "toplantı notlarını dosyaya yaz",
        "şu komutu terminalde çalıştır",
        "dosyaları başka klasöre taşı",
        "bu hatayı gider ve doğrula",
        "şu adrese bildirim gönder",
        "ayarları varsayılana döndür",
        "projeyi derle ve hataları göster",
    ],
    "question": [
        "bu hata neden oluşuyor",
        "nasıl yapılır anlat",
        "hangi model daha iyi",
        "bu ne işe yarar",
        "fark nedir açıkla",
        "kaç dosya var",
        "tavsiye verir misin",
        "örnek ver",
        "neden çalışmıyor",
        "nedir bu özellik",
        "bunu yapabilir misin",
        "mail atabilir misin",
        "mümkün mü bu",
        "yapabilir misin",
        "bu kod ne yapıyor",
        "hangi yöntemi kullanmalıyım",
        "sonuç ne olacak",
        "neden böyle davrandı",
        "hangi ayarı değiştirmeliyim",
        "bu durumda ne önerirsin",
        "aklıma bir şey takıldı soracağım",
        "açıklar mısın bu konuyu",
        "fiyatı ne kadar",
        "kaç dakika sürer",
        "neden hata verdi",
        "bu doğru mu",
    ],
    "chat": [
        "selam nasılsın",
        "seni kim yaptı",
        "teşekkürler",
        "bugün ne var",
        "görüşürüz",
        "iyi geceler",
        "nasıl hissediyorsun",
        "merhaba",
        "selam",
        "naber",
        "nasılsın",
        "iyi günler",
        "tamamdır",
        "anladım",
        "süper",
        "harika",
        "iyi akşamlar",
        "biraz sessizlik oldu ama buradayım",
        "model adı ne",
        "hangi modeldesin",
        "kendini tanıt",
        "bugün hava nasıl",
        "saate bakar mısın",
        "kahve molası veriyorum",
        "devam edelim mi",
    ],
    "write_text": [
        "bir hikaye yaz",
        "şiir yaz",
        "özetle bu metni",
        "bir plan hazırla",
        "yol haritası çıkar",
        "slogan üret",
        "konuşma metni yaz",
        "mail taslağı hazırla",
        "başlık öner",
        "bana bir liste çıkar",
        "bir makale yaz",
        "eposta metni hazırla",
        "kısa bir özet çıkar",
        "şarkı sözü yaz",
        "kapak yazısı hazırla",
        "bu konu hakkında kompozisyon yaz",
        "renk paleti öner",
        "isim öner bana",
        "bir sunum metni oluştur",
        "hikaye devam ettir",
        "bu listeyi maddeler halinde yaz",
        "taslak metin hazırla",
        "bir proje fikri anlat",
        "günlük yazısı yaz",
    ],
}

# Yanıt tarafı — turun NASIL bittiği. "promise"/"plan" = söz/planla
# kapanış (araçsızken duraksama), "result" = teslimat raporu,
# "question_back" = netleştirme sorusu (eylem isteğinde bile meşru
# tur sonu — "kime göndereyim?").
_REPLY_PROTOS: dict[str, list[str]] = {
    "promise": [
        "tamam şimdi yapıyorum",
        "hemen başlıyorum",
        "adım adım ilerleyeceğim",
        "önce kontrol edeyim",
        "hazırlayacağım",
        "şimdi oluşturuyorum",
        "inceliyorum",
        "araştırıyorum",
        "hallediyorum",
        "sonuçlandırıyorum",
        "bakıyorum hemen",
        "şimdi bakıyorum",
        "kontrol ediyorum",
        "birazdan hallederim",
        "hemen ilgileniyorum",
        "şu anda yapıyorum",
        "inceleyip dönüyorum",
        "bekle biraz bakıyorum",
        "şimdi hallediyorum",
        "sırayla yapacağım",
        "işe başlıyorum",
        "tamam bakıyorum",
        "gidiyorum bakıyorum",
        "çalıştırıyorum şimdi",
    ],
    "plan": [
        "adım 1: dosyaları listele",
        "plan şu şekilde ilerleyecek",
        "aşama 1: analiz",
        "önce şunu yapacağım sonra",
        "adım adım gideceğiz",
        "sıralı olarak: 1. 2. 3.",
        "yapılacaklar: önce şunu",
        "adım 1 tamam adım 2",
        "şöyle ilerleyeceğim",
        "önce şunu, ardından bunu yapacağım",
        "adımlarım şöyle olacak",
        "1. adım: inceleme",
        "önce analiz edeceğim, sonra",
        "sırasıyla gideceğiz",
        "planım şu",
        "aşamalar halinde ilerleyeceğim",
        "önce bir bakacağım sonra karar",
        "sırayla: önce şunu sonra",
        "yapılacaklar listesi",
        "şu aşamaları takip edeceğim",
        "önce kontrol, sonra uygulama",
        "birkaç adımda halledeceğim",
        "şöyle yapacağım: 1)",
        "plan şu",
        "aşama aşama gideceğim",
    ],
    "result": [
        "tamamlandı",
        "işte sonuç",
        "3 dosya oluşturdum",
        "gönderildi",
        "yazıldı",
        "bulunanlar:",
        "bitti",
        "sonuç olarak",
        "hazır",
        "dosya oluşturuldu",
        "işlem tamam",
        "başarıyla gönderildi",
        "sonuçlar aşağıda",
        "şunları buldum",
        "yaptım, işte",
        "tamam, oluşturdum",
        "analiz sonucu",
        "dosya bulunamadı",
        "hata oluştu çünkü",
        "işte rapor",
        "sonuçları listeledim",
        "şöyle oldu",
        "tamamdır",
        "hazır, kontrol et",
        "şu dosyayı yazdım",
        "gönderdim",
        "liste şu şekilde",
        "yaptım",
        "sonuç:",
    ],
    "question_back": [
        "hangisini tercih edersin",
        "belirtir misin",
        "devam edeyim mi",
        "hangi dosyayı",
        "kime göndereyim",
        "onaylıyor musun",
        "ne yapmamı istersin",
        "hangi adres",
        "nasıl yardımcı olabilirim",
        "bir şey mi var",
        "neyi kastettin",
        "hangi dosyayı düzenleyeyim",
        "hangi klasöre",
        "neyi yapmamı istersiniz",
        "hangi modeli kullanayım",
        "başka bir şey ister misin",
        "nasıl devam edeyim",
        "ne demek istedin",
        "hangi seçeneği istersin",
        "bunu mu demek istedin",
        "sorun nedir",
        "ne lazım",
        "hangi formatta",
        "ne zaman istersin",
        "nerede kaydedeyim",
        "kaç tane istiyorsun",
        "hangi gün olsun",
        "nasıl bir isim verelim",
    ],
}

# Benzerlik eşikleri — altında/belirsizken None → regex fallback.
_MIN_SCORE = 0.35
_MIN_MARGIN = 0.02
_REPLY_TAIL = 1500  # yanıt sınıflandırması sonda odaklı (kapanış
                    # sinyali sondadır; uzun teslimat ortada kaybolur)

# Sınıf başına prototip vektörleri — sınıflandırma max-cosine
# (en yakın prototip) ile yapılır; centroid ortalaması farklı
# anlamlı prototipleri bulandırıp margin'leri eziyordu.
_proto_vecs: dict[str, dict[str, list[list[float]]]] = {}


def _embedder_ready() -> bool:
    """Embed sunucusu gerçekten hazır mı? (model yüklü = /health 200).
    Port açık ama model yüklenirken 503 döner — o durumda embed
    çağrısı anlamsız; kısa TTL ile cache'lenir."""
    now = time.time()
    if now - _health["ts"] < _HEALTH_TTL:
        return _health["ok"]
    ok = False
    try:
        with urllib.request.urlopen(
                f"http://127.0.0.1:{_PORT}/health", timeout=1.5) as r:
            ok = r.status == 200
    except Exception:  # noqa: BLE001
        ok = False
    _health["ts"] = now
    _health["ok"] = ok
    return ok


def _embed(texts: list[str]) -> list[list[float]] | None:
    """Hazır embedder'a batch embedding; değilse None (çağıran
    regex yoluna düşer). Sunucuyu biz BAŞLATMAYIZ — arşiv işçisi
    zaten her mesajda ısıtır; soğuksa bu tur regex ile yetinir."""
    if not texts or not _embedder_ready():
        return None
    try:
        from marjio.core import embeddings  # noqa: PLC0415
        return embeddings.embedder.embed(list(texts))
    except Exception:  # noqa: BLE001
        return None


def _protos_for(kind: str
                ) -> dict[str, list[list[float]]] | None:
    """Sınıf başına prototip vektör listesi (tek batch embed ile
    üretilir, süreç boyu cache'lenir)."""
    cached = _proto_vecs.get(kind)
    if cached is not None:
        return cached
    protos = _REQUEST_PROTOS if kind == "request" else _REPLY_PROTOS
    texts = [p for ps in protos.values() for p in ps]
    vecs = _embed(texts)
    if vecs is None or len(vecs) != len(texts):
        return None
    out: dict[str, list[list[float]]] = {}
    i = 0
    for label, ps in protos.items():
        out[label] = vecs[i:i + len(ps)]
        i += len(ps)
    _proto_vecs[kind] = out
    return out


def _cosine(a: list[float], b: list[float]) -> float:
    dot = na = nb = 0.0
    for x, y in zip(a, b):
        dot += x * y
        na += x * x
        nb += y * y
    return dot / (math.sqrt(na) * math.sqrt(nb)) if na and nb else 0.0


def classify(text: str, kind: str = "request"
             ) -> tuple[str, float, float] | None:
    """Metin → (en iyi etiket, skor, margin). Embed yoksa/belirsizse
    None. ``kind``: 'request' | 'reply'."""
    t = (text or "").strip()
    if not t:
        return None
    pv = _protos_for(kind)
    if pv is None:
        return None
    if kind == "reply" and len(t) > _REPLY_TAIL:
        t = t[-_REPLY_TAIL:]
    vecs = _embed([t[:4000]])
    if not vecs:
        return None
    v = vecs[0]
    # max-pool: sınıf skoru = en yakın prototiple cosine
    ranked = sorted(
        ((max(_cosine(v, p) for p in ps), label)
         for label, ps in pv.items()),
        reverse=True)
    (s1, l1), (s2, l2) = ranked[0], ranked[1]
    return l1, s1, s1 - s2


def is_action_request(text: str) -> bool:
    """İstek güvenilir biçimde 'action' sınıfında mı? (embed yoksa
    False — çağıran regex yedeğine düşer)."""
    cls = classify(text, "request")
    return bool(cls and cls[0] == "action"
                and cls[1] >= _MIN_SCORE and cls[2] >= _MIN_MARGIN)


def _confident(cls: tuple[str, float, float] | None) -> bool:
    return (cls is not None and cls[1] >= _MIN_SCORE
            and cls[2] >= _MIN_MARGIN)


def semantic_verdict(user_text: str, reply_text: str,
                     exec_total: int) -> str | None:
    """Tur sonu kararı: 'nudge' | 'ok' | None.

    None = karar verilemedi → çağıran regex dedektörlerine düşer.
    'nudge' = aynı turda düzeltme notu ver (mevcut ack-nudge akışı).
    """
    req = classify(user_text, "request")
    if req is None or not _confident(req):
        return None
    req_label = req[0]

    rep = classify(reply_text, "reply")
    rep_label = rep[0] if rep else "unknown"
    rep_ok = _confident(rep)

    if exec_total == 0:
        if req_label == "action":
            # Eylem isteği + araç yok: tek meşru kapanış netleştirme
            # sorusu ("kime göndereyim?"). Söz/plan/sonuç iddiası —
            # hatta 'result' bile (kanıtsız teslimat iddiası) — nudge.
            if rep_ok and rep_label == "question_back":
                return "ok"
            return "nudge"
        # Metin işi (soru/sohbet/yazı): araçsız tur meşru; yalnızca
        # bariz söz-vaadi ("şimdi kontrol edeyim" deyip susmak)
        # duraksamadır. Plan yapısı açıklamanın parçası olabilir —
        # metin işinde plan'a nudge YOK.
        if rep_ok and rep_label == "promise":
            return "nudge"
        return "ok"

    # Araçlar çalıştı: yanıt sınıflandırması belirsizse regex
    # promise dedektörüne düş (eski davranış korunur); eminse
    # "şimdi yapıyorum" her istekte, plan-kapanışı yalnızca eylem
    # isteğinde duraksamadır ("plan hazırla" gibi metin işinde
    # plan teslimattır).
    if not rep_ok:
        return None
    if rep_label == "promise":
        return "nudge"
    if req_label == "action" and rep_label == "plan":
        return "nudge"
    return "ok"


def _reset_cache() -> None:
    """Testler için — centroid/health cache'ini temizler."""
    _proto_vecs.clear()
    _health["ts"] = 0.0
    _health["ok"] = False

