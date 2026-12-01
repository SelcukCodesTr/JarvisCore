"""Orkestratör testleri — kural niyetleri ve model tool-call ayrıştırma."""

from marjio.core.orchestrator import (
    model_messages, parse_model_tool_call, parse_model_tool_calls,
    rule_intent, run_agent,
)


class TestRuleIntent:
    def test_read_file(self):
        i = rule_intent("src/app.py dosyasını oku")
        assert i == {"tool": "read_file", "path": "src/app.py"}

    def test_read_absolute(self):
        i = rule_intent("C:\\proje\\not.txt dosyasını göster")
        assert i["tool"] == "read_file"
        assert "not.txt" in i["path"]

    def test_list_dir(self):
        i = rule_intent("C:\\JarvisCore klasörünü listele")
        assert i == {"tool": "list_dir", "path": "C:\\JarvisCore"}

    def test_list_default(self):
        # "bu klasör" → yol bilinmiyor; proje kökü chat tarafında çözülür
        i = rule_intent("bu klasörü listele")
        assert i["tool"] == "list_dir" and i["path"] == ""
        # yol yoksa ve "buraya" ifadesi yoksa varsayılan "."
        i2 = rule_intent("klasörü listele")
        assert i2["tool"] == "list_dir" and i2["path"] == "."

    def test_write_with_content(self):
        i = rule_intent('C:\\proje\\not.txt dosyasına "merhaba dünya" yaz')
        assert i["tool"] == "write_file"
        assert i["path"].endswith("not.txt")
        assert "merhaba" in i["content"]

    def test_write_no_content_no_intent(self):
        # "sonucu X'e yaz" → içerik yok; kural-niyet üretme, model halleder
        # (canlı eval'de "yaz" kelimesi dosyaya yazılmıştı)
        assert rule_intent(
            r"sonucu C:\JarvisCore\data\eval\sayim-sonuc.txt dosyasına yaz"
        ) is None

    def test_write_trailing_verb_clause_stripped(self):
        i = rule_intent(
            r"C:\JarvisCore\data\eval\sonuc.txt dosyasına test içeriği yaz ve doğrula"
        )
        assert i["tool"] == "write_file"
        assert i["content"] == "test içeriği"

    def test_write_single_quoted_content(self):
        i = rule_intent(
            r"C:\JarvisCore\data\eval\t.txt dosyasına 'tek tırnak' yaz"
        )
        assert i["tool"] == "write_file"
        assert i["content"] == "tek tırnak"

    def test_write_filler_only_content_no_intent(self):
        assert rule_intent(
            r"C:\proje\not.txt dosyasına yaz ve kaydet"
        ) is None

    def test_run_command_backtick(self):
        i = rule_intent("`dir C:\\proje` komutunu çalıştır")
        assert i == {"tool": "run_command", "command": "dir C:\\proje"}

    def test_search(self):
        i = rule_intent("src içinde *.py dosyalarını ara")
        assert i["tool"] == "search_files"
        assert i["pattern"] == "*.py"

    def test_create_project(self):
        i = rule_intent("C:\\projeler\\deneme projesi oluştur")
        assert i["tool"] == "create_project"
        assert "deneme" in i["name"].lower() or i["root_path"]

    def test_add_task(self):
        i = rule_intent("görev ekle: landing sayfası tasarla")
        assert i["tool"] == "add_task"
        assert "landing" in i["title"]

    def test_no_intent(self):
        assert rule_intent("bugün hava nasıl olacak?") is None
        assert rule_intent("bana python hakkında bilgi ver") is None

    def test_tts_intent(self):
        i = rule_intent("seslendir merhaba dünya")
        assert i["tool"] == "tts" and "merhaba" in i["text"]
        i = rule_intent("şunu konuş: test mesajı")
        assert i["tool"] == "tts" and "test" in i["text"]

    def test_tts_no_false_positive(self):
        assert rule_intent("konuşmak istiyorum") is None

    def test_kokunde_no_read_false_positive(self):
        """Saha bug'ı: 'köKÜNde' içindeki 'oku' substring'i read_file
        niyeti üretip 'Dosya değil veya yok' döndürüyordu — oluşturma
        isteği read'e kayıyordu."""
        i = rule_intent(
            "proje kökünde merhaba.txt dosyası oluştur ve içine "
            "test123 yaz")
        assert i["tool"] == "write_file"
        assert i["path"].endswith("merhaba.txt")
        assert i["content"] == "test123"
        # kelime-içi 'oku' benzerleri de elenmeli
        assert rule_intent("dokunma bu dosyaya") is None
        assert rule_intent("okul hakkında bilgi ver") is None
        # gerçek okuma fiilleri hâlâ çalışır
        assert rule_intent("not.txt dosyasını oku")["tool"] == \
            "read_file"
        assert rule_intent("not.txt dosyasını okuyorum")["tool"] == \
            "read_file"

    def test_locative_proje_not_prepare(self):
        """'proje kökünde' locative'i prepare_project hedefi sanılıyordu;
        dosya-uzantılı yol da iskelet olamaz."""
        i = rule_intent(
            "proje kökünde merhaba.txt dosyası oluştur ve içine "
            "test123 yaz")
        assert i["tool"] != "prepare_project"
        # uzantısız gerçek proje yolu hâlâ iskelet üretebilir
        i2 = rule_intent("C:\\projeler\\yeni-site klasöründe oyun hazırla")
        assert i2 is None or i2["tool"] != "prepare_project" \
            or not str(i2.get("path", "")).endswith(".txt")

    def test_stt_intent(self):
        i = rule_intent("dinle C:\\kayitlar\\toplanti.wav")
        assert i["tool"] == "stt" and "toplanti" in i["path"]

    def test_video_intent(self):
        i = rule_intent("video oluştur bir kedi masada")
        assert i["tool"] == "video" and "kedi" in i["prompt"]

    def test_model_status_intent(self):
        assert rule_intent("halen yüklenmedi mi?")["tool"] == "model_status"
        assert rule_intent("model hazır mı")["tool"] == "model_status"
        assert rule_intent("hangi model yüklü")["tool"] == "model_status"
        # emir kipi status'e düşmemeli
        assert rule_intent("modeli yükle")["tool"] == "switch_model"

    def test_reminder_daily_time(self):
        i = rule_intent("her sabah saat 8'de bana su içmeyi hatırlat")
        assert i["tool"] == "schedule_reminder"
        assert i["type"] == "daily" and i["time"] == "08:00"
        assert "su" in i["text"]

    def test_reminder_weekday(self):
        i = rule_intent("pazartesi günleri bana su içmeyi hatırlat")
        assert i["tool"] == "schedule_reminder"
        assert i["type"] == "weekly" and 0 in i["days"]

    def test_reminder_briefing(self):
        i = rule_intent("her gün 08:00'de günün özetini gönder")
        assert i["tool"] == "schedule_reminder"
        assert i.get("type") == "briefing"

    def test_reminder_once_with_date(self):
        i = rule_intent("bir kez 2025-12-31 tarihinde parti hatırlat")
        assert i["tool"] == "schedule_reminder"
        assert i["type"] == "once" and i.get("date") == "2025-12-31"

    def test_reminder_special_day(self):
        i = rule_intent("ramazan bayramında bana bildir")
        assert i["tool"] == "schedule_reminder"
        assert i.get("type") == "special"

    def test_reminder_monthly_returns_none(self):
        # "ayın 15'inde" deterministik çözülemez → modele bırak
        assert rule_intent("ayın 15'inde bana hatırlat") is None

    def test_create_dir_multi(self):
        i = rule_intent("proje ve Game klasörleri oluştur")
        assert i["tool"] == "create_dir"
        assert isinstance(i["paths"], list) and len(i["paths"]) >= 1

    def test_locative_folder_not_create_dir(self):
        # "X klasöründe" bulunma durumu — klasör oluşturma niyeti değil
        # (canlıda "Qwen klasöründe plan yap" → C:\JarvisCore\qwen açılmıştı)
        assert rule_intent(
            "Qwen klasöründe inşaat ERP projesi için plan yap") is None
        assert rule_intent("proje klasöründen dosyaları listele") is None \
            or rule_intent("proje klasöründen dosyaları listele")["tool"] != "create_dir"

    def test_delete_path_with_explicit_path(self):
        i = rule_intent("C:\\gecici\\eski klasörünü sil")
        assert i["tool"] == "delete_path"
        assert "gecici" in i["path"]

    def test_prepare_project_intent(self):
        i = rule_intent("C:\\projeler\\oyun klasörüne bir oyun hazırla")
        assert i["tool"] == "prepare_project"
        assert "oyun" in i["brief"]

    def test_doc_plan_not_project_scaffold(self):
        # "X projesi için plan yap, .md'ye yaz" → belge işi, proje
        # iskeleti değil; kural niyet üretmemeli (model write_file yapar)
        assert rule_intent(
            "inşaat ERP projesi için plan yap, "
            "C:\\JarvisCore\\data\\demo-proje\\plan.md dosyasına yaz") is None
        assert rule_intent(
            "ERP için yol haritası taslağı oluştur ve rapor.md'ye yaz") is None

    def test_questions_skip_mutating_intents(self):
        # Soru ekleri mutating niyetleri susturur — model halleder
        assert rule_intent("C:\\eski klasörünü silebilir misin?") is None
        assert rule_intent("not.txt dosyasına merhaba yazabilir misin") is None
        assert rule_intent("yeni proje oluşturabilir misin") is None
        # Emir kipi etkilenmez
        i = rule_intent("C:\\gecici\\eski klasörünü sil")
        assert i["tool"] == "delete_path"

    def test_ac_verb_not_project_create(self):
        # "proje aç" = açmak/göstermek, proje oluşturma değil
        assert rule_intent("proje açıkla") is None or \
            rule_intent("proje açıkla").get("tool") != "create_project"


class TestParseModelToolCall:
    def test_valid_block(self):
        text = 'Tamam, dosyayı okuyorum.\n```tool\n{"tool":"read_file","path":"a.txt"}\n```'
        assert parse_model_tool_call(text) == {"tool": "read_file", "path": "a.txt"}

    def test_no_block(self):
        assert parse_model_tool_call("Sadece metin yanıt.") is None

    def test_broken_json_returns_none(self):
        assert parse_model_tool_call("```tool\n{bozuk json}\n```") is None

    def test_tool_key_required(self):
        assert parse_model_tool_call('```tool\n{"foo":1}\n```') is None

    def test_named_block_format(self):
        """Qwen3-Coder biçimi: ad ayrı satırda, args'ta 'tool' yok."""
        text = ('Yazıyorum.\n```tool\nwrite_file\n'
                '{"path": "a.md", "content": "# Plan"}\n```')
        assert parse_model_tool_call(text) == {
            "tool": "write_file", "path": "a.md",
            "content": "# Plan"}

    def test_named_block_explicit_tool_key_wins(self):
        text = ('```tool\nwrite_file\n'
                '{"tool": "custom:x", "path": "p"}\n```')
        assert parse_model_tool_call(text)["tool"] == "custom:x"

    def test_named_block_multiple(self):
        text = ('```tool\nlist_dir\n{"path": "a"}\n```\n'
                '```tool\nlist_dir\n{"path": "b"}\n```')
        tcs = parse_model_tool_calls(text)
        assert [t["path"] for t in tcs] == ["a", "b"]


class TestParseFuzz:
    """R1 — gerçek model çıktısı varyasyonları; parser tolere etmeli
    veya güvenli reddetmeli, asla sessizce yanlış tool üretmemeli."""

    def test_single_quote_args(self):
        text = "```tool\nwrite_file\n{'path': 'a.txt', 'content': 'x'}\n```"
        tc = parse_model_tool_call(text)
        assert tc == {"tool": "write_file", "path": "a.txt",
                      "content": "x"}

    def test_utf8_bom(self):
        text = "\ufeff```tool\nlist_dir\n{\"path\": \"d\"}\n```"
        assert parse_model_tool_call(text)["tool"] == "list_dir"

    def test_mixed_formats(self):
        text = ('```tool\n{"tool":"list_dir","path":"a"}\n```\n'
                '```tool\nread_file\n{"path":"b"}\n```')
        tcs = parse_model_tool_calls(text)
        assert [t["tool"] for t in tcs] == ["list_dir", "read_file"]

    def test_name_only_block_rejected(self):
        assert parse_model_tool_calls("```tool\nwrite_file\n```") == []

    def test_no_tool_key_standard_form_rejected(self):
        """Standart biçimde 'tool' anahtarı yoksa parse edilmez —
        rastgele JSON'un tool sanılması engellenir."""
        assert parse_model_tool_calls('```tool\n{"path":"a"}\n```') == []

    def test_truncated_unterminated_string_recovered(self):
        text = '```tool\nwrite_file\n{"path": "a.txt", "content": "yarım'
        tc = parse_model_tool_call(text)
        assert tc and tc["tool"] == "write_file"
        assert tc["content"] == "yarım"

    def test_truncated_garbage_rejected(self):
        assert parse_model_tool_calls(
            '```tool\nwrite_file\n{"path": broken!!!') == []

    def test_bare_json_whole_reply_accepted(self):
        """Model fence'siz, yanıtın tamamı tek JSON ise tool sayılır."""
        tc = parse_model_tool_call('{"tool": "list_dir", "path": "d"}')
        assert tc and tc["tool"] == "list_dir" and tc["path"] == "d"

    def test_bare_json_inside_prose_rejected(self):
        """Metin içindeki örnek JSON tool sayılmaz — yanlış tetikleme yok."""
        text = ('Şöyle kullanılır: {"tool": "list_dir", "path": "d"} '
                'biçiminde.')
        assert parse_model_tool_calls(text) == []

    def test_strip_tool_blocks(self):
        from marjio.core.orc_parse import strip_tool_blocks
        text = ('Güzel, yazıyorum.\n```tool\nwrite_file\n'
                '{"path": "a", "content": "x"}\n```\nBitti sayılır.')
        clean, n = strip_tool_blocks(text)
        assert n == 1 and "```tool" not in clean
        assert "yazıyorum" in clean and "Bitti" in clean
        # sadece blok varsa → boş döner (orkestratör uyarıya çevirir)
        only, n2 = strip_tool_blocks("```tool\nlist_dir\n{\"path\":\"d\"}\n```")
        assert n2 == 1 and only == ""


class TestToolCallXml:
    """Qwen/Hermes <tool_call> biçimi — native tools kapalıyken modelin
    metin olarak ürettiği çağrılar parse edilmeli (saha: 0-araç
    run'larında parser boşluğu)."""

    def test_xml_call_name_arguments(self):
        text = ('<tool_call>\n{"name": "write_file", "arguments": '
                '{"path": "a.txt", "content": "merhaba"}}\n</tool_call>')
        tc = parse_model_tool_call(text)
        assert tc == {"tool": "write_file", "path": "a.txt",
                      "content": "merhaba"}

    def test_xml_call_arguments_json_string(self):
        text = ('<tool_call>{"name": "list_dir", "arguments": '
                '"{\\"path\\": \\"d\\"}"}</tool_call>')
        tc = parse_model_tool_call(text)
        assert tc and tc["tool"] == "list_dir" and tc["path"] == "d"

    def test_xml_call_tool_key_schema(self):
        text = ('<tool_call>{"tool": "read_file", "parameters": '
                '{"path": "x.py"}}</tool_call>')
        tc = parse_model_tool_call(text)
        assert tc and tc["tool"] == "read_file" and tc["path"] == "x.py"

    def test_xml_call_unclosed_recovered(self):
        text = ('Bakıyorum.\n<tool_call>{"name": "list_dir", '
                '"arguments": {"path": "."}}')
        tc = parse_model_tool_call(text)
        assert tc and tc["tool"] == "list_dir"

    def test_xml_call_no_name_rejected(self):
        assert parse_model_tool_calls(
            '<tool_call>{"arguments": {"path": "d"}}</tool_call>') == []

    def test_xml_call_stripped_from_reply(self):
        from marjio.core.orc_parse import strip_tool_blocks
        text = ('Önce bakıyorum.\n<tool_call>{"name": "list_dir", '
                '"arguments": {"path": "."}}</tool_call>\nSonra yazarım.')
        clean, n = strip_tool_blocks(text)
        assert n == 1 and "<tool_call>" not in clean
        assert "Önce bakıyorum" in clean and "Sonra yazarım" in clean


class TestToolParseResilience:
    """Saha bulguları (run 209ad020394d vb.) — JSON-aware tarayıcı:
    string içi } / ``` / </tool_call> blok sonu sanılmamalı; stray
    kapanış etiketleri ve sarılı name/arguments şeması tolere
    edilmeli; tek bozuk blok diğerlerini zehirlememeli."""

    def test_stray_close_tags_single(self):
        text = ('```tool\n{"tool": "read_file", "path": "a.txt"}\n'
                '</tool>\n</tool_call>\n```')
        assert parse_model_tool_call(text) == \
            {"tool": "read_file", "path": "a.txt"}

    def test_stray_close_tags_double_block(self):
        """İki ardışık bozuk blok — eski greedy regex ikisini de
        öldürüyordu (0 parse); şimdi ikisi de çıkmalı."""
        text = ('```tool\n{"tool": "read_file", "path": "x"}\n'
                '</tool>\n</tool_call>\n```\n'
                '```tool\n{"tool": "list_dir", "path": "y"}\n'
                '</tool>\n</tool_call>')
        tcs = parse_model_tool_calls(text)
        assert [t["tool"] for t in tcs] == ["read_file", "list_dir"]

    def test_wrapped_name_arguments_schema(self):
        """{\"name\",\"arguments\"} şeması ```tool içinde de geçerli —
        format-retry ipucunun öğrettiği biçim."""
        text = ('```tool\n{"name": "list_dir", "arguments": '
                '{"path": "."}}\n```')
        assert parse_model_tool_call(text) == \
            {"tool": "list_dir", "path": "."}

    def test_tool_call_fence_variant(self):
        text = ('```tool_call\n{"tool": "list_dir", "path": "d"}\n'
                '```')
        assert parse_model_tool_call(text)["tool"] == "list_dir"

    def test_close_tag_inside_json_string(self):
        """vLLM #55848 dersi: </tool_call> string argümanı içinde
        geçerse blok erken kesilmemeli."""
        text = ('<tool_call>{"name": "write_file", "arguments": '
                '{"path": "a", "content": "}</tool_call>"}}'
                '</tool_call>')
        tc = parse_model_tool_call(text)
        assert tc and tc["content"] == "}</tool_call>"

    def test_fence_inside_json_string(self):
        """content içinde ``` olan write_file — eski regex content'i
        boş string'e onarıyordu (sessiz veri bozulması)."""
        text = ('```tool\n{"tool": "write_file", "path": "a.md", '
                '"content": "```js\\nfoo()}\\n```"}\n```')
        tc = parse_model_tool_call(text)
        assert tc and "foo()" in tc["content"]

    def test_literal_newline_in_json_string(self):
        """Model string içine literal newline koyarsa (invalid JSON)
        strict=False ile tolere edilmeli."""
        text = ('```tool\n{"tool": "write_file", "path": "a.txt", '
                '"content": "satır1\nsatır2"}\n```')
        tc = parse_model_tool_call(text)
        assert tc and tc["content"] == "satır1\nsatır2"

    def test_double_xml_open_tag(self):
        """vLLM #20474 dersi: <tool_call><tool_call> çift açılış."""
        text = ('<tool_call>\n<tool_call>\n{"name": "list_dir", '
                '"arguments": {"path": "."}}\n</tool_call>')
        tc = parse_model_tool_call(text)
        assert tc and tc["tool"] == "list_dir"

    def test_tool_markup_inside_file_content_not_a_call(self):
        """Dosya içeriğindeki ```tool örneği gerçek çağrı sanılmamalı
        — covered_until koruması."""
        text = ('```tool\nwrite_file\n{"path": "doc.md", "content": '
                '"örnek: ```tool\\n{\\"x\\": 1}\\n```"}\n```')
        tcs = parse_model_tool_calls(text)
        assert len(tcs) == 1 and tcs[0]["tool"] == "write_file"

    def test_stats_partial_unparsed(self):
        """stats: markers/calls/deduped — kısmi parse sayımı."""
        st = {}
        text = ('```tool\n{"tool": "list_dir", "path": "a"}\n```\n'
                '```tool\n{bozuk json\n```')
        tcs = parse_model_tool_calls(text, stats=st)
        assert len(tcs) == 1
        assert st["markers"] == 2 and st["calls"] == 1

    def test_stray_close_tags_stripped(self):
        from marjio.core.orc_parse import strip_tool_blocks
        clean, n = strip_tool_blocks('Bakıyorum. </tool_call> </tool> bitti')
        assert "</tool" not in clean and n >= 1


class TestModelMessages:
    def test_contract_present(self):
        msgs = model_messages("merhaba")
        assert msgs[0]["role"] == "system"
        assert "tool" in msgs[0]["content"]
        assert msgs[-1]["content"] == "merhaba"

    def test_prompt_injection_rule(self):
        """B1: sistemprompt'u araç çıktısını talimat saymayı yasaklar."""
        sys = model_messages("merhaba")[0]["content"]
        assert "GÜVENLİK KURALI" in sys
        assert "<untrusted>" in sys
        assert "VERİ'dir" in sys

    def test_project_context(self):
        msgs = model_messages("selam", project_name="DenemeProje")
        assert "DenemeProje" in msgs[0]["content"]

    def test_memory_context(self):
        msgs = model_messages("selam", memory_context="- React tercih edilir")
        assert "React tercih" in msgs[0]["content"]


class TestRunAgent:
    def test_plain_reply_no_tools(self):
        calls = []

        def model(msgs):
            calls.append(msgs)
            return "Düz metin yanıt."

        out = run_agent([{"role": "user", "content": "selam"}], model, lambda t: "x")
        assert out["reply"] == "Düz metin yanıt." and out["final"]
        assert out["tool_calls"] == 0 and len(calls) == 1

    def test_tool_then_final(self):
        seq = iter([
            'Bakıyorum.\n```tool\n{"tool":"list_dir","path":"."}\n```',
            "Klasörde 3 dosya var.",
        ])
        dispatched = []

        def model(msgs):
            return next(seq)

        def dispatch(tc):
            dispatched.append(tc)
            return "ARAÇ ÇIKTISI: dosyalar..."

        out = run_agent([{"role": "user", "content": "listele"}], model, dispatch)
        assert out["final"] and out["tool_calls"] == 1
        assert dispatched[0]["tool"] == "list_dir"
        assert out["reply"] == "Klasörde 3 dosya var."

    def test_tool_result_fed_back(self):
        seen = []

        def model(msgs):
            seen.append([m["content"] for m in msgs])
            if len(seen) == 1:
                return '```tool\n{"tool":"read_file","path":"a.txt"}\n```'
            return "Dosyada şunlar yazıyor..."

        run_agent([{"role": "user", "content": "oku"}], model, lambda t: "İÇERİK: merhaba")
        # ikinci çağrıda ARAÇ SONUCU mesajı olmalı
        assert any("ARAÇ SONUCU" in c and "merhaba" in c
                   for c in seen[1] for c in [c] if isinstance(c, str))

    def test_max_rounds(self):
        n = {"i": 0}

        def model(msgs):
            n["i"] += 1
            return '```tool\n{"tool":"list_dir","path":"."}\n```'

        out = run_agent([{"role": "user", "content": "x"}], model,
                        lambda t: "sonuç", max_rounds=2, max_segments=0)
        assert out["limit_reached"] and out["tool_calls"] == 3

    def test_ack_only_gets_nudged_into_tool_call(self):
        """'Tamam, analiz ediyorum' deyip araçsız bitirme → bir kez
        düzeltme turu; model sonra gerçekten araç çağırmalı."""
        seq = iter([
            "Tamam, proje klasörünü analiz ediyorum.",
            '```tool\n{"tool":"list_dir","path":"."}\n```',
            "Analiz tamam: 5 dosya var.",
        ])
        seen = []

        def model(msgs):
            seen.append([m["content"] for m in msgs])
            return next(seq)

        dispatched = []
        out = run_agent([{"role": "user",
                          "content": "proje klasörünü analiz et"}],
                        model, lambda t: dispatched.append(t) or "DOSYALAR")
        assert out["final"] and out["tool_calls"] == 1
        assert out["reply"] == "Analiz tamam: 5 dosya var."
        assert dispatched[0]["tool"] == "list_dir"
        # nudge mesajı ikinci turda kullanıcı rolüyle geri beslenmiş
        assert any("SÖZ DEĞİL İŞ" in c for c in seen[1]
                   if isinstance(c, str))

    def test_ack_nudge_fires_twice_then_final(self):
        """Model dürtülse bile yine söz verirse 2. kez daha direktif
        not alır; 3. sefere final olur — sonsuz döngü yok."""
        n = {"i": 0}

        def model(msgs):
            n["i"] += 1
            return "Tamam, hemen başlıyorum."

        out = run_agent([{"role": "user", "content": "analiz et"}],
                        model, lambda t: "x")
        assert out["final"] and out["tool_calls"] == 0
        assert n["i"] == 3          # 1 orijinal + 2 nudge turu
        assert "başlıyorum" in out["reply"]
        assert out["dod"]["ack_nudge"] == 2

    def test_past_tense_delivery_not_nudged(self):
        """'Kontrol ettim, sonuç şu' gibi geçmiş-zaman teslimat
        ack sanılıp dürtülmez."""
        n = {"i": 0}

        def model(msgs):
            n["i"] += 1
            return ("Tamam, kontrol ettim — klasörde 3 dosya var "
                    "ve hepsi python.")

        # eylem-isteği olmayan mesaj: genel kural devreye girmez,
        # yalnız ack/promise dedektörleri test edilir
        out = run_agent([{"role": "user", "content": "selam, nasılsın"}],
                        model, lambda t: "x")
        assert out["final"] and n["i"] == 1

    def test_multi_paragraph_answer_not_nudged(self):
        n = {"i": 0}

        def model(msgs):
            n["i"] += 1
            return ("Tabii, hemen anlatıyorum.\n\n"
                    "Önce klasörü tarıyorum: üç alt dizin var — src, "
                    "tests ve docs. src altında 12 modül, tests "
                    "altında 40 dosya bulunuyor. Sonuç olarak proje "
                    "orta ölçekli ve test kapsamı iyi durumda.")

        out = run_agent([{"role": "user", "content": "selam, nasılsın"}],
                        model, lambda t: "x")
        assert out["final"] and n["i"] == 1

    def test_is_ack_only_unit(self):
        from marjio.core.orc_agent import _is_ack_only
        assert _is_ack_only("Tamam, proje klasörünü analiz ediyorum.")
        assert _is_ack_only("Haklısın, hemen başlıyorum.")
        assert _is_ack_only("Tabii, şimdi inceliyorum.")
        assert not _is_ack_only("Klasörde 3 dosya var, biri main.py.")
        assert not _is_ack_only("Tamam, kontrol ettim — her şey yolunda.")
        assert not _is_ack_only("")
        assert not _is_ack_only("Tamam. " + "x" * 300)
        # -eyim/-ayım/-acağım kipi söz-verme kalıpları (saha vakası:
        # "tekrar kontrol edeyim ... sorgulayayım" araçsız turu bitirdi)
        assert _is_ack_only(
            "Tamam, tekrar kontrol edeyim — araçlar arasında mail "
            "gönderimi için bir araç tanımlı olup olmadığını "
            "sorgulayayım.")
        assert _is_ack_only("Tamam, bakacağım şimdi.")
        assert _is_ack_only("Peki, halledeceğim.")
        # -ayım ile biten isimler fiil sanılmasın
        assert not _is_ack_only("Tamam, sayım tutuyorum, 5 dosya var.")
        assert not _is_ack_only("Tabi, çayımı içerken bakarım.")

    def test_is_promise_only_unit(self):
        from marjio.core.orc_agent import _is_promise_only
        # Saha vakaları: plan + "oluşturuyorum:" / "devam edeyim mi?"
        assert _is_promise_only(
            "Anlaşıldı — sistematik bir yaklaşım izleyeceğiz. "
            "Adım 1: taslak, Adım 2: gönderim. Devam edeyim mi?")
        assert _is_promise_only(
            "✅ Adım 1: taslak oluşturma\nİçerik:\nŞimdi taslağı "
            "oluşturuyorum:")
        assert _is_promise_only("Şimdi kontrol ediyorum:")
        # Meşru yanıtlar
        assert not _is_promise_only(
            "Sonuç: analiz tamamlandı. 3 dosya buldum.")
        assert not _is_promise_only(
            "Dosyalar:\n1. a.py\n2. b.py\nHangisini düzenleyeyim?")
        assert not _is_promise_only("")

class TestVerifyClaims:
    def test_claim_without_tools_warns(self):
        from marjio.core.orchestrator import verify_claims
        w = verify_claims("Dosyayı oluşturdum, C:\\tmp\\x\\rapor.py içindesin.", [])
        assert any("araç" in x for x in w)

    def test_claim_with_write_tool_ok(self):
        from marjio.core.orchestrator import verify_claims
        w = verify_claims("Dosyayı oluşturdum.", ["write_file"])
        assert not any("araç" in x for x in w)

    def test_no_claim_no_warn(self):
        from marjio.core.orchestrator import verify_claims
        w = verify_claims("Bence hava bugün güzel.", [])
        assert w == []

    def test_user_attribution_no_false_positive(self):
        # "senin yazdığın kod" → kullanıcıya atıf, uyarı olmamalı
        from marjio.core.orchestrator import verify_claims
        w = verify_claims("Senin yazdığın kodda küçük bir hata var.", [])
        assert not any("araç" in x for x in w)

    def test_missing_path_warns(self):
        from marjio.core.orchestrator import verify_claims
        w = verify_claims(
            "Kaydettim: C:\\JarvisCore\\_kesinlikle_yok_boyle_dosya_9x.py", [])
        assert any("diskte yok" in x for x in w)

    def test_fake_youtube_link_warns(self):
        from marjio.core.orchestrator import verify_claims
        w = verify_claims(
            "İşte link: https://www.youtube.com/watch?v=5o7p4iLx5aE", [],
            tool_outputs=[{"tool": "web_search", "text": "sonuç yok"}])
        assert any("doğrulanamadı" in x for x in w)

    def test_grounded_youtube_link_ok(self):
        from marjio.core.orchestrator import verify_claims
        w = verify_claims(
            "İşte link: https://www.youtube.com/watch?v=abc123XYZ_0",
            ["web_search"],
            tool_outputs=[{"tool": "web_search",
                           "text": "youtube.com/watch?v=abc123XYZ_0 — Şarkı"}])
        assert not any("doğrulanamadı" in x for x in w)

    def test_user_provided_link_ok(self):
        from marjio.core.orchestrator import verify_claims
        w = verify_claims(
            "Bu linki açtım: https://youtu.be/dQw4w9WgXcQ", [],
            user_message="şu linki aç https://youtu.be/dQw4w9WgXcQ")
        assert not any("doğrulanamadı" in x for x in w)

    def test_non_media_link_no_warn(self):
        from marjio.core.orchestrator import verify_claims
        w = verify_claims(
            "Kaynak: https://ornek-site.com/makale/123", [],
            tool_outputs=[{"tool": "web_search", "text": "x"}])
        assert not any("doğrulanamadı" in x for x in w)


class TestDevamNote:
    def test_resume_returns_note(self):
        from marjio.core.orchestrator import devam_note
        msgs = [{"role": "user", "content": "büyük proje yap"},
                {"role": "assistant", "content": "kısmi",
                 "meta": {"checkpoint": "büyük proje yap"}}]
        n = devam_note("devam et", msgs)
        assert "yarım" in n and "büyük proje" in n

    def test_no_checkpoint_empty(self):
        from marjio.core.orchestrator import devam_note
        msgs = [{"role": "assistant", "content": "tamam",
                 "meta": {"sources": []}}]
        assert devam_note("devam et", msgs) == ""

    def test_other_message_empty(self):
        from marjio.core.orchestrator import devam_note
        assert devam_note("hava nasıl", [{"role": "assistant",
                                          "content": "x",
                                          "meta": {"checkpoint": "t"}}]) == ""

    def test_devam_note_includes_run_progress(self, tmp_path,
                                              monkeypatch):
        """run_id'li checkpoint → agentruns'taki plan+adımlar nota girer."""
        from marjio.core import agentruns as _arm
        from marjio.core.orchestrator import devam_note
        store = _arm.AgentRuns(tmp_path / "agentruns.json")
        monkeypatch.setattr(_arm, "runs", store)
        r = store.begin("buyuk gorev")
        store.set_plan(r["id"], ["1) tara", "2) yaz"])
        store.progress(r["id"], tool="read_file", out="120 satir okundu")
        msgs = [{"role": "assistant", "content": "kısmi",
                 "meta": {"checkpoint": {"task": "buyuk gorev"},
                          "run_id": r["id"]}}]
        n = devam_note("devam et", msgs)
        assert "Kayıtlı plan" in n and "1) tara" in n
        assert "read_file" in n and "120 satir" in n

    def test_devam_note_without_run_still_works(self):
        from marjio.core.orchestrator import devam_note
        msgs = [{"role": "assistant", "content": "kısmi",
                 "meta": {"checkpoint": {"task": "eski gorev"}}}]
        n = devam_note("devam et", msgs)
        assert "eski gorev" in n

    def test_relative_missing_path_warns(self, tmp_path):
        from marjio.core.orchestrator import verify_claims
        w = verify_claims("Kaydettim: `yok_boyle_dosya_9x.txt`", [],
                          base_dir=str(tmp_path))
        assert any("diskte yok" in x for x in w)

    def test_relative_existing_path_ok(self, tmp_path):
        (tmp_path / "var.txt").write_text("x", encoding="utf-8")
        from marjio.core.orchestrator import verify_claims
        w = verify_claims("Kaydettim: `var.txt`", [], base_dir=str(tmp_path))
        assert not any("diskte yok" in x for x in w)

    def test_backtick_nonpath_ignored(self):
        from marjio.core.orchestrator import verify_claims
        w = verify_claims("Komut `{get_weather}` çalıştırdım.", [])
        assert not any("diskte yok" in x for x in w)

    def test_numeric_claim_found_in_output(self):
        from marjio.core.orchestrator import verify_claims
        outs = [{"tool": "read_file",
                 "text": "toplam 42 satır, 3 fonksiyon"}]
        w = verify_claims("Dosyada 42 satır var.", ["read_file"],
                          tool_outputs=outs)
        assert not any("doğrulanamadı" in x for x in w)

    def test_numeric_claim_missing_warns(self):
        from marjio.core.orchestrator import verify_claims
        outs = [{"tool": "list_dir", "text": "3 öğe listelendi"}]
        w = verify_claims("Testler geçti: 57 test.", ["run_command"],
                          tool_outputs=outs)
        assert any("57 test" in x and "doğrulanamadı" in x for x in w)

    def test_numeric_claim_no_tools_warns(self):
        from marjio.core.orchestrator import verify_claims
        w = verify_claims("Proje 128 dosya içeriyor.", [])
        assert any("128 dosya" in x for x in w)

    def test_numeric_boundary_no_false_match(self):
        from marjio.core.orchestrator import verify_claims
        outs = [{"tool": "read_file", "text": "420 satır bulundu"}]
        w = verify_claims("Dosya 42 satır.", ["read_file"],
                          tool_outputs=outs)
        assert any("42 satir" in x or "42 satır" in x for x in w)

    def test_numeric_no_unit_no_warn(self):
        from marjio.core.orchestrator import verify_claims
        w = verify_claims("Python 3.13 çıktı, %20 daha hızlı.", [])
        assert not any("doğrulanamadı" in x for x in w)

    def test_run_agent_collects_tool_outputs(self):
        from marjio.core.orchestrator import run_agent
        calls = iter([
            '```tool\n{"tool":"read_file","path":"x.txt"}\n```',
            "Tamam, dosya 7 satır.",
        ])
        res = run_agent([{"role": "user", "content": "oku"}],
                        lambda m: next(calls),
                        lambda tc: "dosya içeriği: 7 satır")
        assert res["tool_outputs"] == [
            {"tool": "read_file", "text": "dosya içeriği: 7 satır",
             "args": "{'path': 'x.txt'}"}]


class TestAutonomyIntent:
    def test_otonom_kur(self):
        assert rule_intent("otonom kur") == {"tool": "autonomy_status"}

    def test_otonom_modu_ac(self):
        assert rule_intent("otonom modu ac") == {"tool": "autonomy_status"}

    def test_otonomasi_goster(self):
        assert rule_intent("otonomasi goster") == {"tool": "autonomy_status"}

    def test_otomasyon_ayarla(self):
        assert rule_intent("otomasyon ayarla") == {"tool": "autonomy_status"}

    def test_otonom_olmayan_kacmaz(self):
        # "otomatik" otonom de�il � model'e b�rak�lmal�
        assert rule_intent("otomatik yedekleme ac") is None


class TestSystemInstallIntent:
    def test_node_kur(self):
        i = rule_intent("node.js kur")
        assert i == {"tool": "system_install", "name": "node.js"}

    def test_git_yukle(self):
        i = rule_intent("git yükle")
        assert i == {"tool": "system_install", "name": "git"}

    def test_ffmpeg_install(self):
        i = rule_intent("ffmpeg install et")
        assert i == {"tool": "system_install", "name": "ffmpeg"}

    def test_paket_nodejs(self):
        i = rule_intent("paketler için nodejs kur")
        assert i["tool"] == "system_install" and i["name"] == "nodejs"

    def test_soru_isareti_yok(self):
        # "node kurabilir misin" — soru, mutating niyet üretme
        assert rule_intent("node.js kurabilir misin") is None

    def test_bilgi_sorusu_elenir(self):
        # kurulum fiili yok → None
        assert rule_intent("node.js nedir") is None

    def test_bilinmeyen_arac(self):
        assert rule_intent("blender kur") is None


class TestModelSwitchNaturalLanguage:
    """2.3.5 — model değiştirme doğal dil kalıpları (gece sohbeti 2)."""

    def test_baska_model_next(self):
        i = rule_intent("başka model ile soruma cevap ver")
        assert i == {"tool": "switch_model", "model": "__next__"}

    def test_farkli_model(self):
        i = rule_intent("farklı bir modelle devam edelim")
        assert i == {"tool": "switch_model", "model": "__next__"}

    def test_modeliyle_pattern(self):
        i = rule_intent("qwen 30b modeliyle cevap ver")
        assert i["tool"] == "switch_model" and i["model"] == "qwen 30b"

    def test_bare_model_name(self):
        i = rule_intent("qwen coder 30b")
        assert i["tool"] == "switch_model"

    def test_bare_name_not_question(self):
        i = rule_intent("qwen orada mısın?")
        assert i is None or i.get("tool") != "switch_model"

    def test_conversation_not_switch(self):
        i = rule_intent("gpt ile konuşalım")
        assert i is None or i.get("tool") != "switch_model"

    def test_aktif_modeli_still_works(self):
        i = rule_intent("aktif modeli qwen yap")
        assert i["tool"] == "switch_model" and i["model"] == "qwen"


class TestAutonomousTaskIntent:
    """2.3.5 — 'saat X'te Y yap' → schedule_reminder(type=agent)."""

    def test_otonom_bugun_agent(self):
        i = rule_intent(
            "bunu bugün saat 00:30'da başlatabilir misin otonom "
            "olarak görsel ve video oluştur")
        assert i["tool"] == "schedule_reminder"
        assert i["type"] == "agent" and i["time"] == "00:30"
        assert i["date"]            # bugün → once
        assert "görsel" in i["text"]

    def test_agent_weekly(self):
        i = rule_intent("her cuma 18:00'de görev: haftalık rapor")
        assert i["type"] == "agent" and i["days"] == [4]

    def test_yarin_agent(self):
        i = rule_intent("yarın sabah 9'da agent ile brifing hazırla")
        assert i["type"] == "agent" and i["date"]
        assert i["time"] == "09:00"

    def test_scheduled_video_is_agent_not_now(self):
        i = rule_intent("saat 3'te video oluştur: kedi dansı")
        assert i["tool"] == "schedule_reminder" and i["type"] == "agent"
        # anlık video işi DEĞİL
        assert i.get("prompt") is None

    def test_plain_video_still_now(self):
        i = rule_intent("video oluştur: kedi dansı")
        assert i == {"tool": "video", "prompt": "kedi dansı"}

    def test_bugun_plain_reminder_once(self):
        i = rule_intent("bugün saat 20:00'de annemi ara diye hatırlat")
        assert i["type"] == "once" and i["date"]

    def test_relative_minutes_still_works(self):
        i = rule_intent("5 dakika sonra süt al")
        assert i["type"] == "once" and i["date"]

    def test_autonomy_status_not_hijacked(self):
        i = rule_intent("otonom modu aç")
        assert i == {"tool": "autonomy_status"}
