"""Semantik bellek — bge-m3 embedding servisi.

Ayrı bir `llama-server` örneği (port 8086, `--embeddings`) üzerinde
bge-m3 GGUF çalıştırır; sohbet arşivine ve hafızaya vektör tabanlı
arama katar. Ana sohbet modelinden tamamen bağımsızdır — sohbet
modeli ne yüklü olursa olsun embedding servisi CPU'da küçük ve
hızlı kalır (VRAM'e dokunmaz).

Akış:
  archive.add() → embedder.enqueue(msg_id, content)
  arka plan işçisi → bekleyen mesajları toplu embed'ler → SQLite'a yazar
  /api/archive/semantic?q=... → sorgu embed → kosinüs benzerliği
"""

from __future__ import annotations

import json
import queue
import subprocess
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

RUNTIME_DIR = Path(r"C:\JarvisCore\runtime\llama.cpp")
DEFAULT_MODEL = r"E:\JarvisCoreModels\embed\bge-m3-Q4_K_M.gguf"
PORT = 8086
BATCH = 16


def _find_binary() -> str | None:
    import shutil
    found = shutil.which("llama-server") or shutil.which("llama-server.exe")
    if found:
        return found
    for name in ("llama-server.exe", "llama-server"):
        cand = RUNTIME_DIR / name
        if cand.exists():
            return str(cand)
    return None


class EmbedServer:
    """bge-m3 için ayrı, CPU-only llama-server yaşam döngüsü."""

    def __init__(self, model_path: str | None = None,
                 port: int = PORT) -> None:
        self.model_path = model_path or DEFAULT_MODEL
        self.port = port
        self.binary = _find_binary()
        self.ngl = 0          # 0=CPU, 99=tüm katmanlar GPU
        self._proc: subprocess.Popen | None = None
        self._lock = threading.Lock()
        self._last_used = 0.0
        self._q: "queue.Queue[tuple[int, str]]" = queue.Queue()
        self._worker: threading.Thread | None = None

    # ---------- yaşam döngüsü ----------

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def available(self) -> bool:
        return bool(self.binary) and Path(self.model_path).exists()

    def status(self) -> dict[str, Any]:
        running = self._proc is not None and self._proc.poll() is None
        reachable = False
        if running:
            try:
                with urllib.request.urlopen(
                        f"{self.base_url}/health", timeout=2) as r:
                    reachable = r.status == 200
            except Exception:
                pass
        return {"available": self.available(), "running": running,
                "reachable": reachable, "model": self.model_path,
                "queued": self._q.qsize(),
                "binary": self.binary}

    def _wait_ready(self, timeout: float = 45.0) -> bool:
        """8086 /health 200 olana dek bekle — model yüklenirken 503
        döner, o durumda ölmeyi bekler (öldürmek ısınmayı sıfırlar)."""
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                with urllib.request.urlopen(
                        f"{self.base_url}/health", timeout=2) as r:
                    if r.status == 200:
                        return True
            except urllib.error.HTTPError as e:
                if e.code != 503:
                    return False
            except Exception:  # noqa: BLE001
                return False
            time.sleep(1.0)
        return False

    def _ensure(self) -> bool:
        """Sunucu ayakta değilse başlat; hazır olana dek bekle."""
        if self._proc is not None and self._proc.poll() is None:
            return True
        if not self.available():
            return False
        # Portu tutan süreç backend'den bağımsız (yetim) olabilir —
        # sağlıklıysa SAHİPLEN: öldürüp yeniden başlatmak ~60sn'lik
        # model yüklemesini her restart'ta tekrarlatırdı. Yalnızca
        # sağlıksız/zombie bir port sahibi temizlenir.
        if self._port_open():
            if self._wait_ready(45):
                return True
            self._kill_port()
        args = [self.binary, "-m", self.model_path,
                "--host", "127.0.0.1", "--port", str(self.port),
                "--embeddings", "-c", "8192", "-ngl", str(self.ngl),
                "--threads", "4",
                # ubatch 512'de tek uzun mesaj 500 veriyordu
                "-b", "4096", "-ub", "4096"]
        self._proc = subprocess.Popen(
            args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        deadline = time.time() + 60
        while time.time() < deadline:
            if self._proc.poll() is not None:
                self._proc = None
                return False
            if self._port_open():
                return True
            time.sleep(0.5)
        return False

    def _port_open(self) -> bool:
        import socket
        try:
            with socket.create_connection(("127.0.0.1", self.port),
                                          timeout=1):
                return True
        except OSError:
            return False

    def _kill_port(self) -> None:
        """Portu tutan süreci sonlandır (yalnızca llama-server)."""
        try:
            out = subprocess.run(
                ["powershell", "-NoProfile", "-Command",
                 f"Get-NetTCPConnection -LocalPort {self.port} "
                 "-State Listen -ErrorAction SilentlyContinue | "
                 "ForEach-Object { $_.OwningProcess }"],
                capture_output=True, text=True, timeout=10,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            for tok in out.stdout.split():
                try:
                    pid = int(tok)
                except ValueError:
                    continue
                subprocess.run(
                    ["taskkill", "/PID", str(pid), "/F"],
                    capture_output=True, timeout=10,
                    creationflags=getattr(
                        subprocess, "CREATE_NO_WINDOW", 0))
        except Exception:
            pass

    def configure(self, *, ngl: int | None = None,
                  model_path: str | None = None) -> None:
        """Çalışma ayarlarını günceller; değiştiyse sunucuyu yeniden
        başlatır (sonraki embed çağrısında yeni argümanlarla açılır)."""
        changed = False
        if ngl is not None and int(ngl) != self.ngl:
            self.ngl = int(ngl)
            changed = True
        if model_path and str(model_path) != self.model_path:
            self.model_path = str(model_path)
            changed = True
        if changed:
            self.stop()

    def stop(self) -> None:
        if self._proc and self._proc.poll() is None:
            self._proc.terminate()
            try:
                self._proc.wait(timeout=10)
            except Exception:
                self._proc.kill()
        self._proc = None

    # ---------- embedding ----------

    def embed(self, texts: list[str]) -> list[list[float]] | None:
        """Metin listesi → vektör listesi. Hata/kapasite yoksa None."""
        if not texts:
            return []
        with self._lock:
            if not self._ensure():
                self._log("ensure failed")
                return None
            body = json.dumps({"input": texts}).encode()
            req = urllib.request.Request(
                f"{self.base_url}/v1/embeddings", data=body,
                headers={"Content-Type": "application/json"})
            try:
                with urllib.request.urlopen(req, timeout=60) as r:
                    data = json.loads(r.read().decode())
                vecs = [d["embedding"] for d in data.get("data", [])]
                self._last_used = time.time()
                return vecs if len(vecs) == len(texts) else None
            except Exception as e:
                self._log(f"embed http error: {e!r}")
                return None

    # ---------- arka plan işçisi ----------

    def enqueue(self, msg_id: int, content: str) -> None:
        """Yeni mesajı embed kuyruğuna at (arşivden çağrılır)."""
        if not self.available():
            return
        try:
            self._q.put_nowait((msg_id, content[:4000]))
            self._ensure_worker()
        except Exception:
            pass

    def start(self) -> None:
        """Arka plan işçisini başlat — açılışta bir kez çağrılır;
        kuyruk boşsa arşivdeki gömülmemiş mesajları yakalar."""
        if self.available():
            self._ensure_worker()

    def _ensure_worker(self) -> None:
        if self._worker is not None and self._worker.is_alive():
            return
        self._worker = threading.Thread(target=self._work, daemon=True)
        self._worker.start()

    def _log(self, msg: str) -> None:
        try:
            log = Path(__file__).resolve().parents[3] / "data" / "embed.log"
            with open(log, "a", encoding="utf-8") as f:
                f.write(f"{time.strftime('%H:%M:%S')} {msg}\n")
        except Exception:
            pass

    def _work(self) -> None:
        """Kuyruktaki + arşivdeki gömülmemiş mesajları işler."""
        from .archive import archive
        self._log("worker started")
        while True:
            try:
                self._work_once(archive)
            except Exception as e:
                self._log(f"worker error: {e!r}")
                time.sleep(10)

    def _work_once(self, archive) -> None:
        batch: list[tuple[int, str]] = []
        try:
            while len(batch) < BATCH:
                batch.append(self._q.get_nowait())
        except queue.Empty:
            pass
        if not batch:
            # Kuyruk boş — arşivde gömülmemiş eski mesajları da yakala
            try:
                batch = archive.pending_embeddings(BATCH)
            except Exception:
                batch = []
            if not batch:
                time.sleep(15)
                return
        texts = [t for _, t in batch]
        vecs = self.embed(texts)
        if vecs is None:
            # Sunucu açılamadı — mesajları geri koy, bekle
            for item in batch:
                self._q.put(item)
            self._log(f"embed failed, requeued {len(batch)}")
            time.sleep(30)
            return
        try:
            for (mid, _), v in zip(batch, vecs):
                archive.add_embedding(mid, v)
        except Exception as e:
            self._log(f"store error: {e!r}")
        time.sleep(0.2)


embedder = EmbedServer()
