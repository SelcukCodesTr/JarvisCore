"""Konum sınıflandırma testleri (docs/16)."""

import pytest

from jarviscore.policy.locations import classify_location
from jarviscore.policy.model import LocationClass


class TestNormalProjects:
    @pytest.mark.parametrize("path", [
        r"C:\Users\kullanici\projects\saas-app",
        r"D:\work\web-site\src",
        "C:/Users/selcu/Desktop/yeni-proje",
        r"C:\JarvisCore",
    ])
    def test_normal_project(self, path):
        cls, _ = classify_location(path)
        assert cls == LocationClass.NORMAL, f"{path} -> {cls}"


class TestSystemLocations:
    @pytest.mark.parametrize("path", [
        r"C:\Windows\System32",
        r"C:\Windows",
        r"C:\Program Files\App",
        r"C:\Program Files (x86)\Tool",
        r"C:\ProgramData\App",
        r"C:\pagefile.sys",
        r"C:\Users\kullanici\ntuser.dat",
        "C:\\",
    ])
    def test_windows_system(self, path):
        cls, rule = classify_location(path)
        assert cls == LocationClass.SYSTEM, f"{path} -> {cls} ({rule})"


class TestPlatformCore:
    @pytest.mark.parametrize("path", [
        "/etc/nginx/nginx.conf",
        "/usr/lib/systemd/system/foo.service",
        "/boot/efi/EFI",
        "/var/lib/docker",
        "/etc/apt/sources.list",
        "/root/.ssh",
        "/home/selcu/proje",   # normal linux projesi sistem değil
    ])
    def test_linux_locations(self, path):
        cls, _ = classify_location(path)
        if path == "/home/selcu/proje":
            assert cls == LocationClass.NORMAL
        else:
            assert cls == LocationClass.PLATFORM_CORE, f"{path} -> {cls}"


class TestProtectedLocations:
    @pytest.mark.parametrize("path", [
        r"C:\Users\kullanici\yedekler\proje-2025",
        r"D:\arsiv\kisisel-notlar",
        r"C:\Users\kullanici\.ssh",
        r"C:\Users\kullanici\private\keys",
        r"C:\secret-backup",
    ])
    def test_protected(self, path):
        cls, _ = classify_location(path)
        assert cls == LocationClass.PROTECTED, f"{path} -> {cls}"


class TestFinanceLocations:
    @pytest.mark.parametrize("path", [
        r"C:\Users\kullanici\Belgeler\banka",
        r"D:\finans\vergi",
        r"C:\kripto-cuzdan",
        "C:/muhasebe/2026",
        r"C:\Users\kullanici\faturalar",
    ])
    def test_finance_class(self, path):
        cls, rule = classify_location(path)
        assert cls == LocationClass.FINANCE, f"{path} -> {cls}"

    def test_finance_beats_everything(self):
        # Finans anahtar kelimesi + sistem dizini birleşimi bile finans kalır
        cls, _ = classify_location(r"C:\Windows\Temp\banka-test")
        assert cls == LocationClass.FINANCE
