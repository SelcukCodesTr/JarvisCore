"""Niyet grafı — varlık/ilişki katmanı (v1).

Bilinen varlıkları (proje, özel araç, skill paketi, MCP sunucusu,
builtin araç) mesaj ve ajan çalışmalarında izler; aynı metinde
birlikte anılan varlıklar arasına ağırlıklı kenar çizer. Amaç:
"docker'da ne sorunlar yaşamıştık?" gibi sorularda düz vektör
aramasının ötesinde ilişkisel bağlam üretmek.

Varlık listesi her `observe` çağrısında taze okunur (kayıtlar az,
performans sorunu yok). Graf `data/intent_graph.json`'da yaşar;
kenarlar {a|b: {w, last}} biçiminde, düğümler {id: {type,label}}.
"""

from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path
from typing import Any

DATA = Path(__file__).resolve().parents[3] / "data"
GRAPH_FILE = DATA / "intent_graph.json"

MAX_NODES = 400
MAX_EDGES = 2500
# Kenar ağırlığı bu değerin altındaki eski kenarlar budanır.
PRUNE_BELOW = 0.5


class IntentGraph:
    def __init__(self, path: Path | str = GRAPH_FILE) -> None:
        self.path = Path(path)
        self._lock = threading.RLock()
        self._entities_cache: tuple[float, list[dict]] = (0.0, [])

    # -- kalıcılık ---------------------------------------------------------

    def _load(self) -> dict[str, Any]:
        if self.path.exists():
            try:
                return json.loads(self.path.read_text(encoding="utf-8"))
            except Exception:
                pass
        return {"nodes": {}, "edges": {}}

    def _save(self, data: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1),
                       encoding="utf-8")
        tmp.replace(self.path)

    # -- varlık envanteri ----------------------------------------------------

    def _entities(self) -> list[dict]:
        """Bilinen varlıklar — 60sn cache'li."""
        now = time.time()
        if now - self._entities_cache[0] < 60:
            return self._entities_cache[1]
        out: list[dict] = []
        try:
            from .workspace import WorkspaceRegistry  # noqa: PLC0415
            reg = WorkspaceRegistry(DATA / "workspaces.json")
            for p in reg.list_projects():
                for key in ("name", "id"):
                    v = str(p.get(key) or "").strip()
                    if len(v) >= 3:
                        out.append({"id": f"proj:{p.get('id')}",
                                    "label": v, "type": "project",
                                    "match": v})
        except Exception:
            pass
        try:
            from . import customtools  # noqa: PLC0415
            for t in customtools.list_tools():
                v = str(t.get("name") or "").strip()
                if len(v) >= 3:
                    out.append({"id": f"ctool:{t.get('id')}",
                                "label": v, "type": "custom_tool",
                                "match": v})
        except Exception:
            pass
        try:
            from . import skillpacks  # noqa: PLC0415
            for s in skillpacks.list_packs():
                v = str(s.get("name") or "").strip()
                if len(v) >= 3:
                    out.append({"id": f"skill:{v.lower()}",
                                "label": v, "type": "skill",
                                "match": v})
        except Exception:
            pass
        try:
            from .mcp import mcp  # noqa: PLC0415
            for s in mcp.list_servers():
                v = str(s.get("name") or "").strip()
                if len(v) >= 3:
                    out.append({"id": f"mcp:{v.lower()}",
                                "label": v, "type": "mcp_server",
                                "match": v})
        except Exception:
            pass
        # Builtin araç adları — agent run'larında kenar üretir
        for t in ("run_command", "read_file", "write_file", "list_dir",
                  "search_files", "web_search", "web_fetch", "edit_file",
                  "delete_path", "ask_user", "browser_observe",
                  "browser_act",
                  "stt", "tts", "image_generate", "video_generate"):
            out.append({"id": f"tool:{t}", "label": t, "type": "tool",
                        "match": t.replace("_", " ")})
            out.append({"id": f"tool:{t}", "label": t, "type": "tool",
                        "match": t})
        self._entities_cache = (now, out)
        return out

    def _find(self, text: str) -> list[dict]:
        """Metinde geçen varlıkları döndürür (kelime-sınırı eşleşme)."""
        low = f" {text.lower()} "
        hits = []
        seen = set()
        for e in self._entities():
            m = e["match"].lower().strip()
            if len(m) < 3 or e["id"] in seen:
                continue
            # çok-kelimeli adlar boşlukla, tek kelime sınırla
            pat = re.escape(m)
            if " " in m:
                ok = m in low
            else:
                ok = re.search(rf"(?<!\w){pat}(?!\w)", low) is not None
            if ok:
                seen.add(e["id"])
                hits.append(e)
        return hits

    # -- kenar yazımı ---------------------------------------------------------

    @staticmethod
    def _ekey(a: str, b: str) -> str:
        return "|".join(sorted((a, b)))

    def _bump(self, data: dict, a: str, b: str, w: float = 1.0) -> None:
        if a == b:
            return
        key = self._ekey(a, b)
        e = data["edges"].setdefault(key, {"a": a, "b": b,
                                          "w": 0.0, "last": 0.0})
        e["w"] = round(float(e.get("w") or 0) + w, 3)
        e["last"] = time.time()

    def _prune(self, data: dict) -> None:
        edges = data["edges"]
        if len(edges) > MAX_EDGES:
            ordered = sorted(edges.items(),
                             key=lambda kv: kv[1].get("w") or 0)
            for k, _ in ordered[:len(edges) - MAX_EDGES]:
                edges.pop(k, None)
        # zayıf + eski kenarları seyrek buda
        now = time.time()
        for k in [k for k, e in edges.items()
                  if (e.get("w") or 0) < PRUNE_BELOW
                  and now - (e.get("last") or 0) > 30 * 86400]:
            edges.pop(k, None)
        nodes = data["nodes"]
        if len(nodes) > MAX_NODES:
            # en zayıf bağlantılı düğümleri at
            deg = {nid: 0 for nid in nodes}
            for e in edges.values():
                deg[e["a"]] = deg.get(e["a"], 0) + 1
                deg[e["b"]] = deg.get(e["b"], 0) + 1
            for nid in sorted(deg, key=deg.get)[:len(nodes) - MAX_NODES]:
                nodes.pop(nid, None)

    # -- gözlem ---------------------------------------------------------------

    def observe(self, text: str, *, project_id: str | None = None,
                extra_entities: list[str] | None = None) -> int:
        """Metindeki varlıkları + eş-oluşum kenarlarını kaydeder.

        `extra_entities` düğüm id'leri (örn. projenin kanonik id'si)
        metinde adı geçmese bile kenar kurar."""
        hits = self._find(text or "")
        ids = [h["id"] for h in hits]
        if project_id:
            ids.append(f"proj:{project_id}")
        ids.extend(extra_entities or [])
        if len(ids) < 2:
            return 0
        with self._lock:
            data = self._load()
            nodes = data["nodes"]
            for h in hits:
                nodes[h["id"]] = {"type": h["type"], "label": h["label"]}
            for eid in ids:
                if eid not in nodes:
                    nodes[eid] = {"type": "entity", "label": eid.split(":", 1)[-1]}
            # tam-eşleşme (krenar) + varlık-proje kenarları
            for i, a in enumerate(ids):
                for b in ids[i + 1:]:
                    self._bump(data, a, b)
            self._prune(data)
            self._save(data)
        return len(ids)

    def observe_run(self, run: dict | None) -> int:
        """Ajan çalışmasından kenar üret — proje↔kullanılan araçlar."""
        if not run:
            return 0
        pid = run.get("project_id")
        tools = []
        for s in (run.get("progress") or [])[:15]:
            t = str(s.get("tool") or "").lower().strip()
            if t:
                tools.append(f"tool:{t}")
        ids = tools[:]
        if pid:
            ids.append(f"proj:{pid}")
        # mesajdaki varlıklar da kenara girer
        self.observe(run.get("message") or "", project_id=pid,
                     extra_entities=tools)
        return len(ids)

    # -- sorgu -----------------------------------------------------------------

    def expand(self, text: str, *, limit: int = 6) -> list[dict]:
        """Metindeki varlıkların en güçlü komşularını döndürür."""
        seeds = [h["id"] for h in self._find(text or "")]
        if not seeds:
            return []
        seed_set = set(seeds)
        scored: dict[str, float] = {}
        with self._lock:
            data = self._load()
            nodes = data["nodes"]
        for e in data["edges"].values():
            a, b = e.get("a"), e.get("b")
            w = float(e.get("w") or 0)
            if a in seed_set and b not in seed_set:
                scored[b] = scored.get(b, 0) + w
            elif b in seed_set and a not in seed_set:
                scored[a] = scored.get(a, 0) + w
        ranked = sorted(scored.items(), key=lambda kv: -kv[1])[:limit]
        out = []
        for nid, w in ranked:
            n = nodes.get(nid) or {}
            out.append({"id": nid, "label": n.get("label") or nid,
                        "type": n.get("type") or "entity",
                        "weight": round(w, 1)})
        return out

    def context_note(self, message: str,
                     project_id: str | None = None) -> str | None:
        """Prompt'a eklenecek kısa Türkçe ilişki notu."""
        rel = self.expand(message)
        if not rel:
            return None
        top = rel[:4]
        txt = ", ".join(f"{r['label']}({r['type']})" for r in top)
        return ("Niyet grafı: bu mesajla ilişkili kayıtlı varlıklar → "
                f"{txt}. İlgiliyse doğal biçimde değinebilirsin.")

    def stats(self) -> dict:
        with self._lock:
            data = self._load()
        return {"nodes": len(data["nodes"]), "edges": len(data["edges"]),
                "types": sorted({n.get("type") for n in
                                 data["nodes"].values()})}

    def list_edges(self, limit: int = 100) -> list[dict]:
        with self._lock:
            data = self._load()
        edges = sorted(data["edges"].values(),
                       key=lambda e: -(e.get("w") or 0))[:limit]
        nodes = data["nodes"]
        return [{"a": nodes.get(e["a"], {}).get("label", e["a"]),
                 "b": nodes.get(e["b"], {}).get("label", e["b"]),
                 "weight": e.get("w")} for e in edges]


intent_graph = IntentGraph()
