"""llama.cpp llama-server yasam dongusu — Faz C3.
"""

from __future__ import annotations

import json
import os
import platform
import re
import shutil
import subprocess
import time
import urllib.request
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any


def _norm_tool_call(c: dict[str, Any]) -> dict[str, Any]:
    """OpenAI tool_call → {"id","name","arguments"} normalize.

    arguments JSON string olarak korunur — parse işini tüketici
    (toolschemas._parse_arguments) toleranslı yapar."""
    fn = c.get("function") or {}
    return {"id": str(c.get("id") or ""),
            "name": str(fn.get("name") or c.get("name") or ""),
            "arguments": fn.get("arguments", c.get("arguments", ""))}


class LlamaCppServer:
    """llama.cpp server yaşam döngüsü yöneticisi — birincil model backend'i.

    Ollama'dan bağımsız çalışır: GGUF dosyalarını doğrudan yükler,
    `llama-server` ikilisini ihtiyaç halinde başlatır, boşta kalınca
    kendisi kapatır (keep_alive benzeri). Binary arama sırası:
    PATH → C:\\JarvisCore\\runtime\\llama.cpp\\.
    """

    RUNTIME_DIR = Path(r"C:\JarvisCore\runtime\llama.cpp")

    def __init__(self, binary: str | None = None,
                 host: str = "127.0.0.1", port: int = 8085,
                 idle_unload_seconds: int = 600) -> None:
        self.binary = binary or self._find_binary()
        self.host = host
        self.port = port
        self.idle_unload_seconds = idle_unload_seconds
        self._proc: subprocess.Popen | None = None
        self._log_f = None   # llama-server stdout/stderr günlük dosyası
        self._model_path: str | None = None
        # 0.0 "hiç kullanılmadı" demek — maybe_unload'da devasa idle
        # hesaplayıp modeli anında atmasın diye şimdiye sabitle
        self._last_used = time.time()
        self._extra_args: list[str] = []
        self._idle_thread: Any = None
        self._loading = False   # ensure_model yükleme sürerken True —
                                # idle-watcher yüklemeyi yarıda kesmesin
        self._busy = 0          # süren chat isteği sayısı — watcher
                                # üretim ortasında modeli öldürmesin
        import threading
        self._ensure_lock = threading.Lock()
        # Watcher'ı burada başlat — eskiden yalnızca ensure_model
        # çağrılınca doğuyordu; hiç chat açılmayan oturumda port 8085'teki
        # orphan/foreign sunucu (örn. eski sürecin 42 GB'lık kalıntısı)
        # sonsuza dek bellekte kalıyordu.
        self._ensure_idle_watcher()

    @staticmethod
    def _find_binary() -> str | None:
        found = shutil.which("llama-server") or shutil.which("llama-server.exe")
        if found:
            return found
        for name in ("llama-server.exe", "llama-server"):
            cand = LlamaCppServer.RUNTIME_DIR / name
            if cand.exists():
                return str(cand)
        return None

    @property
    def base_url(self) -> str:
        return f"http://{self.host}:{self.port}"

    def _remote_model(self) -> str | None:
        """Çalışan sunucunun yüklediği model yolu (/props → model_path).

        Sunucu biz başlatmadıysak bile (örn. elle açıldı veya Marjio
        yeniden başladı) hangi modelin bellekte olduğunu bilir.
        """
        try:
            with urllib.request.urlopen(f"{self.base_url}/props",
                                        timeout=3) as r:
                data = json.loads(r.read().decode())
            return data.get("model_path") or data.get("model_alias")
        except Exception:
            return None

    def loaded_model(self) -> str | None:
        """Bellekteki modelin dosya yolu (sunucu ayaktaysa)."""
        if self._proc is not None and self._proc.poll() is None:
            return self._model_path
        if self.status()["reachable"]:
            return self._remote_model()
        return None

    def status(self) -> dict[str, Any]:
        reachable = False
        try:
            # 127.0.0.1'e bağlanamayan portta SYN düşebiliyor (timeout
            # yerine RST gelmiyor) — her status() çağrısı 2sn yakıyordu.
            # Sağlıklı yerel sunucu <100ms'de cevap verir.
            with urllib.request.urlopen(f"{self.base_url}/health",
                                        timeout=0.8) as r:
                reachable = r.status == 200
        except Exception:
            pass
        running = self._proc is not None and self._proc.poll() is None
        # Uzak model adı yalnızca sunucu gerçekten erişilebilirse sorulur —
        # kapalıyken /props timeout'u status()'u ~2-4sn yavaşlatıyordu.
        remote = self._remote_model() if (reachable and not running) else None
        return {
            "running": running,
            "reachable": reachable,
            "binary_found": bool(self.binary),
            "binary": self.binary,
            "base_url": self.base_url,
            "loaded_model": (self._model_path if running
                             else (remote if reachable else None)),
            "managed": running,
            "idle_unload_seconds": self.idle_unload_seconds,
        }

    def foreign_llama_servers(self) -> list[dict[str, Any]]:
        """Bizim başlatmadığımız llama-server süreçlerini listeler.

        Port 8085 dışındaki (veya port'suz) llama süreçleri RAM/VRAM
        yiyebilir — bugünkü 64K ctx'li orphan faciası gibi. Yalnızca
        tespit; öldürme kararı kullanıcıya/a policy'ye bırakılır.
        """
        out: list[dict[str, Any]] = []
        # PowerShell sorgusu ~yüzlerce ms — 60sn cache'le
        now = time.time()
        cached = getattr(self, "_foreign_cache", None)
        if cached and now - cached[0] < 60:
            return list(cached[1])
        try:
            ps = subprocess.run(
                ["powershell", "-NoProfile", "-Command",
                 "Get-CimInstance Win32_Process -Filter \"Name like 'llama%'\" | "
                 "ForEach-Object { $p = Get-Process -Id $_.ProcessId "
                 "-ErrorAction SilentlyContinue; [pscustomobject]@{"
                 "ProcessId=$_.ProcessId; CommandLine=$_.CommandLine; "
                 "MemMB=[math]::Round(($p.WorkingSet64)/1MB)} } | "
                 "ConvertTo-Json -Compress"],
                capture_output=True, text=True, timeout=15,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            data = json.loads(ps.stdout or "[]")
            if isinstance(data, dict):
                data = [data]
            my_pid = self._proc.pid if self._proc else None
            for p in data or []:
                pid = p.get("ProcessId")
                if pid == my_pid:
                    continue
                cl = p.get("CommandLine") or ""
                m = re.search(r"(?:--port|-p)\s+(\d+)", cl)
                out.append({"pid": pid,
                            "port": int(m.group(1)) if m else None,
                            "mem_mb": p.get("MemMB"),
                            "cmd": cl[:220]})
        except Exception:
            pass
        self._foreign_cache = (now, list(out))
        return out

    def _ensure_idle_watcher(self) -> None:
        if self._idle_thread is not None:
            return
        import threading
        def _watch():
            while True:
                time.sleep(30)
                try:
                    self.maybe_unload()
                except Exception:
                    pass
        self._idle_thread = threading.Thread(target=_watch, daemon=True)
        self._idle_thread.start()

    def maybe_unload(self) -> dict[str, Any]:
        """Boşta kalma süresi dolduysa sunucuyu kapatır."""
        if self.idle_unload_seconds <= 0:
            return {"ok": True, "unloaded": False}
        if self._loading or self._busy:
            return {"ok": True, "unloaded": False}
        if not self.loaded_model():
            return {"ok": True, "unloaded": False}
        idle = time.time() - self._last_used
        if idle >= self.idle_unload_seconds:
            res = self.stop()
            return {"ok": True, "unloaded": bool(res.get("stopped")),
                    "idle_seconds": round(idle), "reason": "idle"}
        # Basınç tetikli erken boşaltma: sistem RAM'i veya VRAM'i
        # gerçekten kritiğe yakınsa ve model kısa süredir kullanılmıyorsa
        # boşalt — sayfa dosyası/çökme riskini önler. Eşikler sadece
        # gerçek tehlike seviyesinde: normal kullanımda idle_unload_seconds
        # (varsayılan 600sn) geçerli kalır.
        if idle >= 120:
            ram_free = self._free_ram_mb()
            vram_free = self._free_vram_mb()
            pressure = (ram_free is not None and ram_free < 2 * 1024) or \
                       (vram_free is not None and vram_free < 1 * 1024)
            if pressure:
                res = self.stop()
                return {"ok": True,
                        "unloaded": bool(res.get("stopped")),
                        "idle_seconds": round(idle),
                        "reason": "memory_pressure",
                        "ram_free_mb": ram_free,
                        "vram_free_mb": vram_free}
        return {"ok": True, "unloaded": False,
                "idle_seconds": round(idle)}

    @staticmethod
    def _free_ram_mb() -> int | None:
        """Boş fiziksel RAM (MB) — GlobalMemoryStatusEx."""
        try:
            import ctypes
            class MEMSTATUSEX(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong),
                            ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong),
                            ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong),
                            ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong),
                            ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
            s = MEMSTATUSEX()
            s.dwLength = ctypes.sizeof(MEMSTATUSEX)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(s))
            return int(s.ullAvailPhys / (1024 * 1024))
        except Exception:
            return None

    @staticmethod
    def _free_vram_mb() -> int | None:
        """Boş VRAM (MB) — nvidia-smi; yoksa None."""
        try:
            out = subprocess.run(
                ["nvidia-smi", "--query-gpu=memory.free",
                 "--format=csv,noheader,nounits"],
                capture_output=True, text=True, timeout=10,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if out.returncode == 0:
                return int(out.stdout.strip().splitlines()[0])
        except Exception:
            pass
        return None

    @staticmethod
    def _gguf_size_bytes(model_path: str) -> int:
        """GGUF toplam boyutu — çok parçalı dosyalarda (-00001-of-NNNNN)
        kardeş parçaları da toplar."""
        p = Path(model_path)
        total = 0
        m = re.search(r"-of-\d+\.gguf$", p.name, re.IGNORECASE)
        if m:
            stem = re.sub(r"-\d{5}-of-\d+\.gguf$", "", p.name,
                          flags=re.IGNORECASE)
            seen = set()
            for sib in p.parent.glob(stem + "-*-of-*.gguf"):
                try:
                    rp = sib.resolve()
                    if rp in seen:
                        continue
                    seen.add(rp)
                    total += sib.stat().st_size
                except OSError:
                    pass
            return total
        return p.stat().st_size if p.exists() else 0

    @staticmethod
    def _gguf_kv_scan(f, n_kv: int) -> dict:
        """Açık GGUF dosyasında KV metadata'sını gezer; kanonik
        llama.* skaler değerleri döndürür (block_count, head_count_kv,
        key_length). STRING/ARRAY değerleri güvenle atlanır."""
        import struct
        canon = {".block_count": "llama.block_count",
                 ".head_count_kv": "llama.attention.head_count_kv",
                 ".key_length": "llama.attention.key_length"}
        suffixes = tuple(canon)
        found = {}
        for _ in range(min(n_kv, 400)):
            klen = struct.unpack("<Q", f.read(8))[0]
            key = f.read(klen).decode("utf-8", "replace")
            vtype = struct.unpack("<I", f.read(4))[0]
            # temel skaler tip boyutları (GGUF tip kodları)
            sz = {0: 1, 1: 1, 2: 2, 3: 2, 4: 4, 5: 4, 6: 4,
                  7: 1, 10: 8, 11: 8, 12: 8}.get(vtype)
            if sz is None and vtype not in (8, 9):
                break
            # GGUF: 8=STRING (u64+bayt), 9=ARRAY — ikisini de atla
            if vtype == 8:
                slen = struct.unpack("<Q", f.read(8))[0]
                f.seek(min(slen, 1 << 30), 1)
                continue
            # GGUF ARRAY: önce u32 eleman tipi, sonra u64 adet
            # (tersi değil — doğrulandı: etype=8 STRING önce gelir)
            if vtype == 9:
                etype = struct.unpack("<I", f.read(4))[0]
                alen = struct.unpack("<Q", f.read(8))[0]
                if etype == 8:   # string dizisi — eleman başına
                    for _s in range(min(alen, 2_000_000)):
                        sl = struct.unpack("<Q", f.read(8))[0]
                        f.seek(min(sl, 1 << 30), 1)
                    continue
                esz = {0: 1, 1: 1, 2: 2, 3: 2, 4: 4, 5: 4,
                       6: 4, 7: 1, 10: 8, 11: 8, 12: 8}.get(etype)
                if esz is None or alen > 10_000_000:
                    break
                f.seek(esz * alen, 1)
                continue
            hit = next((canon[s] for s in suffixes
                        if key.endswith(s)), None)
            if hit:
                if vtype in (4, 5, 6):      # u32/i32/f32
                    found[hit] = struct.unpack(
                        "<I", f.read(4))[0]
                elif vtype in (10, 11, 12):  # u64/i64/f64
                    found[hit] = struct.unpack(
                        "<Q", f.read(8))[0]
                else:
                    f.read(sz)
                continue
            f.seek(sz, 1)
        return found

    @staticmethod
    def _gguf_inspect(model_path: str, ctx_size: int) -> dict[str, Any]:
        """Tek dosya açılışında GGUF header özeti: KV tahmini +
        block_count + MoE bayrağı. `manager_report` gibi çok
        sorgulu tüketiciler için 3 ayrı parse'ı birleştirir."""
        out = {"kv_bytes": 0, "block_count": None, "is_moe": False}
        fallback = int(max(ctx_size, 1) * 0.6 * 1024 * 1024)
        try:
            import struct
            with open(model_path, "rb") as f:
                head = f.read(4 * 1024 * 1024)
                out["is_moe"] = b"expert_count" in head
                f.seek(0)
                if f.read(4) != b"GGUF":
                    out["kv_bytes"] = fallback
                    return out
                _ver, _nt, n_kv = struct.unpack("<IQQ", f.read(20))
                found = LlamaCppServer._gguf_kv_scan(f, n_kv)
                layers = found.get("llama.block_count")
                kv_h = found.get("llama.attention.head_count_kv")
                klen_ = found.get("llama.attention.key_length")
                out["block_count"] = int(layers) if layers else None
                if layers and kv_h and klen_:
                    out["kv_bytes"] = int(
                        layers * kv_h * klen_ * max(ctx_size, 1)
                        * 2 * 2)
                else:
                    out["kv_bytes"] = fallback
        except Exception:
            out["kv_bytes"] = fallback
        return out

    @staticmethod
    def _gguf_kv_bytes(model_path: str, ctx_size: int) -> int:
        """GGUF header'ından KV cache tahmini (bayt, f16 varsayımı).

        llama.cpp KV düzeni: block_count × head_count_kv × key_length
        × ctx × 2 (K+V) × 2 byte. Metadata okunamazsa kaba üst sınır
        (~0.6 MB/token) döner — büyük modellerde güvenli tarafta kalır.
        """
        try:
            import struct
            with open(model_path, "rb") as f:
                if f.read(4) != b"GGUF":
                    return 0
                _ver, n_tensors, n_kv = struct.unpack("<IQQ", f.read(20))
                found = LlamaCppServer._gguf_kv_scan(f, n_kv)
                layers = found.get("llama.block_count")
                kv_h = found.get("llama.attention.head_count_kv")
                klen_ = found.get("llama.attention.key_length")
                if layers and kv_h and klen_:
                    return int(layers * kv_h * klen_ * max(ctx_size, 1)
                               * 2 * 2)
        except Exception:
            pass
        # Güvenli üst sınır: ~0.6 MB/token (64k ctx → ~38 GB tavan)
        return int(max(ctx_size, 1) * 0.6 * 1024 * 1024)

    @staticmethod
    def _gguf_is_moe(model_path: str) -> bool:
        """GGUF header'ında expert_count metadata'sı varsa MoE'dir.

        MoE'lerde ağırlıkların büyük kısmı uzman (expert) katmanlarındadır;
        --cpu-moe ile bunlar CPU/RAM'de tutulup VRAM dramatik rahatlar.
        Header'ı parse etmek yerine ilk 4MB'ta byte-araması yapılır —
        'expert_count' yalnızca metadata'da geçer, tensor adlarında yok.
        """
        try:
            with open(model_path, "rb") as f:
                head = f.read(4 * 1024 * 1024)
            return b"expert_count" in head
        except OSError:
            return False

    def _preflight(self, model_path: str, ctx_size: int,
                   n_gpu_layers: int | None) -> dict[str, Any]:
        """Model+KV'nin RAM+VRAM'e sığıp sığmadığını yüklemeden önce
        denetler. llama.cpp -ngl -1 katmanları GPU'ya böler; gerisi RAM'e
        taşar — toplam ihtiyaç ≈ model + KV (her iki havuzdan karşılanır).
        """
        size = self._gguf_size_bytes(model_path)
        kv = self._gguf_kv_bytes(model_path, ctx_size)
        need_mb = int((size + kv) / (1024 * 1024)) + 2048   # +2GB overhead
        ram_free = self._free_ram_mb()
        vram_free = self._free_vram_mb()
        avail = (ram_free or 0) + (vram_free or 0)
        detail = {"model_mb": int(size / (1024 * 1024)),
                  "kv_mb": int(kv / (1024 * 1024)),
                  "need_mb": need_mb,
                  "ram_free_mb": ram_free, "vram_free_mb": vram_free}
        if avail and need_mb > avail * 0.92:
            # mmap overcommit: llama.cpp GGUF'u mmap'ler — dosya boyutu
            # resident RAM gerektirmez; MoE'lerde ağırlıklar diskten
            # sayfalanarak çalışır (yavaş ama işlevsel). Açıkça
            # izin verilmişse yalnızca KV + çalışma seti denetlenir.
            try:
                from marjio.server import app as _srv  # noqa: PLC0415
                overcommit = bool(_srv.settings.get(
                    "models", "allow_overcommit", False))
            except Exception:
                overcommit = False
            if overcommit:
                resident_mb = int(kv / (1024 * 1024)) + 6144
                if resident_mb <= avail * 0.92:
                    return {"ok": True, **detail,
                            "overcommit": True,
                            "note": ("mmap overcommit — model dosyası "
                                     "diskten sayfalanarak yüklenir; "
                                     "üretim hızı düşük olabilir.")}
            # 2.3.5 — teşhis: toplam havuz yanıltıcıydı (48.6GB istek vs
            # ~50GB boş ama %92 bütçesi ~46GB → red). Bütçeyi açıkça
            # göster + VRAM'i kimin tuttuğunu listele.
            budget_mb = int(avail * 0.92)
            hogs = self._gpu_hogs()
            hog_txt = (f"\nGPU'da çalışan süreçler: {', '.join(hogs)}."
                       if hogs else "")
            return {"ok": False,
                    "error": (f"Bellek yetersiz: model "
                              f"~{need_mb/1024:.1f} GB "
                              f"(model {detail['model_mb']/1024:.1f} + KV "
                              f"{detail['kv_mb']/1024:.1f} + overhead) "
                              f"istiyor.\n"
                              f"Kullanılabilir bütçe ~{budget_mb/1024:.1f} GB "
                              f"(boş RAM {(ram_free or 0)/1024:.1f} GB + "
                              f"boş VRAM {(vram_free or 0)/1024:.1f} GB "
                              f"= {avail/1024:.1f} GB'nin %92'si) — "
                              f"yetmiyor.\n"
                              f"Daha küçük model/ctx seçin veya VRAM'i "
                              f"tutan uygulamaları kapatın "
                              f"(ComfyUI, tarayıcı, diğer model örnekleri)."
                              f"{hog_txt}"),
                    "budget_mb": budget_mb,
                    **detail}
        return {"ok": True, **detail}

    @staticmethod
    def _gpu_hogs() -> list[str]:
        """nvidia-smi'dan GPU kullanan süreç adları (teşhis için)."""
        try:
            out = subprocess.run(
                ["nvidia-smi",
                 "--query-compute-apps=process_name",
                 "--format=csv,noheader"],
                capture_output=True, text=True, timeout=6,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            names = []
            for line in out.stdout.splitlines():
                n = line.strip().split("\\")[-1].rsplit(".", 1)[0]
                if n and n not in names:
                    names.append(n)
            return names[:8]
        except Exception:
            return []

    # Çalışan sunucunun başlatma imzası — sahiplenme kararı için
    _ARGS_FILE = RUNTIME_DIR / "llama_args.json"

    def _sig(self, model_path: str, ctx_size: int,
             n_gpu_layers: int | None,
             extra_args: list[str] | None) -> dict[str, Any]:
        return {"model": os.path.normcase(str(model_path)),
                "ctx": int(ctx_size or 0),
                "ngl": n_gpu_layers,
                "args": list(extra_args or [])}

    def _read_sig(self) -> dict[str, Any] | None:
        try:
            return json.loads(self._ARGS_FILE.read_text(encoding="utf-8"))
        except Exception:
            return None

    def _write_sig(self, sig: dict[str, Any]) -> None:
        try:
            self._ARGS_FILE.parent.mkdir(parents=True, exist_ok=True)
            self._ARGS_FILE.write_text(json.dumps(sig), encoding="utf-8")
        except OSError:
            pass

    @staticmethod
    def _sig_eq(a: dict[str, Any] | None, b: dict[str, Any]) -> bool:
        return bool(a) and a.get("model") == b.get("model") \
            and a.get("ctx") == b.get("ctx") \
            and a.get("ngl") == b.get("ngl") \
            and a.get("args") == b.get("args")

    def ensure_model(self, model_path: str, *, n_gpu_layers: int | None = None,
                     ctx_size: int = 8192, extra_args: list[str] | None = None
                     ) -> dict[str, Any]:
        """ensure_model'in tamamı tek kilit altında — eşzamanlı istekler
        birbirinin yükleme/sökme işlemini bölebilir (load-kill yarışı)."""
        with self._ensure_lock:
            return self._ensure_model_impl(
                model_path, n_gpu_layers=n_gpu_layers, ctx_size=ctx_size,
                extra_args=extra_args)

    def _ensure_model_impl(self, model_path: str, *,
                           n_gpu_layers: int | None = None,
                           ctx_size: int = 8192,
                           extra_args: list[str] | None = None
                           ) -> dict[str, Any]:
        """İstenen model bellekte değilse sunucuyu (yeniden) başlatır.

        Aynı model + aynı argümanlarla zaten çalışıyorsa hiçbir şey
        yapmaz. Yönetilmeyen (harici) sunucu yalnızca KAYITLI imzası
        istenenle eşleşiyorsa sahiplenilir — farklı ctx/ngl ile açılmış
        bir sunucu (örn. 64k ctx'li orphan) sessizce sahiplenilmez,
        bizim argümanlarımızla yeniden başlatılır.
        """
        self._ensure_idle_watcher()
        path = str(Path(model_path))
        if not Path(model_path).exists():
            return {"ok": False, "error": f"Model dosyası yok: {model_path}"}
        desired_args = list(extra_args or [])
        sig = self._sig(path, ctx_size, n_gpu_layers, desired_args)
        loaded = self.loaded_model()
        args_changed = self._extra_args != desired_args
        if loaded and os.path.normcase(loaded) == os.path.normcase(path) \
                and self.status()["reachable"] and not args_changed:
            if self._proc is None:
                # Yönetilmeyen sunucu: imza kaydı YOKSA bile argümanları
                # doğrulayamıyoruz — sahiplenmek yerine bizim argüman-
                # larımızla yeniden başlat (64k ctx'li orphan vakası).
                recorded = self._read_sig()
                if not self._sig_eq(recorded, sig):
                    # Farklı argümanlarla açılmış — sahiplenme, yeniden başlat
                    killed = self.stop_external()
                    if not killed.get("stopped") \
                            and self.status()["reachable"]:
                        return {"ok": False, "error":
                                "Farklı argümanlarla çalışan sunucu "
                                "kapatılamadı."}
                    loaded = None   # artık dinleyen yok — tekrar kapatma
                else:
                    self._model_path = loaded
                    self._last_used = time.time()
                    return {"ok": True, "already": True, "model": loaded,
                            "managed": False}
            else:
                self._last_used = time.time()
                return {"ok": True, "already": True, "model": loaded,
                        "managed": True}
        if loaded:
            if self._proc is not None and self._proc.poll() is None:
                self.stop()
            else:
                # Port bizim özel runtime portumuz — dinleyen süreç
                # (orphan/eski örnek) bizim sayılır, kapatıp devam ederiz.
                killed = self.stop_external()
                if not killed.get("stopped") and self.status()["reachable"]:
                    return {"ok": False, "error":
                            f"Port {self.port}'te farklı model yüklü "
                            f"({loaded}) ve kapatılamadı."}
        # Artık süreç/race kalıntısı: start() 'zaten çalışıyor' demeden
        # önce canlı süreci mutlaka kapat.
        if self.status().get("running"):
            self.stop()
        return self.start(path, n_gpu_layers=n_gpu_layers,
                          ctx_size=ctx_size, extra_args=extra_args)

    def _listener_pid(self) -> int | None:
        """self.port'u dinleyen süreç PID'i (netstat üzerinden)."""
        try:
            out = subprocess.run(["netstat", "-ano"], capture_output=True,
                                 text=True, timeout=15,
                                 creationflags=getattr(
                                     subprocess, "CREATE_NO_WINDOW", 0)).stdout
            for line in out.splitlines():
                if "LISTENING" not in line:
                    continue
                parts = line.split()
                if len(parts) >= 5 and parts[1].endswith(f":{self.port}") \
                        and parts[-1].isdigit():
                    return int(parts[-1])
        except Exception:
            pass
        return None

    def stop_external(self) -> dict[str, Any]:
        """Portu dinleyen yönetilmeyen llama-server'ı kapatır.

        8085 yalnızca Marjio runtime'ına ayrılmıştır; orada dinleyen
        her süreç bizim eski/orphan örneğimiz sayılır.
        """
        pid = self._listener_pid()
        if not pid:
            return {"ok": True, "stopped": False}
        try:
            subprocess.run(["taskkill", "/PID", str(pid), "/F"],
                           capture_output=True, timeout=15,
                           creationflags=getattr(
                               subprocess, "CREATE_NO_WINDOW", 0))
        except Exception as e:
            return {"ok": False, "error": str(e)}
        for _ in range(40):
            time.sleep(0.25)
            if self._listener_pid() is None:
                self._model_path = None
                return {"ok": True, "stopped": True, "pid": pid}
        return {"ok": False, "error": "Süreç kapanmadı", "pid": pid}

    def start(self, model_path: str, *, n_gpu_layers: int | None = None,
              ctx_size: int = 8192,
              extra_args: list[str] | None = None) -> dict[str, Any]:
        if not self.binary:
            return {"ok": False, "error": "llama-server ikilisi bulunamadı "
                    "(PATH ve C:\\JarvisCore\\runtime\\llama.cpp yok)."}
        if self.status()["running"]:
            return {"ok": False, "error": "Sunucu zaten çalışıyor; "
                    "ensure_model() kullanın."}
        if not Path(model_path).exists():
            return {"ok": False, "error": f"Model dosyası yok: {model_path}"}
        # Bellek ön denetimi — yetmezse llama-server'ı hiç başlatma
        pre = self._preflight(model_path, ctx_size, n_gpu_layers)
        if not pre.get("ok"):
            return {"ok": False, "error": pre["error"],
                    "preflight": {k: v for k, v in pre.items()
                                  if k != "ok"}}
        cmd = [self.binary, "-m", model_path, "--host", self.host,
               "--port", str(self.port), "-c", str(ctx_size), "--jinja"]
        if n_gpu_layers is not None:
            cmd += ["-ngl", str(n_gpu_layers)]
        if extra_args:
            cmd += extra_args
        self._extra_args = list(extra_args or [])
        self._write_sig(self._sig(model_path, ctx_size, n_gpu_layers,
                                  extra_args))
        # stdout/stderr'i günlüğe yönlendir — "erken kapandı" gibi
        # sessiz çökmelerin sebebi (OOM, bind hatası, arch uyumsuzluğu)
        # artık runtime/llama.cpp/llama_server.log'da görünür.
        try:
            log_path = LlamaCppServer.RUNTIME_DIR / "llama_server.log"
            log_path.parent.mkdir(parents=True, exist_ok=True)
            if (log_path.exists()
                    and log_path.stat().st_size > 2 * 1024 * 1024):
                log_path.replace(log_path.with_suffix(".log.1"))
            self._log_f = open(log_path, "ab", buffering=0)
        except OSError:
            self._log_f = None
        try:
            si = None
            _si_cls = getattr(subprocess, "STARTUPINFO", None)
            if _si_cls is not None:
                si = _si_cls()
                si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
                si.wShowWindow = 0  # SW_HIDE
            self._proc = subprocess.Popen(
                cmd, stdout=self._log_f or subprocess.DEVNULL,
                stderr=self._log_f or subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                startupinfo=si)
        except OSError as e:
            if self._log_f:
                self._log_f.close()
                self._log_f = None
            return {"ok": False, "error": f"Başlatılamadı: {e}"}
        self._model_path = str(model_path)
        self._loading = True
        self._last_used = time.time()   # yükleme de "kullanım" sayılır —
                                        # watcher eski modelin idle süresini
                                        # devralıp yüklemeyi kesmesin
        proc = self._proc   # idle-watcher stop() _proc'i None yapabilir —
                            # yerel referansla yokla (NoneType.poll çökmesi)
        # Sağlık yoklaması (büyük modellerde yükleme uzun sürebilir —
        # 120GB MoE + HDD kaynaklı soğuk yükleme 5+ dk sürebilir)
        try:
            for _ in range(600):
                time.sleep(0.5)
                if self.status()["reachable"]:
                    self._last_used = time.time()
                    out = {"ok": True, "status": self.status()}
                    if pre.get("note"):
                        out["note"] = pre["note"]
                    return out
                if proc.poll() is not None or self._proc is None:
                    self._model_path = None
                    if self._log_f:
                        try:
                            self._log_f.close()
                        except OSError:
                            pass
                        self._log_f = None
                    return {"ok": False,
                            "error": "llama-server erken kapandı."}
            if self._log_f:
                try:
                    self._log_f.close()
                except OSError:
                    pass
                self._log_f = None
            return {"ok": False,
                    "error": "Sunucu zamanında ayağa kalkmadı."}
        finally:
            self._loading = False

    def stop(self) -> dict[str, Any]:
        if self._proc and self._proc.poll() is None:
            self._proc.terminate()
            try:
                self._proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                self._proc.kill()
            self._proc = None
            self._model_path = None
            self._extra_args = []
            if self._log_f:
                try:
                    self._log_f.close()
                except OSError:
                    pass
                self._log_f = None
            return {"ok": True, "stopped": True}
        # Yönetilmeyen sunucu da bizim özel portta dinliyorsa kapat —
        # aksi halde idle-unload asla çalışmaz ve RAM/VRAM kilitli kalır
        # (örn. 64k ctx'li orphan sürecin 49 GB RAM tutması vakası).
        if self.status()["reachable"]:
            killed = self.stop_external()
            self._model_path = None
            self._extra_args = []
            if killed.get("stopped"):
                return {"ok": True, "stopped": True, "external": True}
            return {"ok": True, "stopped": False,
                    "note": "Sunucu kapatılamadı."}
        self._model_path = None
        return {"ok": True, "stopped": False}

    def hold(self):
        """Ajan döngüsü bağlamında idle-unload'u engelle.

        `_busy` yalnızca chat HTTP isteği süresince artar; araç
        çalıştırma boşluklarında (pytest, dosya işleri, swarm alt
        görevleri) sayaç düşer ve 10dk — hatta RAM baskısı altında
        2dk — sonra model yarıda kapatılabiliyordu. run_agent
        etrafında `with llm.hold():` kullanılır."""
        from contextlib import contextmanager

        @contextmanager
        def _h():
            self._busy += 1
            try:
                yield
            finally:
                self._busy -= 1
        return _h()

    def chat(self, messages: list[dict[str, str]], *,
             temperature: float = 0.7, max_tokens: int = 4096,
             tools: list[dict] | None = None) -> dict[str, Any]:
        self._last_used = time.time()
        self._busy += 1
        try:
            return self._chat_inner(messages, temperature, max_tokens,
                                    tools=tools)
        finally:
            self._busy -= 1

    def _chat_inner(self, messages, temperature, max_tokens,
                    tools=None):
        payload = {"messages": messages, "temperature": temperature,
                   "max_tokens": max_tokens, "stream": False}
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"
        payload = json.dumps(payload).encode()
        req = urllib.request.Request(
            f"{self.base_url}/v1/chat/completions", data=payload,
            headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=900) as r:
                data = json.loads(r.read().decode())
            msg = data["choices"][0]["message"]
            out = {"ok": True, "reply": msg.get("content") or "",
                   "reasoning": msg.get("reasoning_content") or "",
                   "finish_reason": data["choices"][0].get(
                       "finish_reason"),
                   "usage": data.get("usage", {})}
            tcs = msg.get("tool_calls")
            if tcs:
                out["tool_calls"] = [_norm_tool_call(c)
                                     for c in tcs]
            return out
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def chat_stream(self, messages: list[dict[str, str]], *,
                    temperature: float = 0.7,
                    max_tokens: int = 4096,
                    tools: list[dict] | None = None):
        """SSE akışı: içerik deltalarını yield eder (server /v1/chat/completions)."""
        self._last_used = time.time()
        self._busy += 1
        try:
            yield from self._chat_stream_inner(
                messages, temperature, max_tokens, tools=tools)
        finally:
            self._busy -= 1

    def _chat_stream_inner(self, messages, temperature, max_tokens,
                           tools=None):
        payload = {"messages": messages, "temperature": temperature,
                   "max_tokens": max_tokens, "stream": True}
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"
        payload = json.dumps(payload).encode()
        req = urllib.request.Request(
            f"{self.base_url}/v1/chat/completions", data=payload,
            headers={"Content-Type": "application/json"})
        finish_reason = ""
        # Native tool_calls deltaları index bazında birikir — SSE'de
        # her parça ayrı delta'da gelir (id/name/arguments fragmanlı).
        tc_acc: dict[int, dict[str, str]] = {}
        try:
            with urllib.request.urlopen(req, timeout=900) as r:
                for raw in r:
                    line = raw.decode("utf-8", "replace").strip()
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        break
                    try:
                        obj = json.loads(data)
                        choice = obj["choices"][0]
                        fr = choice.get("finish_reason")
                        if fr:
                            finish_reason = str(fr)
                        delta = choice.get("delta", {})
                        for tc in (delta.get("tool_calls") or []):
                            idx = int(tc.get("index") or 0)
                            acc = tc_acc.setdefault(
                                idx, {"id": "", "name": "",
                                      "arguments": ""})
                            if tc.get("id"):
                                acc["id"] = str(tc["id"])
                            fn = tc.get("function") or {}
                            if fn.get("name"):
                                acc["name"] += str(fn["name"])
                            if fn.get("arguments"):
                                acc["arguments"] += str(
                                    fn["arguments"])
                        # Akıl yürütme deltalarını da ilet — "Düşünce"
                        # kutusu stream yolunda da dolsun.
                        chunk = delta.get("reasoning_content") or ""
                        if chunk:
                            yield ("\x00THINK\x00" + chunk)
                            continue
                        chunk = delta.get("content") or ""
                        if chunk:
                            yield chunk
                    except (json.JSONDecodeError, KeyError, IndexError):
                        continue
            # finish_reason'ı ayrı sentinel ile bildir — tüketici
            # (orchestrator) token-limit kesilmesini tespit edip
            # otomatik devam ettirir.
            if finish_reason:
                yield "\x00FINISH\x00" + finish_reason
            if tc_acc:
                norm = [_norm_tool_call(
                    {"id": a["id"], "name": a["name"],
                     "arguments": a["arguments"]})
                    for _, a in sorted(tc_acc.items())]
                yield "\x00TOOLS\x00" + json.dumps(
                    norm, ensure_ascii=False)
        except Exception as e:
            yield f"\n\n[akış hatası: {e}]"
