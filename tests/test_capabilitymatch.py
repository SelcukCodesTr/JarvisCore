"""capabilitymatch — Faz 3 yetenek-keşif eşleştirici.

Deterministik token/anahtar-kelime skorlaması; embedding yok.
"""
from marjio.core import capabilitymatch as cm


class TestSuggest:
    def test_mail_request_finds_gmail(self):
        s = cm.suggest("ornek.kullanici@example.com adresine mail gönder")
        assert s and s[0]["name"] == "gmail"

    def test_unread_mail_finds_gmail(self):
        s = cm.suggest("okunmamış maillerimi listele")
        assert s and s[0]["name"] == "gmail"

    def test_site_visit_finds_fetch(self):
        s = cm.suggest("şu siteye gir ve içeriğini oku")
        assert s and s[0]["name"] in ("fetch_url", "browser_observe")

    def test_social_share_finds_social(self):
        s = cm.suggest("instagram'a köpek videosu paylaş")
        names = [x["name"] for x in s]
        assert "social_post" in names or "video" in names

    def test_file_create_finds_write(self):
        s = cm.suggest("toplantı notlarını dosyaya yaz")
        assert s and s[0]["name"] == "write_file"

    def test_code_fix_finds_edit(self):
        s = cm.suggest("bu kodu düzelt ve test et")
        names = [x["name"] for x in s]
        assert "edit_file" in names

    def test_memory_recall_finds_search(self):
        s = cm.suggest("geçen sefer pytest'te ne hata vardı")
        assert s and s[0]["name"] == "memory_search"

    def test_forget_finds_forget_memory(self):
        s = cm.suggest("bunu unut, hafızandan kaldır")
        assert s and s[0]["name"] == "forget_memory"

    def test_chat_returns_nothing(self):
        assert cm.suggest("hava nasıl bugün") == []
        assert cm.suggest("nasıl yapılır bu hata") == []
        assert cm.suggest("şarkı sözü yaz") == []
        assert cm.suggest("") == []

    def test_custom_tool_candidate(self):
        s = cm.suggest(
            "docker imajını build et",
            extra_tools=[{"name": "docker-build",
                          "description": "docker image build al"}])
        assert any(x["name"] == "docker-build" for x in s)

    def test_mcp_style_name_candidate(self):
        # "mcp:sunucu:araç" adları : ile bölünüp token'lara ayrılır
        s = cm.suggest(
            "context7 kütüphane dokümanı getir",
            extra_tools=[{"name": "mcp:context7:resolve-library-id",
                          "description": "kütüphane id çözümle"}])
        assert any(x["name"] == "mcp:context7:resolve-library-id"
                   for x in s)

    def test_min_score_filters_weak(self):
        # tek zayıf eşleşme eşiğin altında kalır
        assert cm.suggest("proje klasörünü analiz et",
                          min_score=3.0) == []
