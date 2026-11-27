"""Çalışma konumu güven sınıflandırması (docs/16).

Konum sınıfı eylemin yapılacağı klasörün risk düzeyini belirler.
Sınıf otomatik önerilir; kullanıcı görebilir. Serbest mod bile sistem ve
finans sınıflarının üstüne çıkamaz.
"""

from __future__ import annotations

import os
import re

from .finance import is_finance_path
from .model import LocationClass

# Windows sistem/program konumları — değişiklikler açık onay ister.
_WINDOWS_SYSTEM_DIRS: tuple[str, ...] = (
    "windows", "program files", "program files (x86)", "programdata",
    "$recycle.bin", "system volume information", "perflogs", "recovery",
)
_WINDOWS_PROTECTED_FILES: tuple[str, ...] = (
    "bootmgr", "pagefile.sys", "hiberfil.sys", "swapfile.sys",
)

# Linux/Unix sistem konumları — platform çekirdeği koruması.
_LINUX_SYSTEM_DIRS: tuple[str, ...] = (
    "/etc", "/usr", "/bin", "/sbin", "/var", "/boot", "/lib",
    "/lib64", "/opt", "/root", "/sys", "/proc", "/dev", "/run",
    "/etc/systemd", "/boot/efi", "/usr/lib/systemd",
)
_LINUX_PACKAGE_CONFIG: tuple[str, ...] = (
    "/etc/apt", "/etc/dnf", "/etc/yum", "/etc/pacman", "/etc/systemd",
    "/etc/init.d", "/etc/cron", "/etc/ssh", "/etc/ssl",
)

# Kişisel/kritik alan sezgisi — korunmalı proje sınıfı.
_PROTECTED_NAME_RE = re.compile(
    r"(yedek|backup|arsiv|archive|kisisel|kişisel|private|gizli|secret|"
    r"\.ssh|\.gnupg|\.aws|credentials|parola|sifre|şifre|wallet|cuzdan|cüzdan)",
    re.IGNORECASE,
)


# Kullanıcı tanımlı korumalı klasörler — ayarlar `policy.critical_dirs`
# üzerinden beslenir; bu klasörlerde yazma/silme/komut onay ister.
EXTRA_PROTECTED_DIRS: list[str] = []


def set_extra_protected(dirs: list[str]) -> None:
    global EXTRA_PROTECTED_DIRS
    EXTRA_PROTECTED_DIRS = [_norm(d) for d in dirs if d and d.strip()]


def _norm(path: str) -> str:
    p = path.strip().strip('"').replace("/", "\\")
    # UNC ve sürücü harfini küçült: C:\Windows\... -> c:\windows\...
    return os.path.normcase(os.path.normpath(p))


def classify_location(path: str | None) -> tuple[LocationClass, str]:
    """Yolu güven sınıfına atar. (sınıf, eşleşen kural) döndürür."""
    if not path:
        return LocationClass.NORMAL, "empty-path"

    norm = _norm(path)
    lower = norm.lower().replace("\\", "/")

    # 1) Finans — hiçbir koşulda gevşetilemez, en yüksek öncelik.
    hit, rule = is_finance_path(norm)
    if hit:
        return LocationClass.FINANCE, rule

    # 2) Linux platform çekirdeği (çift önyükleme/WSL/uzak bağlantı dahil)
    posix = "/" + lower.replace("\\", "/").lstrip("/")
    for d in _LINUX_SYSTEM_DIRS:
        if posix == d or posix.startswith(d + "/"):
            return LocationClass.PLATFORM_CORE, f"linux-system:{d}"
    for d in _LINUX_PACKAGE_CONFIG:
        if posix == d or posix.startswith(d + "/"):
            return LocationClass.PLATFORM_CORE, f"linux-config:{d}"
    if re.match(r"^/[a-z]+/[^/]+$", posix) and posix.split("/")[2] in {
        "etc", "usr", "bin", "sbin", "var", "boot", "root", "opt",
    }:
        return LocationClass.PLATFORM_CORE, "linux-root-area"

    # 3) Windows sistem alanları
    parts = [p for p in re.split(r"[\\/]", lower) if p]
    if parts and len(parts) == 1 and re.fullmatch(r"[a-z]:", parts[0]):
        return LocationClass.SYSTEM, "drive-root"
    for d in _WINDOWS_SYSTEM_DIRS:
        needle = d.replace("/", "\\")
        if f"\\{needle}\\" in f"\\{norm}\\" or norm.endswith(f"\\{needle}"):
            return LocationClass.SYSTEM, f"windows-system:{d}"
    name = parts[-1] if parts else ""
    if name.lower() in _WINDOWS_PROTECTED_FILES:
        return LocationClass.SYSTEM, f"system-file:{name}"
    if name.lower() == "ntuser.dat" or name.lower().startswith("ntuser"):
        return LocationClass.SYSTEM, f"registry-hive:{name}"

    # 4) Kullanıcı tanımlı korumalı klasörler
    for d in EXTRA_PROTECTED_DIRS:
        if norm == d or norm.startswith(d + "\\"):
            return LocationClass.PROTECTED, f"user-critical:{d}"

    # 5) Korumalı proje sezgisi
    if _PROTECTED_NAME_RE.search(norm):
        return LocationClass.PROTECTED, "protected-name-pattern"

    return LocationClass.NORMAL, "default"
