"""Prosedürel bellek — başarılı ajan çalışmalarını şablon olarak saklar.

Her `done` olan agent run'ı (plan + araç adımlarıyla) normalize bir
"prosedür"e dönüştürülür. Aynı türde istek geldiğinde `recall()`
en benzer şablonu bulur; model "geçen sefer bu işi şöyle bitirmiştin"
diye bağlam olarak kullanabilir.

Kayıt yalnızca `finish(ok=True)` sonrası ve en az 2 araç adımı (veya
plan) olan çalışmalardan yapılır — tek mesajlık sohbetler şablon
olmaz. Benzerlik basit token-kesişimiyle hesaplanır (vektör servis
bağımlılığı yok); proje eşleşmesi skoru güçlendirir.
"""

from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path
from typing import Any

DATA = Path(__file__).resolve().parents[3] / "data"
PROCEDURES_FILE = DATA / "procedures.json"

# Kelime öbekleri çok muğlak — şablon eşleşmesinde gürültü yapar.
_STOP = {
    "ve", "ile", "için", "bir", "bu", "şu", "o", "da", "de", "ki",
    "mi", "mı", "mu", "mü", "ne", "nasıl", "neden", "ama", "veya",
    "ya", "hem", "gibi", "daha", "çok", "en", "sonra", "önce",
    "the", "a", "an", "to", "of", "in", "on", "for", "and", "or",
    "is", "are", "it", "this", "that", "with", "as", "at", "by",
    "yap", "yapabilir", "misin", "musun", "lütfen", "lutfen", "bana",
    "beni", "sen", "ben", "var", "yok", "olsun", "olur", "eder",
    "ederim", "et", "ol", "al", "ver", "gör", "gore", "bak", "çalış",
    "calis", "istiyorum", "istiyoruz", "yeni", "tekrar", "devam",
}
_TOKEN_RE = re.compile(r"[a-zçğıöşüâîû0-9_]{3,}", re.I)

# Eşleşme eşiği: sorgu token'larının en az %55'i şablonda geçmeli.
MATCH_THRESHOLD = 0.55
MAX_PROCEDURES = 120


def _tokens(text: str) -> set[str]:
    return {t for t in _TOKEN_RE.findall((text or "").lower())
            if t not in _STOP}


class Procedures:
    def __init__(self, path: Path | str = PROCEDURES_FILE) -> None:
        self.path = Path(path)
        self._lock = threading.RLock()

    def _load(self) -> dict[str, Any]:
        if self.path.exists():
            try:
                return json.loads(self.path.read_text(encoding="utf-8"))
            except Exception:
                pass
        return {"procedures": {}}

    def _save(self, data: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1),
                       encoding="utf-8")
        tmp.replace(self.path)

    # -- kayıt ---------------------------------------------------------------

    def maybe_from_run(self, run: dict | None) -> dict | None:
        """Başarılı biten agent run'ını prosedür şablonuna çevirir.

        Şartlar: status=done, en az 2 ilerleme adımı veya plan,
        anlamlı mesaj (>15 karakter). Aynı imzalı şablon varsa
        `uses`/`successes` arttırılır (tekrar eden desen güçlenir).
        """
        if not run or run.get("status") != "done":
            return None
        msg = (run.get("message") or "").strip()
        if len(msg) < 15:
            return None
        steps = run.get("progress") or []
        plan = run.get("plan") or []
        if len(steps) < 2 and not plan:
            return None
        # İmza: araç adlarının normalize dizisi (tekrarlılar tekilleşir)
        tool_seq = []
        for s in steps:
            t = str(s.get("tool") or "").lower().strip()
            if t and (not tool_seq or tool_seq[-1] != t):
                tool_seq.append(t)
        signature = "|".join(tool_seq[:15]) or (
            "plan:" + "|".join(str(p)[:60] for p in plan[:8]))
        if not signature.strip("|"):
            return None

        with self._lock:
            data = self._load()
            procs = data["procedures"]
            now = time.time()
            # Aynı imza + aynı proje → mevcut şablonu güçlendir
            for p in procs.values():
                if (p.get("signature") == signature
                        and p.get("project_id") == run.get("project_id")):
                    p["uses"] = int(p.get("uses") or 0) + 1
                    p["successes"] = int(p.get("successes") or 0) + 1
                    p["last_used"] = now
                    p["message_sample"] = msg[:300]
                    self._save(data)
                    _award_proc(10, p.get("title") or "prosedür")
                    return p
            pid = f"p{int(now)}{len(procs) % 97:02d}"
            proc = {
                "id": pid,
                "signature": signature,
                "title": _title(msg),
                "message_sample": msg[:300],
                "project_id": run.get("project_id"),
                "steps": [str(s.get("label") or s.get("tool") or "")[:80]
                          for s in steps[:12]],
                "plan": [str(x)[:120] for x in plan[:10]],
                "tools": tool_seq[:15],
                "uses": 1, "successes": 1,
                "created_at": now, "last_used": now,
            }
            procs[pid] = proc
            # Şişme kontrolü — en az kullanılanları at
            if len(procs) > MAX_PROCEDURES:
                ordered = sorted(procs.items(),
                                 key=lambda kv: (kv[1].get("uses") or 0,
                                                 kv[1].get("last_used") or 0))
                for k, _ in ordered[:len(procs) - MAX_PROCEDURES]:
                    procs.pop(k, None)
            self._save(data)
            _award_proc(25, proc.get("title") or "prosedür")
            return proc

    # -- hatırlama ------------------------------------------------------------

    def recall(self, message: str,
               project_id: str | None = None) -> dict | None:
        """Mesaja en benzer prosedürü döndürür (eşik üstü).

        Skor = token kapsama oranı; aynı proje +%20, şablonun kullanım
        sayısı küçük bir bonus ekler. Eşik altındaysa None.
        """
        q = _tokens(message)
        if len(q) < 2:
            return None
        best, best_score = None, 0.0
        with self._lock:
            procs = list(self._load()["procedures"].values())
        for p in procs:
            pt = _tokens((p.get("message_sample") or "") + " "
                         + " ".join(p.get("plan") or []))
            if not pt:
                continue
            cover = len(q & pt) / len(q)
            if cover < MATCH_THRESHOLD:
                continue
            score = cover
            if project_id and p.get("project_id") == project_id:
                score += 0.20
            score += min(int(p.get("uses") or 0), 5) * 0.02
            if score > best_score:
                best, best_score = p, score
        if best:
            self.record_use(best["id"])
            return {"procedure": best, "score": round(best_score, 3)}
        return None

    def record_use(self, pid: str) -> None:
        with self._lock:
            data = self._load()
            p = data["procedures"].get(pid)
            if p:
                p["uses"] = int(p.get("uses") or 0) + 1
                p["last_used"] = time.time()
                self._save(data)

    # -- sorgu ------------------------------------------------------------------

    def list(self, *, project_id: str | None = None,
             limit: int = 50) -> list[dict]:
        with self._lock:
            procs = list(self._load()["procedures"].values())
        if project_id:
            procs = [p for p in procs if p.get("project_id") == project_id]
        procs.sort(key=lambda p: (p.get("last_used") or 0), reverse=True)
        return [dict(p) for p in procs[:limit]]

    def delete(self, pid: str) -> bool:
        with self._lock:
            data = self._load()
            if pid in data["procedures"]:
                del data["procedures"][pid]
                self._save(data)
                return True
        return False

    def note_for(self, hit: dict) -> str:
        """recall() sonucunu prompt notuna çevirir."""
        p = hit["procedure"]
        steps = p.get("steps") or p.get("plan") or []
        step_txt = "; ".join(steps[:5])
        note = (f"Prosedürel bellek: '{p['title']}' adlı benzer iş "
                f"{int(p.get('uses') or 0)} kez başarılı tamamlandı"
                + (f" — adımlar: {step_txt}" if step_txt else "")
                + ". Kullanıcıya 'geçen sefer şöyle yapmıştık' diye "
                  "kısaca değinebilirsin; aynı yolu izlemeni öner.")
        if hit["score"] >= 0.9 and int(p.get("uses") or 0) >= 3:
            note += (" Eşleşme güçlü — emin değilsen kullanıcıya "
                     "'aynı yolu uygulayayım mı?' diye sor.")
        return note

    def recall_note(self, message: str,
                    project_id: str | None = None) -> str | None:
        """Prompt'a eklenecek tek satırlık Türkçe not — recall() sarar."""
        hit = self.recall(message, project_id)
        return self.note_for(hit) if hit else None


def _award_proc(xp: int, label: str) -> None:
    """Karakter XP — prosedür kaydı/tekrarı küçük ödül."""
    try:
        from marjio.core import character as _ch  # noqa: PLC0415
        _ch.award("procedure", xp, label=f"prosedür: {label[:80]}")
    except Exception:  # noqa: BLE001 — karakter opsiyonel
        pass


def _title(msg: str) -> str:
    s = re.sub(r"\s+", " ", (msg or "").strip())
    return (s[:72] + "…") if len(s) > 72 else (s or "iş")


procedures = Procedures()
