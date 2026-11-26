"""Harici LLM sağlayıcı köprüsü — LiteLLM + Instructor (opsiyonel).

Jarvis'in birincil LLM yolu llama.cpp sunucusudur; bu modül ek
sağlayıcılar (OpenAI, Anthropic, OpenRouter vb.) ve yapılandırılmış
çıktı (instructor) için ince bir katmandır. Tüm bağımlılıklar tembel
yüklenir — paketler kurulu değilse özellik sessizce devre dışı kalır,
ana akış etkilenmez.

Kullanım:
    from jarviscore.core import extllm
    if extllm.available():
        txt = extllm.complete("gpt-4o-mini", [{"role":"user","content":"..."}])
"""

from __future__ import annotations

import os
from typing import Any

_litellm = None
_instructor = None
_load_err: str | None = None


def _load():
    """litellm + instructor'ı bir kez yükler; hata varsa None."""
    global _litellm, _instructor, _load_err
    if _litellm is not None or _load_err is not None:
        return _litellm is not None
    try:
        import litellm  # noqa: PLC0415
        import instructor  # noqa: PLC0415
        _litellm = litellm
        _instructor = instructor
        return True
    except Exception as e:  # noqa: BLE001 — opsiyonel bağımlılık
        _load_err = str(e)[:200]
        return False


def available() -> bool:
    return _load()


def load_error() -> str | None:
    _load()
    return _load_err


def complete(model: str, messages: list[dict], *,
             api_base: str | None = None, api_key: str | None = None,
             max_tokens: int = 1024, temperature: float = 0.3,
             timeout: int = 120, **extra: Any) -> str:
    """LiteLLM üzerinden tek seferlik tamamlama.

    ``model`` LiteLLM model dizgisidir ("openai/gpt-4o-mini",
    "ollama/llama3"...). Yerel llama-server için::

        complete("openai/<model-adı>", msgs,
                 api_base="http://localhost:8080/v1",
                 api_key="local")

    Ortam değişkenleri (OPENAI_API_KEY vb.) litellm tarafından okunur.
    """
    if not _load():
        raise RuntimeError(f"litellm/instructor yüklenemedi: {_load_err}")
    kwargs: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "max_tokens": max_tokens,
        "temperature": temperature,
        "timeout": timeout,
        **extra,
    }
    if api_base:
        kwargs["api_base"] = api_base
    if api_key:
        kwargs["api_key"] = api_key
    resp = _litellm.completion(**kwargs)
    try:
        return resp.choices[0].message.content or ""
    except Exception:  # noqa: BLE001
        return str(resp)


def structured(model: str, messages: list[dict], response_model: type,
               *, api_base: str | None = None, api_key: str | None = None,
               max_retries: int = 2, **extra: Any) -> Any:
    """Instructor ile Pydantic şemalı yapılandırılmış çıktı.

    Model çıktısı ``response_model``'e doğrulanarak döner; doğrulama
    başarısızsa instructor yeniden dener (max_retries).
    """
    if not _load():
        raise RuntimeError(f"litellm/instructor yüklenemedi: {_load_err}")
    client = _instructor.from_litellm(_litellm.completion,
                                      max_retries=max_retries)
    kwargs: dict[str, Any] = {
        "model": model,
        "messages": messages,
        **extra,
    }
    if api_base:
        kwargs["api_base"] = api_base
    if api_key:
        kwargs["api_key"] = api_key
    return client.chat.completions.create(response_model=response_model,
                                          **kwargs)


def status() -> dict:
    ok = _load()
    return {
        "litellm": ok,
        "instructor": ok,
        "error": _load_err if not ok else None,
        "providers": sorted(
            k for k in os.environ
            if k.endswith("_API_KEY") and os.environ.get(k)),
    }
