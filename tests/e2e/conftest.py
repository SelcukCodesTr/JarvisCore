"""e2e ortak fixture'ları — TEK playwright context.

sync_playwright() aynı thread'de ikinci kez açılamaz: sync API
çağrılar arasında event loop'u 'çalışıyor' işaretler
(wait_for_future → asyncio._set_running_loop) ve ikinci
__enter__ 'inside the asyncio loop' hatası verir. Bu yüzden
browser fixture'ı burada session-scope tek örnek olarak tanımlı —
tüm e2e modülleri aynı instance'ı paylaşır.
"""
from __future__ import annotations

import pytest

playwright = pytest.importorskip("playwright")
from playwright.sync_api import sync_playwright  # noqa: E402


@pytest.fixture(scope="session")
def browser():
    with sync_playwright() as p:
        b = p.chromium.launch()
        yield b
        b.close()
