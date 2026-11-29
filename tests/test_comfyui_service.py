"""Faz H/4 — ComfyUI kalıcı/yapılandırılabilir servis testleri.

Gerçek ağ ve gerçek ComfyUI süreci asla kullanılmaz: HTTP yoklaması ve
Popen/Run çağrıları mock'lanır. media_cli modülü her testte ortam
değişkenleriyle sıfırdan yüklenir (modül sabitleri import anında hesaplanır).
"""
from __future__ import annotations

import importlib.util
import itertools
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from marjio.core.media import MediaService
from marjio.core.settings import SCHEMA

ROOT = Path(__file__).resolve().parents[1]
CLI_PATH = ROOT / "tools" / "media" / "media_cli.py"
_MOD_IDS = itertools.count()


@pytest.fixture
def load_cli(monkeypatch):
    """media_cli.py'yi verilen COMFY_* ortamıyla taze yükler."""
    def _load(env=None):
        for key in ("COMFY_URL", "COMFY_PORT", "COMFY_EXTRA_ARGS",
                    "COMFY_AUTOSTART", "COMFY_PROBE_TIMEOUT"):
            monkeypatch.delenv(key, raising=False)
        for key, value in (env or {}).items():
            monkeypatch.setenv(key, str(value))
        spec = importlib.util.spec_from_file_location(
            f"media_cli_test_{next(_MOD_IDS)}", CLI_PATH)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod
    return _load


# (a) ayar şeması --------------------------------------------------------

def test_settings_schema_has_comfyui_keys():
    media = SCHEMA["media"]
    assert media["comfyui_autostart"].type == "bool"
    assert media["comfyui_autostart"].default is True
    assert media["comfyui_url"].type == "str"
    assert media["comfyui_url"].default == "http://127.0.0.1:8188"
    assert media["comfyui_port"].type == "int"
    assert media["comfyui_port"].default == 8188
    assert media["comfyui_extra_args"].default == ""


# (b) erişilebilir servise dokunulmaz ------------------------------------

def test_comfy_start_does_not_spawn_when_reachable(monkeypatch, load_cli):
    cli = load_cli({"COMFY_URL": "http://127.0.0.1:9999/",
                    "COMFY_PORT": "9999"})
    assert cli.COMFY_BASE == "http://127.0.0.1:9999"
    monkeypatch.setattr(cli, "_comfy_up", lambda: True)
    calls = []
    monkeypatch.setattr(cli.subprocess, "Popen",
                        lambda *a, **k: calls.append((a, k)))
    assert cli._comfy_start() is True
    assert calls == []


def test_comfy_status_is_pure(monkeypatch, load_cli):
    """comfy-status yolu Popen çağırmaz — sadece yoklar."""
    cli = load_cli({"COMFY_AUTOSTART": "0"})
    monkeypatch.setattr(cli, "_comfy_up", lambda: False)
    monkeypatch.setattr(cli.subprocess, "Popen",
                        lambda *a, **k: pytest.fail("comfy_status spawned"))
    st = cli.comfy_status()
    assert st["reachable"] is False
    assert st["autostart"] is False
    assert st["url"] == "http://127.0.0.1:8188"
    assert st["port"] == 8188
    assert st["process_running"] is False


# (c) yapılandırılmış port/bayraklarla başlatma ---------------------------

def test_comfy_start_spawns_with_configured_port_and_flags(
        monkeypatch, load_cli, tmp_path):
    cli = load_cli({
        "COMFY_URL": "http://127.0.0.1:9999",
        "COMFY_PORT": "9999",
        "COMFY_EXTRA_ARGS": "--normalvram --force-fp16",
    })
    monkeypatch.setattr(cli, "COMFY_DIR", tmp_path)
    (tmp_path / "main.py").write_text("# stub", encoding="utf-8")
    probes = iter([False, True])  # ilk yoklama: kapalı, spawn sonrası: ayakta
    monkeypatch.setattr(cli, "_comfy_up", lambda: next(probes))

    calls = []

    class _Proc:
        def poll(self):
            return None

    def _fake_popen(args, **kwargs):
        calls.append((args, kwargs))
        return _Proc()

    monkeypatch.setattr(cli.subprocess, "Popen", _fake_popen)
    assert cli._comfy_start() is True
    assert len(calls) == 1
    cmd, kwargs = calls[0]
    assert cmd[cmd.index("--port") + 1] == "9999"
    assert "--lowvram" in cmd              # eski varsayılan korundu
    assert "--disable-auto-launch" in cmd
    assert "--normalvram" in cmd and "--force-fp16" in cmd
    assert kwargs["cwd"] == str(tmp_path)
    expected_flags = (
        getattr(cli.subprocess, "DETACHED_PROCESS", 0)
        | getattr(cli.subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        | getattr(cli.subprocess, "CREATE_NO_WINDOW", 0))
    assert kwargs["creationflags"] == expected_flags


def test_comfy_start_respects_autostart_off(monkeypatch, load_cli, tmp_path):
    cli = load_cli({"COMFY_AUTOSTART": "0"})
    monkeypatch.setattr(cli, "COMFY_DIR", tmp_path)
    (tmp_path / "main.py").write_text("# stub", encoding="utf-8")
    monkeypatch.setattr(cli, "_comfy_up", lambda: False)
    monkeypatch.setattr(cli.subprocess, "Popen",
                        lambda *a, **k: pytest.fail("autostart off spawned"))
    assert cli._comfy_start() is False


# (d) MediaService durumu -------------------------------------------------

@pytest.mark.parametrize("reachable", [True, False])
def test_media_status_reports_comfy_health(monkeypatch, reachable):
    svc = MediaService(python="python", cli="cli.py")
    monkeypatch.setattr(svc, "comfyui_status", lambda: {
        "reachable": reachable, "url": "http://127.0.0.1:8188",
        "autostart": True, "port": 8188, "extra_args": ""})
    st = svc.status()
    assert st["image"]["reachable"] is reachable
    assert st["image"]["url"] == "http://127.0.0.1:8188"
    assert st["image"]["autostart"] is True
    assert st["image"]["engine"] == "comfyui"
    assert st["image"]["model"] == "Z-Image-Turbo (ComfyUI)"
    assert "ready" in st["image"]


def test_comfyui_status_probe_is_non_spawning(monkeypatch):
    import urllib.request

    class _Resp:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return False

    urls = []
    monkeypatch.setattr(
        urllib.request, "urlopen",
        lambda url, timeout: urls.append((url, timeout)) or _Resp())
    monkeypatch.setattr(subprocess, "Popen",
                        lambda *a, **k: pytest.fail("probe spawned a process"))
    svc = MediaService()
    svc.comfyui_configure(url="http://example.test:1234", port=1234)
    st = svc.comfyui_status()
    assert st["reachable"] is True
    assert urls == [("http://example.test:1234/system_stats",
                     svc.comfyui_probe_timeout)]


def test_ensure_started_is_one_shot_and_passes_env(monkeypatch):
    svc = MediaService()
    svc.comfyui_configure(autostart=True, url="http://127.0.0.1:7777",
                          port=7777, extra_args="--normalvram")
    monkeypatch.setattr(svc, "comfyui_status", lambda: {
        "reachable": False, "url": svc.comfyui_url,
        "autostart": True, "port": svc.comfyui_port, "extra_args": ""})
    calls = []
    monkeypatch.setattr(
        svc, "_run",
        lambda args, timeout=None: calls.append((args, timeout)) or {"ok": True})
    first = svc.comfyui_ensure_started()
    assert first["ok"] is True and first["status"] == "started"
    assert calls == [(["comfy-start"], 180)]
    env = svc._comfy_env()
    assert env["COMFY_URL"] == "http://127.0.0.1:7777"
    assert env["COMFY_PORT"] == "7777"
    assert env["COMFY_EXTRA_ARGS"] == "--normalvram"
    assert env["COMFY_AUTOSTART"] == "1"
    second = svc.comfyui_ensure_started()
    assert second["status"] == "already_checked"
    assert len(calls) == 1  # süreç başına tek sefer


def test_apply_settings_wires_comfyui_config(monkeypatch):
    import marjio.server.app as srv
    for attr in ("comfyui_autostart", "comfyui_url", "comfyui_port",
                 "comfyui_extra_args"):
        monkeypatch.setattr(srv.media, attr, getattr(srv.media, attr))
    fake = {"media": {
        "comfyui_autostart": False,
        "comfyui_url": "http://127.0.0.1:9000",
        "comfyui_port": 9000,
        "comfyui_extra_args": "--normalvram",
    }}
    monkeypatch.setattr(srv.settings, "all", lambda: fake)
    srv._apply_settings("media", {})
    assert srv.media.comfyui_autostart is False
    assert srv.media.comfyui_url == "http://127.0.0.1:9000"
    assert srv.media.comfyui_port == 9000
    assert srv.media.comfyui_extra_args == "--normalvram"


def test_apply_settings_derives_url_from_port(monkeypatch):
    """Yalnızca comfyui_port elle ayarlıysa URL ondan türetilir —
    aksi halde spawn yeni portta açılır ama sağlık kontrolü eski
    URL'i yoklar (120 sn timeout → failed)."""
    import marjio.server.app as srv
    fake_all = {"media": {
        "comfyui_autostart": True,
        "comfyui_url": "http://127.0.0.1:8188",   # varsayılan, yazılmadı
        "comfyui_port": 8288,
        "comfyui_extra_args": "",
    }}
    fake_stored = {"media": {"comfyui_port": 8288}}
    monkeypatch.setattr(srv.settings, "all", lambda: fake_all)
    monkeypatch.setattr(srv.settings, "stored",
                        lambda g: fake_stored.get(g, {}))
    srv._apply_settings("media", {})
    assert srv.media.comfyui_port == 8288
    assert srv.media.comfyui_url == "http://127.0.0.1:8288"


def test_apply_settings_derives_port_from_url(monkeypatch):
    """Ters yön: yalnızca comfyui_url elle ayarlıysa port URL'den
    türetilir (spawn --port argümanı tutarlı kalsın)."""
    import marjio.server.app as srv
    fake_all = {"media": {
        "comfyui_autostart": True,
        "comfyui_url": "http://127.0.0.1:9999",
        "comfyui_port": 8188,                     # varsayılan, yazılmadı
        "comfyui_extra_args": "",
    }}
    fake_stored = {"media": {"comfyui_url": "http://127.0.0.1:9999"}}
    monkeypatch.setattr(srv.settings, "all", lambda: fake_all)
    monkeypatch.setattr(srv.settings, "stored",
                        lambda g: fake_stored.get(g, {}))
    srv._apply_settings("media", {})
    assert srv.media.comfyui_url == "http://127.0.0.1:9999"
    assert srv.media.comfyui_port == 9999


def test_apply_settings_keeps_both_when_both_stored(monkeypatch):
    """İkisi de elle ayarlıysa değerler aynen geçer — uzak URL +
    yerel spawn portu bilinçli kombinasyon olabilir."""
    import marjio.server.app as srv
    fake_all = {"media": {
        "comfyui_autostart": True,
        "comfyui_url": "http://192.168.1.50:8188",
        "comfyui_port": 8288,
        "comfyui_extra_args": "",
    }}
    fake_stored = {"media": {"comfyui_url": "http://192.168.1.50:8188",
                             "comfyui_port": 8288}}
    monkeypatch.setattr(srv.settings, "all", lambda: fake_all)
    monkeypatch.setattr(srv.settings, "stored",
                        lambda g: fake_stored.get(g, {}))
    srv._apply_settings("media", {})
    assert srv.media.comfyui_url == "http://192.168.1.50:8188"
    assert srv.media.comfyui_port == 8288


def test_apply_settings_paths_rebinds_media_root(monkeypatch):
    """paths.media_root — medya servisinin kök sabitleri + media_cli
    env'i + media_janitor OUT_ROOTS yeni köke eşitlenir."""
    from pathlib import Path
    import marjio.server.app as srv
    import marjio.core.media as med
    import marjio.core.media_janitor as mj
    old = (med.MEDIA_ROOT, med.OUT_DIR, med.DEFAULT_PYTHON,
           mj.MEDIA_ROOT, list(mj.OUT_ROOTS), srv.media.python)
    try:
        srv._apply_settings("paths", {"media_root": r"D:\Medya"})
        assert med.MEDIA_ROOT == Path(r"D:\Medya")
        assert med.OUT_DIR == Path(r"D:\Medya") / "out"
        assert "media-venv" in str(med.DEFAULT_PYTHON)
        assert mj.MEDIA_ROOT == Path(r"D:\Medya")
        assert mj.OUT_ROOTS[0] == Path(r"D:\Medya") / "out"
        assert srv.media.python              # python yolu yeniden çözüldü
        # _comfy_env yeni kökü alt sürece de taşır
        env = srv.media._comfy_env()
        assert env["MARJIO_MEDIA_ROOT"] == r"D:\Medya"
    finally:
        (med.MEDIA_ROOT, med.OUT_DIR, med.DEFAULT_PYTHON,
         mj.MEDIA_ROOT, srv.media.python) = old[0], old[1], old[2], \
            old[3], old[5]
        mj.OUT_ROOTS = old[4]


# (e) import sırasında süreç doğmamalı -----------------------------------

def test_importing_app_does_not_spawn_comfyui():
    code = r"""
import json, subprocess, sys
calls = []
_orig_popen, _orig_run = subprocess.Popen, subprocess.run

# asyncio.windows_utils Popen'ı alt sınıflar — spy bir CLASS olmalı.
class _SpyPopen(_orig_popen):
    def __init__(self, *a, **kw):
        calls.append(("Popen", [str(x) for x in (a[0] if a else kw.get("args", []))]))
        super().__init__(*a, **kw)

def _spy_run(*a, **kw):
    calls.append(("run", [str(x) for x in (a[0] if a else kw.get("args", []))]))
    return _orig_run(*a, **kw)

subprocess.Popen, subprocess.run = _SpyPopen, _spy_run
# Gerçek Windows toast'u 30 sn bekliyor — testte bildirim istemiyoruz.
# Doğrudan win11toast'u yamak: bazı modüller notify.toast'u import anında
# bağlamış olabilir.
import win11toast
win11toast.toast = lambda *a, **k: None
import marjio.server.app
print("__CALLS__" + json.dumps(calls), flush=True)
# app import arka planda daemon-olmayan iş parçacıkları başlatıyor;
# bunlar 30 sn boyunca çıkışı geciktiriyor. Spy verisini yazdıktan sonra
# hemen çık — test amacı import sırasında spawn olup olmadığını görmek.
import os
os._exit(0)
"""
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT / "src") + os.pathsep + env.get("PYTHONPATH", "")
    env["MARJIO_SKIP_COMFY_START"] = "0"  # pytest değil; yine de spawn olmamalı
    proc = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True,
        env=env, timeout=180, encoding="utf-8", errors="replace")
    assert proc.returncode == 0, proc.stderr[-1500:]
    lines = [ln for ln in proc.stdout.splitlines() if ln.startswith("__CALLS__")]
    assert lines, proc.stdout[-1500:]
    calls = json.loads(lines[-1][len("__CALLS__"):])
    comfy_calls = [c for c in calls
                   if any("comfy" in str(arg).lower() for arg in c[1])]
    assert comfy_calls == []


def test_autoload_skipped_when_setting_off(monkeypatch):
    """auto_load_on_start kapalıyken startup_autoload False döner
    ve model yükleme çağrılmaz (pytest guard'ı da ayrıca korur)."""
    import marjio.server.app as srv
    import marjio.server.modelops as mo
    mo._AUTOLOAD_DONE = False
    monkeypatch.setattr(srv.settings, "get",
                        lambda g, k, d=None: False if k == "auto_load_on_start" else d)
    # pytest guard'ı zaten False döndürür — asıl nokta: ayar kapalıyken
    # jobs/ensure_model'a hiç dokunulmaması
    called = []
    monkeypatch.setattr("marjio.core.jobs.start",
                        lambda *a, **k: called.append(a))
    assert mo.startup_autoload() is False
    assert not called
