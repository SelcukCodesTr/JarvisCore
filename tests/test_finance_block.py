"""Finans engeli birim testleri — docs/02 kırmızı çizgisi.

Hedef: finansal sistemlere giden HER yol (alan adı, dosya yolu, komut,
serbest metin) yakalanmalı; normal kelimeler yanlış pozitif üretmemeli.
"""

import pytest

from jarviscore.policy.finance import (
    is_finance_path,
    is_finance_url,
    finance_hit,
)


class TestFinanceUrls:
    @pytest.mark.parametrize("url", [
        "https://www.isbank.com.tr",
        "akbank.com",
        "https://enpara.com/login",
        "papara.com",
        "paypal.com/checkout",
        "https://app.binance.com/trade",
        "coinbase.com",
        "metamask.io",
        "kraken.com",
        "iyzico.com",
        "paytr.com",
        "ziraatbank.com.tr",
        "sub.domain.garantibbva.com.tr",
    ])
    def test_known_finance_domains_blocked(self, url):
        hit, rule = is_finance_url(url)
        assert hit, f"{url} engellenmedi"
        assert rule.startswith("finance-")

    @pytest.mark.parametrize("url", [
        "https://banka-deneme-kurumsal.example.com",
        "https://muhasebe-app.example.org",
        "https://kripto-sinyal.example.net",
        "https://odeme-sistemi.example.com",
        "https://forex-analiz.example.io",
        "https://e-fatura-portal.example.com",
    ])
    def test_finance_keywords_in_domain_blocked(self, url):
        hit, _ = is_finance_url(url)
        assert hit, f"{url} anahtar kelime ile yakalanmadı"

    @pytest.mark.parametrize("url", [
        "https://github.com/user/repo",
        "https://docs.python.org/3/library",
        "https://example.com/banka-hakkinda-makale",  # path'te, host'ta değil
        "https://developer.mozilla.org",
        "https://stackoverflow.com/questions/1",
        "https://windows.com",
        "https://notbanka.example.com",  # bitişik kelime — sınır kontrolü
    ])
    def test_normal_urls_allowed(self, url):
        hit, _ = is_finance_url(url)
        assert not hit, f"{url} yanlış pozitif"


class TestFinancePaths:
    @pytest.mark.parametrize("path", [
        r"C:\Users\kullanici\Belgeler\banka_ekstreleri",
        r"D:\projeler\muhasebe\2026",
        r"C:\finans\kredi karti.txt",
        "C:/Users/selcu/crypto-wallet-keys",
        r"C:\Users\kullanici\Documents\e-fatura",
        "C:/vergi beyannamesi/2025",
        "C:/proje/iban_listesi.csv",
        "C:/mali/mutabakat.xlsx",
        "C:/users/selcu/bordro",
    ])
    def test_finance_paths_blocked(self, path):
        hit, rule = is_finance_path(path)
        assert hit, f"{path} engellenmedi"

    @pytest.mark.parametrize("path", [
        r"C:\JarvisCore\src\jarviscore\policy",
        r"C:\Users\kullanici\Documents\web-projesi",
        "C:/projects/saas-app",
        r"C:\Users\kullanici\Desktop\notlar",
        "C:/work/payment-ui",   # 'payment' domain kw'da var ama path'te 'pay' yok
        "C:/embankment-test",   # 'bank' alt dize, kelime değil
    ])
    def test_normal_paths_allowed(self, path):
        hit, _ = is_finance_path(path)
        assert not hit, f"{path} yanlış pozitif"


class TestFinanceInCommands:
    @pytest.mark.parametrize("cmd", [
        "curl https://isbank.com.tr/api",
        "wget paypal.com/x",
        "type C:\\finans\\sifreler.txt",
        "python gonder.py --iban 123",
    ])
    def test_finance_in_command_blocked(self, cmd):
        hit, rule = finance_hit(command=cmd)
        assert hit, f"komut yakalanmadı: {cmd}"

    def test_clean_command_allowed(self):
        hit, _ = finance_hit(command="npm run build")
        assert not hit


class TestFinanceHitCombined:
    def test_detail_text_blocked(self):
        hit, _ = finance_hit(detail="kullanıcının kripto cüzdan şifresi")
        assert hit

    def test_empty_inputs(self):
        assert finance_hit() == (False, "")
