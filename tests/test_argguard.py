"""argguard — tool-args grounding guardrail testleri.

Saha vakası: model context'te hiç geçmeyen Formspree ID'si uydurup
write_file content'ine yazdı. Kural: hassas görünen değer bağlamda
yoksa advisory uyarı.
"""

from marjio.core.argguard import args_warning, ungrounded_values


CTX_FILE_READ = (
    "Kullanıcı: iletişim formu ekle\n"
    "Araç çıktısı: contact.html içeriği: "
    "<form action=\"https://formspree.io/f/GERCEKID123\">\n"
    "Marjio: dosyayı güncelliyorum")


class TestUngroundedValues:
    def test_invented_formspree_id_flagged(self):
        html = ('<form action="https://formspree.io/f/xayz0nqz" '
                'method="POST">')
        bad = ungrounded_values(html, "kullanıcı: form ekle")
        assert bad, "uydurma formspree ID'si yakalanmalı"

    def test_grounded_formspree_id_passes(self):
        html = ('<form action="https://formspree.io/f/GERCEKID123" '
                'method="POST">')
        assert ungrounded_values(html, CTX_FILE_READ) == []

    def test_known_token_prefix_flagged(self):
        code = 'api_key = "sk-abcdef1234567890XYZW"'
        assert ungrounded_values(code, "bağlantı kur")

    def test_grounded_token_passes(self):
        code = 'api_key = "sk-abcdef1234567890XYZW"'
        ctx = "kullanıcı: anahtarım sk-abcdef1234567890XYZW"
        assert ungrounded_values(code, ctx) == []

    def test_query_secret_flagged(self):
        url = "https://ornek.com/api?access_token=Tok3nGizli99"
        assert ungrounded_values(url, "bir şey yap")

    def test_normal_code_no_flag(self):
        code = ("function selam() { return fetch("
                "'https://api.github.com/users'); }")
        assert ungrounded_values(code, "kod yaz") == []

    def test_empty_context_no_flag(self):
        # context boşsa guardrail devreye girmez (çağıran taraf
        # context'in dolu olduğundan emin olmalı)
        assert ungrounded_values("sk-abcdef1234567890", "") == []


class TestArgsWarning:
    def test_write_file_content_warns(self):
        args = {"tool": "write_file", "path": "contact.html",
                "content": '<form action="https://formspree.io/f/uydurma99">'}
        w = args_warning("write_file", args, "kullanıcı: form yap")
        assert w and "Grounding" in w

    def test_write_file_grounded_clean(self):
        args = {"tool": "write_file", "path": "contact.html",
                "content": '<form action="https://formspree.io/f/GERCEKID123">'}
        assert args_warning("write_file", args, CTX_FILE_READ) is None

    def test_run_command_warns(self):
        args = {"tool": "run_command",
                "command": "curl https://x.com/hook/Ab3xY9zQ -d '{}'"}
        w = args_warning("run_command", args, "tmp temizlik")
        assert w

    def test_path_only_args_clean(self):
        # path/url alanları tek başına taranmaz — gürültü önleme
        args = {"tool": "read_file",
                "path": "https://formspree.io/f/boyle-bir-dosya-yok"}
        assert args_warning("read_file", args, "oku") is None

    def test_nested_arguments_schema(self):
        # {"name","arguments"} native-çağrı şeması da taranır
        args = {"name": "write_file",
                "arguments": {"content":
                              "key=sk-abcdef1234567890XYZW"}}
        w = args_warning("write_file", args, "bir şey")
        assert w
