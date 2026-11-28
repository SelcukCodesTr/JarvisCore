"""SSRF koruması — giden HTTP istekleri özel/ağ-içi adreslere
gitmemeli.

`fetch_url`, `/api/webfetch`, favicon proxy ve frameable kontrolü gibi
"kullanıcının verdiği URL'yi sunucu adına çek" yolları internete açık
olmamalı: `http://127.0.0.1:8765/api/...`, `http://192.168.1.1`,
`http://169.254.169.254` (bulut metadata) gibi hedefler ya kendi
API'mizi ya da LAN servislerini ifşa eder.

Uygulama: hostname çözülür; TÜM adresler genel (public) olmalı —
tek bir özel/loopback/link-local sonuç bile reddedilir (fail-closed).

Not: DNS çözümleme ile gerçek bağlantı arasında küçük bir
TOCTOU penceresi kalır (rebinding); yerel masaüstü uygulaması için
kabul edilebilir risk — tam koruma için bağlantı anında IP pinleme
gerekir, urllib bunu kolay vermez.
"""
from __future__ import annotations

import ipaddress
import socket
import urllib.parse


class SSRFError(ValueError):
    """Hedef adres özel/ağ-içi olarak sınıflandırıldı."""


def _host_of(url: str) -> str:
    host = urllib.parse.urlsplit(str(url or "").strip()).hostname or ""
    return host.strip("[]").lower()


def _is_public_ip(ip: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    # ipaddress.is_global özel/loopback/link-local'i eler ama multicast
    # (224.0.0.0/4) ve reserved blokları global sayar — ayrıca elenir.
    return bool(addr.is_global and not addr.is_multicast)


def check_url_public(url: str, *, resolver=None) -> None:
    """URL'nin hedefi genel ağda mı? Değilse SSRFError fırlatır.

    `resolver` testlerde sahte getaddrinfo enjekte etmek için.
    """
    host = _host_of(url)
    if not host:
        raise SSRFError("URL'de hostname yok")
    # Literal IP ise DNS'e gerek yok
    try:
        ipaddress.ip_address(host)
        literal = True
    except ValueError:
        literal = False
    if literal:
        if not _is_public_ip(host):
            raise SSRFError(
                f"Özel/ağ-içi adres engellendi: {host} "
                "(SSRF koruması)")
        return
    try:
        infos = (resolver or socket.getaddrinfo)(
            host, None, proto=socket.IPPROTO_TCP)
    except socket.gaierror as e:
        raise SSRFError(f"Hostname çözülemedi: {host} ({e})") from e
    addrs = {i[4][0] for i in infos}
    if not addrs:
        raise SSRFError(f"Hostname çözülemedi: {host}")
    bad = sorted(a for a in addrs if not _is_public_ip(a))
    if bad:
        raise SSRFError(
            f"Hostname özel/ağ-içi adrese çözülüyor: {host} → "
            f"{', '.join(bad[:3])} (SSRF koruması)")


def safe_fetch_url(url: str) -> str:
    """Kısayol: kontrolü yapıp URL'yi döndürür (zincirleme için)."""
    check_url_public(url)
    return str(url or "").strip()
