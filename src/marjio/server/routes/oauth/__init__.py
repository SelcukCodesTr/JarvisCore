"""OAuth hesap bağlama endpoint'leri — tarayıcı onay akışı.

Akış: POST /api/oauth/{p}/start → authorize URL → kullanıcı sağlayıcıda
giriş yapar → GET /api/oauth/callback?code&state → token değişimi +
hesap kaydı → başarı sayfası. GitHub cihaz akışı için POST
/api/oauth/{p}/poll durum sorgular.

Client secret'lar data/oauth_apps.json'da DPAPI ile; token'lar
ConnectionStore/CredentialStore'da DPAPI ile — journal'a yazılmaz.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

router = APIRouter()


def _redirect_uri(request: Request) -> str:
    """Loopback redirect — Google native-app akışı her portu kabul
    eder; diğer sağlayıcılarda kullanıcının kaydettiği adresle aynı
    olmalı (varsayılan :8765)."""
    base = str(request.base_url).rstrip("/")
    return f"{base}/api/oauth/callback"


class AppCredsIn(BaseModel):
    client_id: str = ""
    client_secret: str = ""


class OpenIn(BaseModel):
    open_browser: bool = False


@router.get("/api/oauth/providers")
def oauth_providers():
    from marjio.core import oauth as _oa  # noqa: PLC0415
    return {"providers": _oa.providers_public(),
            "consent": _oa.CONSENT_TEXT}


@router.put("/api/oauth/apps/{provider}")
def oauth_app_save(provider: str, body: AppCredsIn):
    from marjio.core import oauth as _oa  # noqa: PLC0415
    try:
        return {"ok": True, **_oa.save_app_creds(
            provider, body.client_id, body.client_secret)}
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.delete("/api/oauth/apps/{provider}")
def oauth_app_remove(provider: str):
    from marjio.core import oauth as _oa  # noqa: PLC0415
    return {"ok": _oa.remove_app_creds(provider)}


@router.post("/api/oauth/{provider}/start")
def oauth_start(provider: str, request: Request, body: OpenIn | None = None):
    from marjio.core import oauth as _oa  # noqa: PLC0415
    try:
        if _oa.PROVIDERS.get(provider, {}).get("flow") == "device":
            res = _oa.begin_device(provider)
        else:
            res = _oa.begin_flow(provider, _redirect_uri(request))
    except ValueError as e:
        raise HTTPException(400, str(e))
    if body and body.open_browser and res.get("auth_url"):
        try:
            import webbrowser  # noqa: PLC0415
            webbrowser.open(res["auth_url"])
            res["opened"] = True
        except Exception:  # noqa: BLE001
            pass
    return res


@router.post("/api/oauth/{provider}/poll")
def oauth_poll(provider: str, state: str = ""):
    from marjio.core import oauth as _oa  # noqa: PLC0415
    return _oa.poll_device_flow(state)


@router.post("/api/oauth/{provider}/refresh")
def oauth_refresh(provider: str):
    from marjio.core import oauth as _oa  # noqa: PLC0415
    try:
        return _oa.refresh(provider)
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.delete("/api/oauth/{provider}")
def oauth_disconnect(provider: str):
    from marjio.core import oauth as _oa  # noqa: PLC0415
    from marjio.server import app as _srv  # noqa: PLC0415
    ok = _oa.disconnect(provider)
    _srv.journal.append("system",
                        f"OAuth bağlantısı kaldırıldı: {provider}",
                        data={"provider": provider})
    return {"ok": ok}


@router.get("/api/oauth/callback")
def oauth_callback(code: str = "", state: str = "",
                   error: str = "", error_description: str = ""):
    """Sağlayıcı geri dönüşü — token değişimi + HTML sonuç sayfası."""
    from marjio.core import oauth as _oa  # noqa: PLC0415
    if error:
        return HTMLResponse(_result_page(
            ok=False,
            title="Bağlantı tamamlanamadı",
            detail=f"{error}: {error_description}"[:300]))
    try:
        res = _oa.complete_code_flow(state, code)
    except ValueError as e:
        return HTMLResponse(_result_page(ok=False,
                                         title="Bağlantı hatası",
                                         detail=str(e)[:300]))
    except Exception as e:  # noqa: BLE001
        return HTMLResponse(_result_page(ok=False,
                                         title="Bağlantı hatası",
                                         detail=str(e)[:300]))
    return HTMLResponse(_result_page(
        ok=True, title="Hesap bağlandı",
        detail=f"{res.get('account') or ''} — Marjio'ya dönüp "
               "Ayarlar'ı yenileyebilirsin."))


def _result_page(*, ok: bool, title: str, detail: str) -> str:
    color = "#3fb950" if ok else "#f85149"
    icon = "✅" if ok else "❌"
    return f"""<!doctype html><html lang="tr"><head><meta charset="utf-8">
<title>{title}</title><style>
body{{font-family:system-ui,sans-serif;background:#0d1117;color:#e6edf3;
display:flex;align-items:center;justify-content:center;height:100vh;margin:0}}
.c{{text-align:center;max-width:420px;padding:24px}}
h1{{font-size:20px}} p{{color:#8b949e;font-size:14px;line-height:1.5}}
.i{{font-size:42px}}
</style></head><body><div class="c">
<div class="i">{icon}</div><h1 style="color:{color}">{title}</h1>
<p>{detail}</p><p style="margin-top:18px">Bu pencereyi kapatabilirsin.</p>
</div></body></html>"""


from marjio.server import app as _srv  # noqa: E402 — C16
