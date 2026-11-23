"""Yerel model envanteri ve çalıştırıcı yönetimi.

docs/06 ilkesi: JarvisCore model seçimini kullanıcıya bırakır. Sistem
cihazdaki modelleri envantere alır, teknik ölçüm raporu çıkarır; hiçbir
modeli indirmez, silmez, varsayılan yapmaz veya değiştirmez. Model
ekleme/etkinleştirme her zaman PolicyEngine onayından geçer.

Bu modül çıkarımın kendisini yapmaz; llama.cpp tabanlı opsiyonel bir
sunucuya köprü kurar. RTX 3060 (12 GB VRAM) için büyük modellerde
kısmi GPU offload ölçümü ayrı bir rapor olarak tutulur.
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


@dataclass
class ModelRecord:
    id: str
    name: str
    path: str
    size_bytes: int = 0
    format: str = "gguf"
    license: str = "unknown"
    tasks: list[str] = field(default_factory=lambda: ["chat"])
    enabled: bool = False
    source: str = "manual"          # manual | scanned | user-approved
    backend: str = "gguf"           # gguf (dosya) | ollama (ollama servisi)
    runtime_ref: str = ""           # ollama://model:tag gibi çalışma zamanı kimliği
    profile: str = "dengeli"        # hizli | dengeli | derin | izole
    ctx_size: int = 0               # 0 = global models.ctx_size;
                                    # >0 ise model-bazlı bağlam boyutu
                                    # (büyük KV'li mimarilerde preflight
                                    # taşmasını önler — Inkling 64k'da
                                    # ~38GB KV istiyor)
    notes: str = ""
    added_at: float = field(default_factory=time.time)
    last_benchmark: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class ModelInventory:
    """Kullanıcı onaylı model kayıtlarının kalıcı deposu."""

    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if not self.path.exists():
            self._save([])

    def _load(self) -> list[dict[str, Any]]:
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return []

    def _save(self, records: list[dict[str, Any]]) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(records, ensure_ascii=False, indent=2),
                       encoding="utf-8")
        tmp.replace(self.path)

    def all(self, *, enabled_only: bool = False) -> list[ModelRecord]:
        out = []
        for r in self._load():
            rec = ModelRecord(**{k: v for k, v in r.items()
                                 if k in ModelRecord.__dataclass_fields__})
            if enabled_only and not rec.enabled:
                continue
            out.append(rec)
        return out

    def get(self, model_id: str) -> ModelRecord | None:
        for rec in self.all():
            if rec.id == model_id:
                return rec
        return None

    def add(self, name: str, path: str, *, license: str = "unknown",
            tasks: list[str] | None = None, source: str = "manual",
            notes: str = "", size_bytes: int | None = None,
            backend: str = "gguf", runtime_ref: str = "") -> ModelRecord:
        p = Path(path)
        size = (p.stat().st_size if p.exists() and p.is_file()
                else (size_bytes or 0))
        rec = ModelRecord(
            id=Path(name).stem.lower().replace(" ", "-")[:40] or "model",
            name=name, path=str(p) if backend == "gguf" else path,
            size_bytes=size,
            format=p.suffix.lstrip(".").lower() or "gguf",
            license=license, tasks=tasks or ["chat"],
            source=source, notes=notes, backend=backend,
            runtime_ref=runtime_ref,
        )
        records = [r for r in self._load() if r.get("id") != rec.id]
        records.append(rec.to_dict())
        self._save(records)
        return rec

    def set_enabled(self, model_id: str, enabled: bool) -> bool:
        records = self._load()
        found = False
        for r in records:
            if r.get("id") == model_id:
                r["enabled"] = enabled
                found = True
        if found:
            self._save(records)
        return found

    def remove(self, model_id: str) -> bool:
        records = self._load()
        new = [r for r in records if r.get("id") != model_id]
        if len(new) == len(records):
            return False
        self._save(new)
        return True

    def scan_directory(self, directory: Path | str, *,
                       license: str = "unknown") -> list[ModelRecord]:
        """GGUF dosyalarını tarar; kayıt EKLEMEZ, sadece öneri listesi döner.

        docs/06: tarama rapor üretir; ekleme kullanıcı onayı gerektirir.
        """
        root = Path(directory)
        if not root.is_dir():
            return []
        import re
        shard_re = re.compile(r"-(\d{5})-of-(\d{5})\.gguf$", re.IGNORECASE)
        found = []
        for p in sorted(root.rglob("*.gguf")):
            if p.name.lower().startswith(("mmproj", "mmproj-")):
                continue          # vision projector — model değil
            m = shard_re.search(p.name)
            if m and m.group(1) != "00001":
                continue          # shard'lar tek kayıt: 00001 temsil eder
            size = p.stat().st_size
            if m:
                # Toplam boyut = aynı öneke sahip tüm shard'lar
                prefix = p.name[:m.start()]
                total = sum(f.stat().st_size for f in p.parent.glob(prefix + "*.gguf"))
                size = total or size
            found.append(ModelRecord(
                id=p.stem.lower().replace(" ", "-")[:40],
                name=p.stem, path=str(p), size_bytes=size,
                format="gguf", license=license, source="scanned",
            ))
        return found

    def scan_roots(self, roots: list[str], *,
                   license: str = "unknown") -> list[ModelRecord]:
        """Birden çok model kökünü tarar (NVMe + harici disk)."""
        out: list[ModelRecord] = []
        for r in roots:
            out.extend(self.scan_directory(r, license=license))
        return out


class HardwareProbe:
    """Çalıştırma donanımı envanteri — model kararı kullanıcıya aittir."""

    @staticmethod
    def report() -> dict[str, Any]:
        ram_gb = 0.0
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
            ram_gb = round(s.ullTotalPhys / (1024 ** 3), 1)
        except Exception:
            pass

        gpu = {"name": None, "vram_gb": None, "cuda": False}
        try:
            out = subprocess.run(
                ["nvidia-smi", "--query-gpu=name,memory.total",
                 "--format=csv,noheader,nounits"],
                capture_output=True, text=True, timeout=10,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if out.returncode == 0 and out.stdout.strip():
                name, mem = out.stdout.strip().splitlines()[0].split(",")[:2]
                gpu = {"name": name.strip(), "vram_gb": round(int(mem.strip()) / 1024, 1),
                       "cuda": True}
        except (OSError, subprocess.SubprocessError, ValueError):
            pass

        return {
            "os": f"{platform.system()} {platform.release()}",
            "machine": platform.machine(),
            "cpu": platform.processor() or platform.machine(),
            "ram_gb": ram_gb,
            "gpu": gpu,
            "python": platform.python_version(),
        }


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

        Sunucu biz başlatmadıysak bile (örn. elle açıldı veya JarvisCore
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
            with urllib.request.urlopen(f"{self.base_url}/health", timeout=2) as r:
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
        # kritiğe yakınsa ve model kısa süredir kullanılmıyorsa
        # boşalt — sayfa dosyası/çökme riskini önler.
        if idle >= 120:
            ram_free = self._free_ram_mb()
            vram_free = self._free_vram_mb()
            pressure = (ram_free is not None and ram_free < 6 * 1024) or \
                       (vram_free is not None and vram_free < 3 * 1024)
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
                suffixes = (".block_count", ".head_count_kv",
                            ".key_length")
                canon = {".block_count": "llama.block_count",
                         ".head_count_kv": "llama.attention.head_count_kv",
                         ".key_length": "llama.attention.key_length"}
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
            return {"ok": False,
                    "error": (f"Bellek yetersiz: model ~{need_mb/1024:.1f} GB "
                              f"(model {detail['model_mb']/1024:.1f} + KV "
                              f"{detail['kv_mb']/1024:.1f} + overhead) "
                              f"istiyor; boş RAM+VRAM ~{avail/1024:.1f} GB. "
                              f"Daha küçük model seçin, ctx_size'i düşürün "
                              f"veya başka uygulamaları kapatın."),
                    **detail}
        return {"ok": True, **detail}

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

        8085 yalnızca JarvisCore runtime'ına ayrılmıştır; orada dinleyen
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
            self._proc = subprocess.Popen(
                cmd, stdout=self._log_f or subprocess.DEVNULL,
                stderr=self._log_f or subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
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
                    return {"ok": True, "status": self.status()}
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

    def chat(self, messages: list[dict[str, str]], *,
             temperature: float = 0.7, max_tokens: int = 4096) -> dict[str, Any]:
        self._last_used = time.time()
        self._busy += 1
        try:
            return self._chat_inner(messages, temperature, max_tokens)
        finally:
            self._busy -= 1

    def _chat_inner(self, messages, temperature, max_tokens):
        payload = json.dumps({
            "messages": messages, "temperature": temperature,
            "max_tokens": max_tokens, "stream": False,
        }).encode()
        req = urllib.request.Request(
            f"{self.base_url}/v1/chat/completions", data=payload,
            headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=900) as r:
                data = json.loads(r.read().decode())
            msg = data["choices"][0]["message"]
            return {"ok": True, "reply": msg.get("content") or "",
                    "reasoning": msg.get("reasoning_content") or "",
                    "finish_reason": data["choices"][0].get(
                        "finish_reason"),
                    "usage": data.get("usage", {})}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def chat_stream(self, messages: list[dict[str, str]], *,
                    temperature: float = 0.7,
                    max_tokens: int = 4096):
        """SSE akışı: içerik deltalarını yield eder (server /v1/chat/completions)."""
        self._last_used = time.time()
        self._busy += 1
        try:
            yield from self._chat_stream_inner(
                messages, temperature, max_tokens)
        finally:
            self._busy -= 1

    def _chat_stream_inner(self, messages, temperature, max_tokens):
        payload = json.dumps({
            "messages": messages, "temperature": temperature,
            "max_tokens": max_tokens, "stream": True,
        }).encode()
        req = urllib.request.Request(
            f"{self.base_url}/v1/chat/completions", data=payload,
            headers={"Content-Type": "application/json"})
        finish_reason = ""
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
        except Exception as e:
            yield f"\n\n[akış hatası: {e}]"


class OllamaServer:
    """Ollama çalışma zamanı köprüsü.

    docs/06: JarvisCore model çalıştırmayı kendi içinde sunar; kullanıcı
    ayrı pencere açmaz. Ollama bu makinede kurulu olduğundan mevcut GGUF
    çekirdeklerini doğrudan kullanırız. `ollama serve` gerekirse arka
    planda başlatılır.
    """

    def __init__(self, exe: str | None = None, host: str = "127.0.0.1",
                 port: int = 11434) -> None:
        self.exe = exe or self._find_exe()
        self.host = host
        self.port = port
        self._proc: subprocess.Popen | None = None

    @staticmethod
    def _find_exe() -> str | None:
        found = shutil.which("ollama")
        if found:
            return found
        candidate = (Path.home() / "AppData" / "Local" / "Programs"
                     / "Ollama" / "ollama.exe")
        return str(candidate) if candidate.exists() else None

    @property
    def base_url(self) -> str:
        return f"http://{self.host}:{self.port}"

    # -- HTTP yardımcıları ----------------------------------------------------

    def _get(self, path: str, timeout: float = 3.0):
        try:
            with urllib.request.urlopen(self.base_url + path,
                                        timeout=timeout) as r:
                return json.loads(r.read().decode())
        except Exception:
            return None

    def _post(self, path: str, payload: dict, timeout: float = 600.0):
        data = json.dumps(payload).encode()
        req = urllib.request.Request(
            self.base_url + path, data=data,
            headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode())
        except Exception as e:
            return {"error": str(e)}

    # -- durum -----------------------------------------------------------------

    def status(self) -> dict[str, Any]:
        tags = self._get("/api/tags")
        # Sunucu kapalıysa /api/ps'yi de sorma — ikinci timeout'u atla.
        ps = self._get("/api/ps") if tags is not None else None
        return {
            "installed": bool(self.exe),
            "reachable": tags is not None,
            "running_managed": (self._proc is not None
                                and self._proc.poll() is None),
            "models": [m.get("name") for m in (tags or {}).get("models", [])],
            "loaded": [m.get("name") for m in (ps or {}).get("models", [])],
        }

    def ensure_running(self, wait: float = 15.0) -> dict[str, Any]:
        """Sunucu kapalıysa `ollama serve` arka planda başlatır."""
        if self.status()["reachable"]:
            return {"ok": True, "already": True}
        if not self.exe:
            return {"ok": False, "error": "ollama.exe bulunamadı."}
        try:
            self._proc = subprocess.Popen(
                [self.exe, "serve"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except OSError as e:
            return {"ok": False, "error": f"ollama serve başlatılamadı: {e}"}
        import time as _t
        deadline = _t.time() + wait
        while _t.time() < deadline:
            if self.status()["reachable"]:
                return {"ok": True, "already": False}
            _t.sleep(0.5)
        return {"ok": False, "error": "ollama serve zamanında açılmadı."}

    # -- envanter ---------------------------------------------------------------

    def list_models(self) -> list[dict[str, Any]]:
        tags = self._get("/api/tags") or {}
        return tags.get("models", [])

    def sync_inventory(self, inventory: "ModelInventory") -> list[dict[str, Any]]:
        """Ollama'daki modelleri envantere 'öneri' olarak işler.

        docs/06: sistem modeli tek taraflı eklemez; buradaki kayıtlar
        source='ollama-scan' ile gelir ve etkinleştirme onay ister.
        Yalnızca henüz envanterde runtime_ref'i olmayanları ekler.
        """
        existing = {r.runtime_ref for r in inventory.all()}
        added = []
        for m in self.list_models():
            ref = f"ollama://{m.get('name')}"
            if ref in existing:
                continue
            name = (m.get("name") or "").split(":")[0]
            rec = inventory.add(
                name=name or m.get("name"), path=ref,
                size_bytes=int(m.get("size", 0)),
                license=(m.get("details") or {}).get("license") or "unknown",
                source="ollama-scan", backend="ollama", runtime_ref=ref,
                notes=f"Ollama modeli: {m.get('name')} · "
                      f"{(m.get('details') or {}).get('family', '?')} · "
                      f"{(m.get('details') or {}).get('parameter_size', '?')}",
            )
            added.append(rec.to_dict())
        return added

    # -- çıkarım ------------------------------------------------------------------

    def chat(self, model: str, messages: list[dict[str, str]], *,
             temperature: float = 0.7, max_tokens: int = 1024,
             timeout: float = 900.0) -> dict[str, Any]:
        """Ollama-native /api/chat — OpenAI uyumluluğu için /v1 de var ama
        native uç 'think' ve num_ctx gibi opsiyonları daha iyi taşır."""
        return self._post("/api/chat", {
            "model": model, "messages": messages, "stream": False,
            "options": {"temperature": temperature,
                        "num_predict": max_tokens},
        }, timeout=timeout)

    def warmup(self, model: str) -> dict[str, Any]:
        """Modeli belleğe al (yükleme uzun sürebilir)."""
        return self._post("/api/generate", {
            "model": model, "prompt": "", "stream": False,
            "keep_alive": "10m",
        }, timeout=900.0)

    def unload(self, model: str) -> dict[str, Any]:
        return self._post("/api/generate", {
            "model": model, "prompt": "", "stream": False,
            "keep_alive": 0,
        }, timeout=60.0)
