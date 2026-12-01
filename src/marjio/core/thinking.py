"""Think/reasoning yetenek tespiti — GGUF chat_template + model adı.

İki katmanlı tespit:
1. **GGUF metadata** (birincil): ``tokenizer.chat_template`` string'i
   ``enable_thinking`` / ``reasoning_effort`` içeriyorsa model native
   thinking destekler — topluluk merge'leri ve isimlendirme
   varyantları için isim tahmininden güvenilir.
2. **İsim sezgiseli** (yedek): GGUF okunamazsa qwen3(non-coder) /
   gpt-oss kalıpları.

``always`` düşünen modeller (qwq, deepseek-r1) ek flag almaz —
zaten her zaman reasoning üretirler.

Prompt'la 'adım adım düşün' taklidi YAPILMAZ; bu modül yalnızca
modelin template'inin gerçekten anladığı alanları üretir.
"""

from __future__ import annotations

import json
import struct
import urllib.error
import urllib.request
from functools import lru_cache
from pathlib import Path
from typing import Any

_PROBE_FILE = Path(__file__).resolve().parents[3] / "data" / \
    "thinking_probe.json"
_probe_mem: dict[str, bool | None] = {}
_probe_disk: dict[str, bool | None] | None = None

_TEMPLATE_KEY = b"tokenizer.chat_template"
# GGUF değer tipi → atlama için temel boyutlar (llama_gguf ile aynı)
_SZ = {0: 1, 1: 1, 2: 2, 3: 2, 4: 4, 5: 4, 6: 4, 7: 1,
       10: 8, 11: 8, 12: 8}


@lru_cache(maxsize=64)
def _template_flags(path: str) -> tuple[bool, bool]:
    """GGUF chat_template'inden (enable_thinking, reasoning_effort)
    varlığını döndürür. Dosya yoksa/okunamazsa (False, False)."""
    try:
        with open(path, "rb") as f:
            head = f.read(24)
            if len(head) < 24 or head[:4] != b"GGUF":
                return (False, False)
            _magic, _ver, _nt, n_kv = struct.unpack("<4sIQQ", head)
            for _ in range(min(n_kv, 400)):
                klen_b = f.read(8)
                if len(klen_b) < 8:
                    return (False, False)
                klen = struct.unpack("<Q", klen_b)[0]
                key = f.read(min(klen, 1 << 20))
                vb = f.read(4)
                if len(vb) < 4:
                    return (False, False)
                vtype = struct.unpack("<I", vb)[0]
                if key == _TEMPLATE_KEY and vtype == 8:
                    slen_b = f.read(8)
                    if len(slen_b) < 8:
                        return (False, False)
                    slen = struct.unpack("<Q", slen_b)[0]
                    tpl = f.read(min(slen, 1 << 20)).decode(
                        "utf-8", "replace")
                    return ("enable_thinking" in tpl,
                            "reasoning_effort" in tpl)
                # Değer atlama — tip 8 STRING, 9 ARRAY, diğer skaler
                if vtype == 8:
                    sl = struct.unpack("<Q", f.read(8))[0]
                    f.seek(min(sl, 1 << 30), 1)
                elif vtype == 9:
                    et = struct.unpack("<I", f.read(4))[0]
                    al = struct.unpack("<Q", f.read(8))[0]
                    if et == 8:
                        for _s in range(min(al, 2_000_000)):
                            sl = struct.unpack("<Q", f.read(8))[0]
                            f.seek(min(sl, 1 << 30), 1)
                    else:
                        esz = _SZ.get(et)
                        if esz is None or al > 10_000_000:
                            return (False, False)
                        f.seek(esz * al, 1)
                else:
                    sz = _SZ.get(vtype)
                    if sz is None:
                        return (False, False)
                    f.seek(sz, 1)
    except Exception:  # noqa: BLE001 — GGUF yok/bozuk
        return (False, False)
    return (False, False)


def _name(model: Any) -> str:
    for attr in ("name", "path", "id", "alias"):
        v = getattr(model, attr, None)
        if v:
            return str(v).lower()
    return str(model or "").lower()


def payload_extras(model: Any, *, effort: str | None = None
                   ) -> dict[str, Any]:
    """Modele uygun ekstra chat-completion payload alanları.

    ``effort``: kullanıcının thinking_effort ayarı ('', 'xhigh',
    'medium', 'low'). Boşsa template-effort destekleyen modellerde
    'medium' varsayılır (xhigh default'u yerel modelde çok yavaş);
    gpt-oss'ta 'high' normalizasyonu yapılır.
    """
    n = _name(model)
    path = str(getattr(model, "path", "") or "")
    has_en, has_eff = _template_flags(path) if path else (False, False)

    # gpt-oss — harmony reasoning_effort (low/medium/high)
    if "gpt-oss" in n:
        eff = {"xhigh": "high"}.get(effort or "", effort or "medium")
        return {"reasoning_effort": eff}

    # Template'te enable_thinking varsa native thinking — isimden
    # bağımsız (topluluk merge'leri dahil). reasoning_effort da
    # template'teyse ayarla; yoksa yalnız enable_thinking gönder.
    if has_en or ("qwen3" in n and "coder" not in n):
        kw: dict[str, Any] = {"enable_thinking": True}
        if has_eff:
            kw["reasoning_effort"] = effort or "medium"
        return {"chat_template_kwargs": kw}

    # qwq / deepseek-r1 / reasoning-adlı modeller zaten sürekli
    # düşünür — flag göndermeye gerek yok.
    return {}


def supports_thinking(model: Any) -> bool:
    return bool(payload_extras(model))


def disable_extras(model: Any) -> dict[str, Any]:
    """Normal turlarda thinking'i KAPATAN payload — Qwen3.8 gibi
    template'i thinking'i varsayılan-açık modellerde her 'merhaba'ya
    xhigh akıl yürütme harcanmasın diye. Yalnız template'in
    enable_thinking'i gerçekten okuduğu modellerde döner; gpt-oss'ta
    reasoning_effort=low en yakınıdır."""
    n = _name(model)
    path = str(getattr(model, "path", "") or "")
    has_en, _has_eff = (_template_flags(path) if path
                        else (False, False))
    if has_en or ("qwen3" in n and "coder" not in n):
        return {"chat_template_kwargs": {"enable_thinking": False}}
    if "gpt-oss" in n:
        return {"reasoning_effort": "low"}
    return {}


# --- Sunucu yetenek probu ------------------------------------------
# chat_template_kwargs desteği sunucu sürümüne bağlı (llama.cpp
# ~b5000+). Eski sunucu alanı sessizce yok sayar — model 'düşünüyor'
# sanılır ama flag ulaşmaz. _native_probe deseni: model başına bir
# kezlik probe, disk-cache'li.
#
# İki probe biçimi:
# - reasoning_effort'lu template: GEÇERSİZ effort değeri gönderilir —
#   template raise_exception üretirse kwargs ulaşmıştır (ucuz, tek
#   istek); yok sayılırsa normal 200 döner.
# - yalnız enable_thinking'li template: iki küçük üretim — kwargs'sız
#   (default thinking açık → reasoning_content beklenir) ve
#   enable_thinking=false (reasoning kaybolmalı). Ayırt edilemezse
#   None → flag yine de gönderilir (zararsız).


def _post(base_url: str, payload: dict, timeout: int = 180) -> dict:
    data = json.dumps(payload).encode()
    req = urllib.request.Request(
        f"{base_url}/v1/chat/completions", data=data,
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


def _reasoning_of(resp: dict) -> str:
    try:
        return str(resp["choices"][0]["message"].get(
            "reasoning_content") or "")
    except Exception:  # noqa: BLE001
        return ""


def _probe(base_url: str, model: Any) -> bool | None:
    path = str(getattr(model, "path", "") or "")
    n = _name(model)
    has_en, has_eff = (_template_flags(path) if path
                       else (False, False))
    if not (has_en or has_eff or "gpt-oss" in n):
        return False
    try:
        if has_eff:
            # Geçersiz effort — template doğruluyorsa hata, yok
            # sayılıyorsa normal cevap.
            try:
                _post(base_url, {
                    "messages": [{"role": "user",
                                  "content": "merhaba"}],
                    "max_tokens": 1, "temperature": 0,
                    "chat_template_kwargs": {
                        "reasoning_effort": "__probe_invalid__"}})
                return False   # hata yok → kwargs ulaşmadı
            except urllib.error.HTTPError:
                return True    # template raise etti → ulaştı
            except Exception:  # noqa: BLE001
                return None    # ağ vb. — karar verilemedi
        # enable_thinking-only template — üretim probu
        msgs = [{"role": "user",
                 "content": "1'den 20'ye sayıların toplamı kaç? "
                            "Adım adım düşün."}]
        base = _post(base_url, {"messages": msgs, "max_tokens": 400,
                                "temperature": 0})
        base_has = bool(_reasoning_of(base))
        off = _post(base_url, {"messages": msgs, "max_tokens": 400,
                               "temperature": 0,
                               "chat_template_kwargs": {
                                   "enable_thinking": False}})
        off_has = bool(_reasoning_of(off))
        if base_has and not off_has:
            return True     # kwargs etkili — thinking kapatılabildi
        if off_has:
            return False    # kapatılamadı → sunucu yok sayıyor
        return None         # default zaten düşünmüyor — belirsiz
    except Exception:  # noqa: BLE001
        return None


def _load_disk() -> dict[str, bool | None]:
    global _probe_disk
    if _probe_disk is None:
        try:
            _probe_disk = {
                str(k): (None if v is None else bool(v))
                for k, v in json.loads(
                    _PROBE_FILE.read_text(encoding="utf-8")
                ).items()}
        except Exception:  # noqa: BLE001
            _probe_disk = {}
    return _probe_disk


def supported(base_url: str, model: Any) -> bool | None:
    """Sunucunun chat_template_kwargs'ı gerçekten uygulayıp
    uygulamadığı. None = belirsiz (flag yine de gönderilir —
    zararsız); False = eski sunucu, flag gönderme."""
    key = f"{base_url}|{getattr(model, 'path', '') or _name(model)}"
    if key in _probe_mem:
        return _probe_mem[key]
    disk = _load_disk()
    if key in disk:
        _probe_mem[key] = disk[key]
        return disk[key]
    res = _probe(base_url, model)
    _probe_mem[key] = res
    if res is not None:
        # Yalnız kesin sonuçlar kalıcı — None (sunucu down/belirsiz)
        # sonraki açılışta yeniden denensin.
        try:
            disk = _load_disk()
            disk[key] = res
            _PROBE_FILE.parent.mkdir(parents=True, exist_ok=True)
            _PROBE_FILE.write_text(json.dumps(disk), encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass
    return res


DEEP_ANALYSIS_NOTE = (
    "[DERİN ANALİZ MODU] Bu bir sohbet/analiz sorusu. Cevaplamadan "
    "önce: soruyu alt-parçalara böl, ilgili bilgi ve kuralları topla, "
    "en az bir alternatif yaklaşım ve karşı-örneği değerlendir, "
    "varsayımlarını açıkça yaz. Çelişen noktaları işaretle; emin "
    "olmadığın yerde 'bilmiyorum/doğrulanamadı' de — uydurma.")
