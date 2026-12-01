"""Otonom ajan — smolagents ToolCallingAgent + LiteLLMModel → llama.cpp.

Marjio ToolLayer araçlarını smolagents ``@tool`` fonksiyonlarına
köprüler; ``jobs.start`` ile arka plan işi olarak koşar. Politika
kapıları korunur — onay gerektiren araç ``pending_approval`` döner,
ajan bunu kullanıcıya raporlar (onay akışı yine mevcut pending
sisteminden geçer).

Kullanım::

    from marjio.core import autonomous, jobs
    jid = jobs.start("autonomous", "roadmap uygula", autonomous.run,
                     "roadmap'deki ilk 3 maddeyi uygula",
                     root="C:/proje")
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from . import jobs  # noqa: F401  (yeniden-export kolaylığı)

# run() sonrası doldurulur — çağıran (rescue/jobs) araç kullanımını
# doğrulamak için okur.
last_stats: dict[str, Any] = {}


def _result_text(r: Any) -> str:
    """ToolResult → ajana gidecek metin."""
    try:
        if getattr(r, "ok", False):
            data = getattr(r, "data", None) or {}
            if isinstance(data, dict):
                for k in ("text", "content", "output", "stdout",
                          "message"):
                    if data.get(k):
                        return str(data[k])[:6000]
                return json.dumps(data, ensure_ascii=False)[:6000]
            return str(data)[:6000]
        data = getattr(r, "data", None) or {}
        if isinstance(data, dict):
            if data.get("pending_approval"):
                return ("ONAY GEREKLİ — işlem kullanıcı onayı "
                        "bekliyor; bu adımı atlayıp raporla.")
            return ("ARAÇ HATASI: "
                    + str(data.get("error")
                          or data.get("reason") or data)[:800])
        return f"ARAÇ HATASI: {data}"[:800]
    except Exception:  # noqa: BLE001
        return str(r)[:6000]


def _abs(path: str, root: str) -> str:
    """Göreli yolu proje köküne bağlar; mutlak yollar aynen."""
    p = Path(str(path)).expanduser()
    if not p.is_absolute() and root:
        p = Path(root) / p
    return str(p)


def _jail(path: str, root: str) -> str | None:
    """Kök dışı erişim koruması — çözümlenmiş yol proje kökü
    dışına çıkıyorsa (mutlak yol, ``..`` kaçışı) ajanı durdurur.

    Saha vakası: WebPage projesinin root_path'i Desktop'tı —
    smolagents ajanı kökte listeleyip JarvisCore-ADR gibi alakasız
    dizinlere saptı, sonra 'neyi istediğinizi belirtin' meta-cevabı
    üretip başarı sayıldı. Kök verilmişse tüm fs_* araçları
    yalnız kök altına inebilir."""
    if not root:
        return None
    try:
        rp = Path(root).resolve()
        p = Path(_abs(path, root)).resolve()
        if p != rp and rp not in p.parents:
            return ("KÖK DIŞI ERİŞİM REDDEDİLDİ — proje kökü "
                    f"{rp} altındaki yolları kullan "
                    "(göreli yol ver).")
    except Exception:  # noqa: BLE001
        pass
    return None


def build_agent(task_root: str = "", max_steps: int = 25):
    """smolagents agent + ToolLayer köprülü araç seti döner.

    Model: llama.cpp'nin OpenAI-uyumlu /v1 ucu (127.0.0.1:8085).
    Model adı /v1/models'ten dinamik alınır — aktif model her neyse
    o kullanılır (kullanıcı model değiştirdikçe ajan da onu sürer).
    """
    from smolagents import LiteLLMModel, ToolCallingAgent, tool
    # llm nesnesi server/app global'i (LlamaCppServer örneği) —
    # core.models facade'inde yok; tembel import ile çözülür.
    try:
        from marjio.server import app as _srv  # noqa: PLC0415
        _base = str(getattr(_srv.llm, "base_url", "")
                    or "http://127.0.0.1:8085")
    except Exception:  # noqa: BLE001
        _base = "http://127.0.0.1:8085"

    def _model_name() -> str:
        try:
            import urllib.request
            with urllib.request.urlopen(
                    f"{_base}/v1/models", timeout=5) as r:
                data = json.loads(r.read().decode("utf-8"))
            ids = [m.get("id") for m in data.get("data", [])]
            if ids:
                return str(ids[0])
        except Exception:  # noqa: BLE001
            pass
        return "local-model"

    root = task_root or ""

    @tool
    def fs_list_dir(path: str = ".") -> str:
        """Dizini listeler.

        Args:
            path: Liste'lenecek dizin; göreli yol proje köküne bağlanır.
        """
        _bad = _jail(path, root)
        if _bad:
            return _bad
        _tl = _tool_layer()
        return _result_text(_tl.list_dir(_abs(path, root)))

    @tool
    def fs_read_file(path: str, max_chars: int = 12000) -> str:
        """Dosya okur.

        Args:
            path: Okunacak dosya; göreli yol proje köküne bağlanır.
            max_chars: Döndürülecek en fazla karakter sayısı.
        """
        _bad = _jail(path, root)
        if _bad:
            return _bad
        _tl = _tool_layer()
        return _result_text(_tl.read_file(_abs(path, root)))[:max_chars]

    @tool
    def fs_write_file(path: str, content: str) -> str:
        """Dosya yazar/üzerine yazar.

        Args:
            path: Hedef dosya; göreli yol proje köküne bağlanır.
            content: Dosyaya yazılacak tam içerik.
        """
        _bad = _jail(path, root)
        if _bad:
            return _bad
        _tl = _tool_layer()
        return _result_text(_tl.write_file(_abs(path, root), content))

    @tool
    def fs_create_dir(path: str) -> str:
        """Dizin oluşturur.

        Args:
            path: Oluşturulacak dizin; göreli yol proje köküne bağlanır.
        """
        _bad = _jail(path, root)
        if _bad:
            return _bad
        _tl = _tool_layer()
        return _result_text(_tl.create_dir(_abs(path, root)))

    @tool
    def fs_edit_file(path: str, old: str, new: str) -> str:
        """Dosyada metin değişimi yapar.

        Args:
            path: Düzenlenecek dosya; göreli yol proje köküne bağlanır.
            old: Değiştirilecek tam eşleşen metin.
            new: yerine yazılacak metin.
        """
        _bad = _jail(path, root)
        if _bad:
            return _bad
        _tl = _tool_layer()
        return _result_text(_tl.edit_file(_abs(path, root), old, new))

    @tool
    def run_command(command: str, cwd: str = "") -> str:
        """Kabuk komutu çalıştırır (test, build, git vb.).

        Args:
            command: Çalıştırılacak komut satırı.
            cwd: Çalışma dizini; boşsa proje kökü kullanılır.
        """
        _bad = _jail(cwd or ".", root)
        if _bad:
            return _bad
        _tl = _tool_layer()
        wd = _abs(cwd, root) if cwd else (_abs(".", root) or None)
        return _result_text(_tl.run_command(command, cwd=wd))

    model = LiteLLMModel(
        model_id=f"openai/{_model_name()}",
        api_base=f"{_base}/v1",
        api_key="marjio-local",
        temperature=0.2,
    )
    agent = ToolCallingAgent(
        tools=[fs_list_dir, fs_read_file, fs_write_file,
               fs_create_dir, fs_edit_file, run_command],
        model=model,
        max_steps=max_steps,
        instructions=(
            "Sen Marjio'nun otonom ajanısın. Görevi adım adım "
            "tamamla: önce keşfet (list_dir/read_file), sonra "
            "uygula (write_file/edit_file/run_command), en son "
            "doğrula. Her iddia ettiğin dosya/komut için gerçekten "
            "araç çalıştırmış ol — uydurma 'tamamlandı' deme. "
            "Her adımda en az bir araç ÇAĞIR; sadece metin, plan "
            "veya komut tarifi üretme — komutları metin olarak "
            "yazma, run_command/fs_* araçlarıyla ÇALIŞTIR. "
            "Onay gerektiren araç ONAY GEREKLİ dönerse o adımı "
            "atla ve raporda belirt. İş bitince final_answer ile "
            "ne yaptığını özetle."),
    )
    return agent


def _tool_layer():
    """ToolLayer INSTANCE'ı — server/app global'i. ('from .tools
    import tools' modülden import eder; araçlar yalnızca app'teki
    PolicyEngine'li örnekte vardır.)"""
    from marjio.server import app as _srv  # noqa: PLC0415
    tl = getattr(_srv, "tools", None)
    if tl is None:
        raise RuntimeError("ToolLayer kullanılamıyor — Marjio "
                           "sunucusu içinde çalışmalı.")
    return tl


_J = None


def _journal():
    """Journal INSTANCE'ı — server çalışıyorsa app global'i, değilse
    aynı jsonl'e kendi örneği. ('from . import journal' modülü
    döndürür; .append yalnızca Journal instance'ında var.)"""
    global _J
    try:
        from marjio.server import app as _srv  # noqa: PLC0415
        if getattr(_srv, "journal", None) is not None:
            return _srv.journal
    except Exception:  # noqa: BLE001
        pass
    if _J is None:
        from .journal import Journal  # noqa: PLC0415
        _J = Journal(Path(__file__).resolve().parents[3]
                     / "data" / "journal.jsonl")
    return _J


def _tool_call_count(agent) -> int:
    """smolagents agent'ın çalıştırdığı gerçek araç çağrısı sayısı.

    ``agent.memory.steps`` ActionStep nesneleri tutar; her birinin
    ``tool_calls`` listesi ToolCall(.name) içerir. final_answer
    çağrıları hariç tutulur (araçsız 'başarı' = başarısızlık)."""
    n = 0
    try:
        steps = getattr(getattr(agent, "memory", None), "steps", None)
        for step in steps or []:
            for tc in (getattr(step, "tool_calls", None) or []):
                name = getattr(tc, "name", None)
                if name is None and isinstance(tc, dict):
                    name = tc.get("name")
                if name and name != "final_answer":
                    n += 1
    except Exception:  # noqa: BLE001
        pass
    return n


def _narrow_root(root: str, task: str) -> str:
    """Görev metninde geçen ve kök altında VAR OLAN alt dizini bulup
    çalışma kökünü daraltır.

    Saha vakası: 'WebPage' projesinin root_path'i Desktop'tı —
    smolagents ajanı Desktop'ta dolaşıp JarvisCore'a saptı. Görev
    'webpage' der ve Desktop\\webpage dizini varsa kök oraya çekilir."""
    if not root:
        return root
    try:
        rd = Path(root)
        if not rd.is_dir():
            return root
        words = re.findall(r"[a-zA-ZÇĞİÖŞÜçğıöşü0-9_\-]{3,}",
                           task or "")
        # Uzun eşleşmeleri öne al — 'webpage/assets' gibi iç içe
        # yollar da yakalanır (kelime sırası korunur).
        best: Path | None = None
        for w in words:
            cand = rd / w
            if cand.is_dir() and (best is None
                                  or len(str(cand)) > len(str(best))):
                best = cand
        return str(best) if best else root
    except Exception:  # noqa: BLE001
        return root


def run(task: str, root: str = "", max_steps: int = 25,
        jid: str | None = None) -> str:
    """Otonom görevi çalıştırır; jobs.start worker'ı için.

    Dönüş: final_answer metni (job detail'e yazılır)."""
    journal = _journal()
    root = _narrow_root(root, task)
    agent = build_agent(task_root=root, max_steps=max_steps)
    # UI işlerinde craft-skill kuralları (animasyon/typography) ajan
    # talimatlarına eklenir — kullanıcı 'animasyon' demek zorunda değil.
    try:
        from . import skillpacks as _sp
        _sk = _sp.instructions_for_task(task)
        if _sk:
            agent.instructions = ((agent.instructions or "")
                                  + "\n\n" + _sk[:1800])
    except Exception:  # noqa: BLE001
        pass
    journal.append("autonomous", f"Otonom görev başladı: {task[:120]}",
                   data={"task": task[:500], "root": root,
                         "jid": jid})
    try:
        out = agent.run(task)
    except Exception as e:  # noqa: BLE001
        journal.append("autonomous", f"Otonom görev hatası: {e}",
                       data={"task": task[:300]})
        raise
    tcs = _tool_call_count(agent)
    # Sıfır-araç denemesi: model ilk turda metin/plan üretti —
    # bir kez ZORUNLU-araç talimatıyla tekrar dene (saha vakası:
    # 'projeyi analiz et' narration döndü, hiçbir şey yapmadı).
    if tcs == 0:
        try:
            agent.instructions = (
                (agent.instructions or "")
                + "\n\nÖNCEKİ DENEMEN ARAÇ KULLANMADI — sadece "
                  "anlatım/plan ürettin ve hiçbir iş yapmadın. "
                  "BU SEFER ZORUNLU: görevi başlatmadan önce "
                  "fs_list_dir veya fs_read_file ÇAĞIR; komut "
                  "tarifi yazma, run_command ile çalıştır. "
                  "Araç çağırmadan final_answer YASAK.")
            out2 = agent.run(task)
            tcs2 = _tool_call_count(agent)
            if tcs2 > 0 or not str(out).strip():
                out, tcs = out2, tcs2
            journal.append("autonomous",
                           f"Otonom kurtarma retry: {tcs2} araç",
                           data={"first_tcs": 0, "retry_tcs": tcs2})
        except Exception as _re:  # noqa: BLE001
            journal.append("autonomous", "Otonom retry hatası",
                           data={"error": str(_re)[:200]})
    global last_stats
    last_stats = {"tool_calls": tcs}
    journal.append("autonomous", "Otonom görev bitti",
                   data={"task": task[:300],
                         "answer": str(out)[:1000],
                         "tool_calls": tcs})
    return str(out)
