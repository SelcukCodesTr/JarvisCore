"""Güvenlik regresyon testleri — SSRF, hassas-dosya okuma onayı,
/api/webfetch politika kapısı, connections.json DPAPI."""
import json
import socket

import pytest

from marjio.policy.engine import PolicyEngine
from marjio.policy.model import Action, ActionType, PermissionMode
from marjio.policy.ssrf import SSRFError, check_url_public


class TestSSRFGuard:
    """check_url_public — özel/ağ-içi hedefler her yolda engellenir."""

    @pytest.mark.parametrize("url", [
        "http://127.0.0.1:8765/api/status",
        "http://localhost:3000/",
        "http://10.0.0.5/internal",
        "http://192.168.1.1/admin",
        "http://169.254.169.254/latest/meta-data",
        "http://172.16.0.1/",
        "http://0.0.0.0/",
        "http://[::1]/",
        "http://[::ffff:127.0.0.1]/",
        "http://224.0.0.1/",
    ])
    def test_private_literals_blocked(self, url):
        with pytest.raises(SSRFError):
            check_url_public(url)

    def test_hostname_resolving_private_blocked(self):
        """Public görünen hostname özel IP'ye çözülürse engellenir
        (DNS rebinding'in ilk halkası)."""
        def fake_resolver(host, port, proto=None):
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "",
                     ("192.168.1.10", 0))]
        with pytest.raises(SSRFError, match="özel"):
            check_url_public("https://evil.example.com/x",
                             resolver=fake_resolver)

    def test_hostname_mixed_addrs_blocked(self):
        """Hem public hem private çözen hostname fail-closed."""
        def fake_resolver(host, port, proto=None):
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "",
                     ("93.184.216.34", 0)),
                    (socket.AF_INET, socket.SOCK_STREAM, 6, "",
                     ("10.1.2.3", 0))]
        with pytest.raises(SSRFError):
            check_url_public("https://mixed.example.com/",
                             resolver=fake_resolver)

    def test_public_hostname_allowed(self):
        def fake_resolver(host, port, proto=None):
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "",
                     ("93.184.216.34", 0))]
        check_url_public("https://ornek.com/sayfa",
                         resolver=fake_resolver)   # raise etmez

    def test_public_literal_allowed(self):
        check_url_public("https://1.1.1.1/dns-query")  # raise etmez

    def test_unresolvable_host_rejected(self):
        def dead(host, port, proto=None):
            raise socket.gaierror("yok")
        with pytest.raises(SSRFError):
            check_url_public("https://yokboyle.example/",
                             resolver=dead)


class TestSensitiveReadApproval:
    """READ_LOCAL hassas dosya adları her modda onay ister —
    prompt-injection ile .env/anahtar sessizce okunamaz."""

    @pytest.mark.parametrize("path", [
        r"C:\proje\.env",
        r"C:\proje\.env.production",
        r"C:\Users\x\.ssh\id_rsa",
        r"C:\Users\x\.ssh\id_ed25519",
        r"C:\certs\server.pem",
        r"C:\certs\bundle.pfx",
        r"C:\data\connections.json",
        r"C:\Users\x\AppData\ntuser.dat",
    ])
    def test_sensitive_requires_approval(self, path):
        e = PolicyEngine(PermissionMode.SERBEST)   # en gevşek mod bile
        d = e.evaluate(Action(type=ActionType.READ_LOCAL, path=path))
        assert d.requires_approval, f"{path} onaysız okundu"
        assert d.matched_rule == "sensitive-read"

    @pytest.mark.parametrize("path", [
        r"C:\proje\main.py",
        r"C:\proje\env_config.py",       # .env değil — normal dosya
        r"C:\proje\id_rsa.pub",          # açık anahtar sır değil
        r"C:\proje\environment.py",
        r"C:\proje\monkey.pem.txt",      # sonda değil
    ])
    def test_normal_files_unaffected(self, path):
        e = PolicyEngine(PermissionMode.SERBEST)
        d = e.evaluate(Action(type=ActionType.READ_LOCAL, path=path))
        assert not d.requires_approval, f"{path} yanlışlıkla onay istedi"

    def test_approval_override_cannot_disable(self):
        """Kullanıcı 'okuma onayı isteme' dese bile sensitive-read
        onaydan düşmez (5d, 5c'den sonra zorlar)."""
        e = PolicyEngine(PermissionMode.SERBEST)
        e.set_approval_overrides({ActionType.READ_LOCAL: False})
        d = e.evaluate(Action(type=ActionType.READ_LOCAL,
                              path=r"C:\x\.env"))
        assert d.requires_approval

    def test_approved_retry_passes(self):
        e = PolicyEngine(PermissionMode.KISITLI)
        d = e.evaluate(Action(type=ActionType.READ_LOCAL,
                              path=r"C:\x\.env", approved=True))
        assert d.allowed


class TestWebfetchPolicyGate:
    """/api/webfetch eskiden PolicyEngine'i tamamen atlıyordu —
    finans URL'leri ve mod kuralları artık uygulanır."""

    @pytest.fixture()
    def client(self):
        from fastapi.testclient import TestClient
        from marjio.server import app as srv
        from marjio.server.app import app
        # Model/ollama çağrısı gerektirmeyen salt-okur endpoint —
        # canlı sunucuya dokunmadan test et.
        return TestClient(app)

    def test_finance_url_blocked(self, client):
        r = client.post("/api/webfetch",
                        json={"url": "https://www.paypal.com/tr"})
        assert r.status_code == 403

    def test_private_url_returns_error_not_content(self, client):
        """SSRF: loopback'e giden istek içerik döndürmez."""
        r = client.post("/api/webfetch",
                        json={"url": "http://127.0.0.1:9/"})
        assert r.status_code == 200
        body = r.json()
        assert body.get("error"), "SSRF engeli hata döndürmeli"
        assert not body.get("text")

    def test_non_http_rejected_by_fetch(self, client):
        r = client.post("/api/webfetch",
                        json={"url": "file:///C:/Windows/win.ini"})
        # Şema reddi fetch_url içinde; politika da reddedebilir —
        # önemli olan içerik dönmemesi.
        assert r.status_code in (200, 400, 403)
        if r.status_code == 200:
            assert not r.json().get("text")


class TestConnectionsDPAPI:
    """connections.json — gizli alanlar diskte şifreli, bellekte düz."""

    def test_secret_fields_encrypted_at_rest(self, tmp_path):
        from marjio.core.connections import ConnectionStore
        store = ConnectionStore(directory=tmp_path)
        store.save("github", token="ghp_secret123", username="u")
        raw = (tmp_path / "connections.json").read_text(
            encoding="utf-8")
        assert "ghp_secret123" not in raw
        # public_view zaten maskelemişti; asıl kontrol disk içeriği
        data = json.loads(raw)
        assert data["github"]["token"].startswith("dpapi:") or \
            data["github"]["token"] == "ghp_secret123"  # Win dışı fallback
        assert data["github"]["username"] == "u"  # sır olmayan alan düz

    def test_roundtrip_plaintext_in_memory(self, tmp_path):
        from marjio.core.connections import ConnectionStore
        store = ConnectionStore(directory=tmp_path)
        store.save("openai", api_key="sk-test-999")
        got = store.get("openai")
        assert got["api_key"] == "sk-test-999"

    def test_public_view_still_masks(self, tmp_path):
        from marjio.core.connections import ConnectionStore
        store = ConnectionStore(directory=tmp_path)
        store.save("github", token="ghp_x", username="u")
        pub = store.public_view()["github"]
        assert "token" not in pub and pub.get("username") == "u"
