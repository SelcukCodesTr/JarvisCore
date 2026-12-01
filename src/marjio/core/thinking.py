"""Think/reasoning yetenek tespiti — model adından native
düşünme desteği çıkarımı.

Üç kategori:
- ``template``: chat template kwarg ile açılır (Qwen3 instruct
  ``enable_thinking``) → ``chat_template_kwargs`` payload alanı.
- ``effort``: reasoning_effort alanı (gpt-oss harmony).
- ``always``: model zaten her zaman düşünür (qwq, deepseek-r1) —
  ek flag gerekmez, boş dict döner.

Desteklemeyen modellerde {} — çağıran payload'a hiçbir şey eklemez.
Prompt'la 'adım adım düşün' taklidi YAPILMAZ; bu modül yalnızca
modelin gerçekten anladığı flag'leri üretir.
"""

from __future__ import annotations

from typing import Any


def _name(model: Any) -> str:
    for attr in ("name", "path", "id", "alias"):
        v = getattr(model, attr, None)
        if v:
            return str(v).lower()
    return str(model or "").lower()


def payload_extras(model: Any) -> dict[str, Any]:
    """Modele uygun ekstra chat-completion payload alanları.

    llama.cpp ``/v1/chat/completions`` ``chat_template_kwargs`` ve
    ``reasoning_effort`` alanlarını destekler; desteklemeyen sunucu
    bilinmeyen alanları yok sayar (zararsız)."""
    n = _name(model)
    if not n:
        return {}
    # gpt-oss — harmony reasoning effort (low/medium/high)
    if "gpt-oss" in n:
        return {"reasoning_effort": "medium"}
    # Qwen3 instruct ailesi — enable_thinking template kwarg.
    # 'coder' varyantları (Qwen3-Coder, Qwen3-Coder-Next) thinking
    # şablonu taşımaz — dışla.
    if "qwen3" in n and "coder" not in n:
        return {"chat_template_kwargs": {"enable_thinking": True}}
    # qwq / deepseek-r1 / reasoning-adlı modeller zaten sürekli
    # düşünür — flag göndermeye gerek yok.
    return {}


def supports_thinking(model: Any) -> bool:
    return bool(payload_extras(model))


DEEP_ANALYSIS_NOTE = (
    "[DERİN ANALİZ MODU] Bu bir sohbet/analiz sorusu. Cevaplamadan "
    "önce: soruyu alt-parçalara böl, ilgili bilgi ve kuralları topla, "
    "en az bir alternatif yaklaşım ve karşı-örneği değerlendir, "
    "varsayımlarını açıkça yaz. Çelişen noktaları işaretle; emin "
    "olmadığın yerde 'bilmiyorum/doğrulanamadı' de — uydurma.")
