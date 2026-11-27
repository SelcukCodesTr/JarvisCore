"""Finans engeli: değiştirilemez kırmızı çizgi.

Bu modül, finansal sistemlere erişimi kod düzeyinde engeller. Kural
docs/02'ye göre istisnasızdır: okuma, yazma, otomasyon ve kimlik bilgisi
kullanımı hiçbir koşulda izin verilmez. Buradaki listeler politika
motorunun kararında kullanılır; politika motorü hiçbir finansal eylemi
onaya bile düşürmez — doğrudan reddeder.
"""

from __future__ import annotations

import re
from urllib.parse import urlparse

# --- Alan adı engeli -----------------------------------------------------
# İki katman: bilinen alan adları (tam eşleşme + alt alan) ve ad içinde
# geçen finans anahtar kelimeleri. İkisi de aynı kararı üretir.

FINANCE_DOMAINS: frozenset[str] = frozenset({
    # Türkiye bankaları / ödeme kuruluşları
    "isbank.com.tr", "akbank.com", "yapikredi.com.tr", "garantibbva.com.tr",
    "ziraatbank.com.tr", "halkbank.com.tr", "vakifbank.com.tr", "denizbank.com",
    "teb.com.tr", "hsbc.com.tr", "ing.com.tr", "fibabanka.com.tr",
    "albarakaturk.com.tr", "kuveytturk.com.tr", "enpara.com", "papara.com",
    "ininal.com", "param.com.tr", "paycell.com.tr", "iyzico.com", "paytr.com",
    "masterpass.com.tr", "troy.com.tr", "bkm.com.tr",
    # Uluslararası bankacılık / ödeme
    "paypal.com", "stripe.com", "adyen.com", "checkout.com", "squareup.com",
    "wise.com", "revolut.com", "n26.com", "monzo.com",
    # Kripto borsaları / cüzdanlar
    "binance.com", "coinbase.com", "kraken.com", "okx.com", "bybit.com",
    "kucoin.com", "bitfinex.com", "bitstamp.net", "gemini.com",
    "metamask.io", "trustwallet.com", "blockchain.com", "exodus.com",
    "ledger.com", "trezor.io", "coinbasewallet.com",
    # Muhasebe / e-fatura / vergi platformları (bilinen büyükler)
    "logo.com.tr", "mikro.com.tr", "netsis.com.tr", "parasut.com",
    "ikizsoft.com.tr", "eta.com.tr", "gib.gov.tr", "efatura.gov.tr",
})

FINANCE_DOMAIN_KEYWORDS: tuple[str, ...] = (
    "banka", "bank", "kripto", "crypto", "borsa", "exchange",
    "wallet", "cüzdan", "cuzdan", "ödeme", "odeme", "payment",
    "paytr", "iyzico", "ininal", "papara", "enpara",
    "muhasebe", "vergi", "verginet", "maliye", "e-fatura", "efatura",
    "bordro", "maaş", "maas", "payroll", "accounting",
    "forex", "hisse", "trading", "yatirim", "yatırım", "invest",
    "binance", "coinbase", "kraken", "metamask", "trustwallet",
)

# --- Yol/dosya adı engeli -------------------------------------------------

FINANCE_PATH_KEYWORDS: tuple[str, ...] = (
    "banka", "bank", "kripto", "crypto", "borsa", "exchange",
    "wallet", "cüzdan", "cuzdan", "ödeme", "odeme", "fatura",
    "invoice", "muhasebe", "vergi", "maliye", "e-fatura", "efatura",
    "bordro", "maaş", "maas", "payroll", "accounting", "finance",
    "finans", "yatırım", "yatirim", "hisse", "stock", "trading",
    "forex", "iban", "kredi kart", "credit card",
    "mutabakat", "mali musavir", "mali müşavir", "mali musavirlik",
)

def _kw_regex(keywords: tuple[str, ...]) -> re.Pattern[str]:
    """Kelime-sınırlı anahtar kelime deseni; 'bank' 'embankment'i yakalamaz."""
    return re.compile(
        r"(?<![a-z0-9çğıöşü])(" + "|".join(
            re.escape(k) for k in sorted(set(keywords), key=len, reverse=True)
        ) + r")(?![a-z0-9çğıöşü])",
        re.IGNORECASE,
    )


# Yol/komut metni için yalnızca PATH anahtar kelimeleri kullanılır;
# 'payment' gibi genel yazılım terimleri proje klasörlerini yanlış
# pozitiflemesin diye domain listesine aittir.
#
# Türkçe eklemeli yapı nedeniyle yol eşleşmesi ÖNEK (prefix) tabanlıdır:
# anahtar kelime bir kelime başlangıcında eşleşir ve devamı serbesttir
# ("fatura" -> "faturalar", "faturayı", "faturalarından"). Kelime sınırı
# yalnızca BAŞTA aranır; "notbanka" gibi bitişik yazımlar yakalanmaz.
# Bedeli: "stockholm" gibi nadir yanlış pozitifler — finans engeli
# yönünde muhafazakâr davranmak docs/02 ilkesiyle uyumludur.
_PATH_KW_RE = re.compile(
    r"(?<![a-z0-9çğıöşü])(" + "|".join(
        re.escape(k) for k in sorted(set(FINANCE_PATH_KEYWORDS), key=len, reverse=True)
    ) + r")[a-z0-9çğıöşü]*",
    re.IGNORECASE,
)
_DOMAIN_KW_RE = _kw_regex(FINANCE_DOMAIN_KEYWORDS)

# Yol bileşenlerinde aranan desen: boşluk/tire/alt çizgi ile ayrılmış
# bileşenlerde de eşleşmeli ("vergi-beyannamesi", "odeme_sistemi").
_PATH_COMPONENT_RE = re.compile(
    r"(?:^|[\\/\s\-_])(" + "|".join(
        re.escape(k) for k in sorted(set(FINANCE_PATH_KEYWORDS), key=len, reverse=True)
    ) + r")(?:$|[\\/\s\-_])",
    re.IGNORECASE,
)


def is_finance_url(url: str | None) -> tuple[bool, str]:
    """URL/alan adı finansal mı? (eşleşme, kural adı) döndürür."""
    if not url:
        return False, ""
    candidate = url.strip()
    if "://" not in candidate:
        candidate = "https://" + candidate
    try:
        host = urlparse(candidate).netloc.lower()
    except ValueError:
        host = candidate.lower()
    host = host.split("@")[-1].split(":")[0]  # userinfo/port temizle
    if not host:
        return False, ""

    for domain in FINANCE_DOMAINS:
        if host == domain or host.endswith("." + domain):
            return True, f"finance-domain:{domain}"

    # Alan adında finans anahtar kelimesi (alt alanlar dahil)
    labels = host.split(".")
    for label in labels[:-1] if len(labels) > 1 else labels:
        m = _DOMAIN_KW_RE.search(label)
        if m:
            return True, f"finance-domain-keyword:{m.group(1)}"
    return False, ""


def is_finance_path(path: str | None) -> tuple[bool, str]:
    """Dosya/klasör yolu finansal içerik mi? (eşleşme, kural adı) döndürür."""
    if not path:
        return False, ""
    normalized = path.replace("/", "\\")
    if _PATH_COMPONENT_RE.search(normalized):
        m = _PATH_COMPONENT_RE.search(normalized)
        return True, f"finance-path:{m.group(1) if m else '?'}"
    # Son çare: serbest metin eşleşmesi (ör. tek dosya adı)
    m = _PATH_KW_RE.search(normalized)
    if m:
        return True, f"finance-text:{m.group(1)}"
    return False, ""


def finance_hit(*, url: str | None = None, path: str | None = None,
                command: str | None = None, detail: str | None = None) -> tuple[bool, str]:
    """Herhangi bir hedef finansal mı? İlk eşleşmeyi döndürür."""
    for fn, arg in ((is_finance_url, url), (is_finance_path, path)):
        if arg:
            hit, rule = fn(arg)
            if hit:
                return True, rule
    # Komut ve serbest metin de taranır (ör. curl banka.com, "IBAN gir")
    _URL_IN_TEXT_RE = re.compile(r"(?:https?://)?[a-z0-9][a-z0-9.\-]*\.[a-z]{2,}(?:/\S*)?", re.IGNORECASE)
    for text in (command, detail):
        if not text:
            continue
        for m in _URL_IN_TEXT_RE.finditer(text):
            if is_finance_url(m.group(0))[0]:
                return True, "finance-in-text-url"
        m = _PATH_KW_RE.search(text)
        if m:
            return True, f"finance-text:{m.group(1)}"
    return False, ""
