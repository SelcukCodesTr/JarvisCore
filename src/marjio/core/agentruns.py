"""Kalıcı ajan çalışması kaydı — elektrik/internet kesintisinde
yarım kalan model destekli sohbet turlarını restart'ta bulur.

Her model turu `begin` ile 'running' olarak diske yazılır; normal
bitişte 'done' olur. Süreç beklenmedik şekilde ölürse kayıt 'running'
kalır; açılışta `recover()` bunları 'interrupted' yapar ve otomatik
devam mekanizması (app.py) kaldığı yerden yeniden koşturur.

Not: bu katman çalışma durumunu diske yazar; OpenCode'un
step-snapshot deseninin hafif karşılığı olarak her tamamlanan araç
çağrısı `progress()` ile kısa özeti kaydedilir — resume notuna
enjekte edilip modelin aynı adımları tekrarlaması önlenir.
Kesinti anındaki tam araç mesajları yine diske yazılmaz.
"""

from __future__ import annotations

import json
import threading
import time
import uuid
from pathlib import Path
from typing import Any

DATA = Path(__file__).resolve().parents[3] / "data"
RUNS_FILE = DATA / "agentruns.json"

# Aynı iş için otomatik devam denemesi üst sınırı — sürekli çöken
# bir istek sonsuz resume döngüsü yaratmasın.
MAX_RESUME_COUNT = 2

VALID_STATUS = {"running", "done", "failed", "interrupted", "resumed"}


class AgentRuns:
    def __init__(self, path: Path | str = RUNS_FILE) -> None:
        self.path = Path(path)
        self._lock = threading.Lock()

    # -- kalıcılık ---------------------------------------------------------

    def _load(self) -> dict[str, Any]:
        if self.path.exists():
            try:
                return json.loads(self.path.read_text(encoding="utf-8"))
            except Exception:
                pass
        return {"runs": {}}

    def _save(self, data: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2),
                       encoding="utf-8")
        tmp.replace(self.path)

    # -- API -----------------------------------------------------------------

    def begin(self, message: str, *, project_id: str | None = None,
              conversation_id: str | None = None,
              model: str | None = None,
              resume_of: str | None = None,
              kind: str = "chat") -> dict:
        """Yeni çalışma kaydı açar. resume_of verilirse eski kayıt
        'resumed' olur ve resume_count devredilir.
        kind: chat | routine | team | swarm — kaynağı ayırt eder."""
        with self._lock:
            data = self._load()
            runs = data["runs"]
            resume_count = 0
            if resume_of and resume_of in runs:
                old = runs[resume_of]
                resume_count = int(old.get("resume_count") or 0) + 1
                old["status"] = "resumed"
                old["ended_at"] = time.time()
            rid = uuid.uuid4().hex[:12]
            run = {
                "id": rid, "message": (message or "")[:500],
                "project_id": project_id,
                "conversation_id": conversation_id,
                "model": model, "status": "running",
                "kind": str(kind or "chat")[:20],
                "resume_count": resume_count,
                "resume_of": resume_of,
                "created_at": time.time(), "started_at": time.time(),
                "ended_at": None, "error": None,
            }
            runs[rid] = run
            self._save(data)
            return dict(run)

    def get(self, rid: str) -> dict | None:
        r = self._load()["runs"].get(rid)
        return dict(r) if r else None

    def list(self, *, status: str | None = None,
             limit: int = 50) -> list[dict]:
        runs = list(self._load()["runs"].values())
        if status:
            runs = [r for r in runs if r.get("status") == status]
        runs.sort(key=lambda r: r.get("created_at") or 0, reverse=True)
        # dosya şişmesin: son N kayıt dışını buda
        return [dict(r) for r in runs[:limit]]

    def finish(self, rid: str, *, ok: bool = True,
               error: str | None = None,
               meta: dict | None = None) -> dict | None:
        with self._lock:
            data = self._load()
            r = data["runs"].get(rid)
            if not r:
                return None
            r["status"] = "done" if ok else "failed"
            r["ended_at"] = time.time()
            if error:
                r["error"] = error[:300]
            if meta:
                # Tur-sonu meta'sı (DoD kararları, açık riskler) —
                # resume_note bunu 'Open risks' karşılığı olarak okur.
                r["meta"] = meta
            self._save(data)
            return dict(r)

    def progress(self, rid: str, *, tool: str, out: str = "",
                 round_no: int | None = None, duration_ms: int = 0,
                 started_ts: float | None = None,
                 label: str = "", status: str = "done") -> None:
        """Tamamlanan araç çağrısının kısa özetini kayda ekler.

        Resume sırasında modele 'bunlar zaten yapıldı' diye gösterilir;
        son 15 adım tutulur, dosya şişmesin. O1/O2: adım süresi, durumu
        ve etiketi de kaydedilir; O5: skip/cancel bayrakları step
        üzerinde tutulur (API katmanı yazar).
        """
        with self._lock:
            data = self._load()
            r = data["runs"].get(rid)
            if not r:
                return
            steps = r.setdefault("progress", [])
            steps.append({"tool": str(tool or "")[:60],
                          "label": str(label or tool or "")[:80],
                          "out": str(out or "")[:200],
                          "round": round_no, "ts": time.time(),
                          "started_ts": started_ts,
                          "duration_ms": int(duration_ms or 0),
                          "status": status})
            del steps[:-15]
            self._save(data)

    def set_step_flag(self, rid: str, idx: int, key: str, value=True):
        """O5 — adım düzeyinde iptal/atla bayrağı (işbirlikçi)."""
        if key not in ("skipped", "cancelled"):
            raise ValueError("geçersiz adım bayrağı")
        with self._lock:
            data = self._load()
            r = data["runs"].get(rid)
            if not r:
                return None
            steps = r.setdefault("progress", [])
            if idx < 0 or idx >= len(steps):
                return None
            steps[idx][key] = bool(value)
            self._save(data)
            return steps[idx]

    def set_plan(self, rid: str, steps: list[str]) -> dict | None:
        """O1 — çalışma planını kayda ekler/günceller."""
        with self._lock:
            data = self._load()
            r = data["runs"].get(rid)
            if not r:
                return None
            r["plan"] = [str(s)[:160] for s in (steps or [])][:20]
            self._save(data)
            return r

    def recover(self) -> list[dict]:
        """Açılışta 'running' kalan kayıtları 'interrupted' yapar."""
        with self._lock:
            data = self._load()
            out = []
            for r in data["runs"].values():
                if r.get("status") == "running":
                    r["status"] = "interrupted"
                    r["ended_at"] = time.time()
                    out.append(dict(r))
            if out:
                self._save(data)
            return out

    def remove(self, rid: str) -> bool:
        """Tek kaydı siler; yoksa False."""
        with self._lock:
            data = self._load()
            if rid not in data["runs"]:
                return False
            del data["runs"][rid]
            self._save(data)
            return True

    def remove_many(self, *, statuses: set[str] | None = None,
                    older_than_days: float | None = None) -> int:
        """Filtreye uyan kayıtları toplu siler; silinen sayıyı döner.

        statuses None → durum filtresi yok; older_than_days None →
        yaş filtresi yok. İkisi de None ise hiçbir şey silinmez
        (kazaî toplu silme koruması)."""
        if not statuses and older_than_days is None:
            return 0
        cutoff = (time.time() - older_than_days * 86400
                  if older_than_days else None)
        with self._lock:
            data = self._load()
            runs = data["runs"]
            drop = [k for k, r in runs.items()
                    if (not statuses
                        or str(r.get("status")) in statuses)
                    and (cutoff is None
                         or (r.get("created_at") or 0) < cutoff)]
            for k in drop:
                runs.pop(k, None)
            if drop:
                self._save(data)
            return len(drop)

    def prune(self, keep: int = 200) -> int:
        """Eski kayıtları budar — dosya sınırsız büyümesin."""
        with self._lock:
            data = self._load()
            runs = data["runs"]
            if len(runs) <= keep:
                return 0
            ordered = sorted(runs.items(),
                             key=lambda kv: kv[1].get("created_at") or 0)
            drop = ordered[:len(runs) - keep]
            for k, _ in drop:
                runs.pop(k, None)
            self._save(data)
            return len(drop)


def record_event(rid: str | None, ev: dict) -> None:
    """Ajan olayını çalışma kaydına işler — plan ve tamamlanan araç
    adımları diske yazılır; kesinti/resume bunları geri okur
    (OpenCode step-snapshot deseninin hafif karşılığı).

    `tool_done` → progress() kısa özeti; `plan` → set_plan() kayıtlı
    plan. Diğer olay tipleri (llm/retry/continuation) yalnızca canlı
    durum içindir, diske yazılmaz. Hata sessizce yutulur — olay
    kaydı akışı asla bloklamaz."""
    try:
        if not rid:
            return
        if ev.get("type") == "tool_done":
            runs.progress(
                rid, tool=str(ev.get("tool") or ""),
                out=str(ev.get("output") or "")[:200],
                round_no=ev.get("round"),
                duration_ms=int(ev.get("duration_ms") or 0),
                started_ts=time.time())
        elif ev.get("type") == "plan":
            runs.set_plan(rid, ev.get("steps") or [])
    except Exception:
        pass


def resume_note(run: dict | None, *, max_steps: int = 15) -> str:
    """Çalışma kaydından resume bağlam notu üretir.

    Kayıtlı plan + tamamlanan araç adımlarının kısa özeti; modelin
    aynı adımları tekrarlamasını önler. Üç resume yolunda ortak
    kullanılır: `resume_run_id` (buton/otomatik devam), doğal
    "devam et" (`orc_claims.devam_note`) ve ileride plan UI'ı.
    """
    if not run:
        return ""
    parts: list[str] = []
    plan = [str(s) for s in (run.get("plan") or []) if str(s).strip()]
    if plan:
        parts.append("Kayıtlı plan:\n" + "\n".join(
            f"- {s[:120]}" for s in plan[:10]))
    steps = [s for s in (run.get("progress") or []) if isinstance(s, dict)]
    if steps:
        parts.append(
            "Tamamlanan adımlar (tekrar etme — önce durumlarını "
            "kontrol et):\n" + "\n".join(
                f"- {s.get('tool')}: {str(s.get('out') or '')[:120]}"
                for s in steps[-max_steps:]))
    # Açık riskler — son turun DoD/jüri kararları 'eksik' bulduysa
    # resume eden model bunu görür (100x STATE.md 'Open risks' karşılığı)
    meta = run.get("meta") or {}
    dod = meta.get("dod") or {}
    risk = str(dod.get("judge_missing") or "").strip()
    if risk:
        parts.append(f"Açık risk — son denetim eksik buldu: {risk[:200]}")
    if not parts:
        return ""
    return "\nKesintiden önceki durum:\n" + "\n\n".join(parts)


runs = AgentRuns()
