"""Çalışma alanı kayıt defteri: projeler ve kök klasör eşleşmesi.

docs/16: her proje, kalıcı hafızada proje kimliği ile seçilen çalışma
köküne eşlenir. JarvisCore kökü (ayar/hafıza/günlük) ile kullanıcı
proje klasörleri ayrıdır.
"""

from __future__ import annotations

import json
import time
import uuid
from pathlib import Path
from typing import Any


class WorkspaceRegistry:
    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if not self.path.exists():
            self.path.write_text('{"projects": {}}', encoding="utf-8")

    def _load(self) -> dict[str, Any]:
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return {"projects": {}}

    def _save(self, data: dict[str, Any]) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2),
                       encoding="utf-8")
        tmp.replace(self.path)

    def create_project(self, name: str, root_path: str, *,
                       description: str = "") -> dict[str, Any]:
        data = self._load()
        pid = uuid.uuid4().hex[:12]
        project = {
            "id": pid,
            "name": name,
            "root_path": str(Path(root_path)),
            "description": description,
            "created_at": time.time(),
            "permission_mode": "kisitli",
        }
        data["projects"][pid] = project
        self._save(data)
        return project

    def get(self, project_id: str) -> dict[str, Any] | None:
        return self._load()["projects"].get(project_id)

    def list_projects(self) -> list[dict[str, Any]]:
        return list(self._load()["projects"].values())

    def update_project(self, project_id: str, **fields) -> dict | None:
        """İzin verilen alanları günceller (arşiv, renk, ad, açıklama)."""
        data = self._load()
        p = data["projects"].get(project_id)
        if not p:
            return None
        for k in ("archived", "color", "name", "description",
                  "root_path", "trust"):
            if k in fields:
                p[k] = (str(Path(fields[k])) if k == "root_path"
                        else fields[k])
        self._save(data)
        return p

    def delete_project(self, project_id: str) -> bool:
        """Proje kaydını siler — disk'teki klasöre DOKUNMAZ."""
        data = self._load()
        if project_id not in data["projects"]:
            return False
        del data["projects"][project_id]
        self._save(data)
        return True

    def set_mode(self, project_id: str, mode: str) -> bool:
        # Savunma derinliği: API katmanı enum doğrular ama depo da
        # geçersiz modu reddetsin (doğrudan çağrılan yollar için).
        if mode not in ("yasak", "kisitli", "serbest"):
            return False
        data = self._load()
        p = data["projects"].get(project_id)
        if not p:
            return False
        p["permission_mode"] = mode
        self._save(data)
        return True

    # -- görevler (docs/05 görev panosu) ---------------------------------------

    def add_task(self, project_id: str, title: str, *,
                 description: str = "", priority: str = "normal") -> dict[str, Any] | None:
        data = self._load()
        p = data["projects"].get(project_id)
        if not p:
            return None
        task = {
            "id": uuid.uuid4().hex[:8],
            "title": title,
            "description": description,
            "priority": priority,
            "status": "acik",          # acik | suruyor | tamamlandi | iptal
            "created_at": time.time(),
        }
        p.setdefault("tasks", []).append(task)
        self._save(data)
        return task

    def list_tasks(self, project_id: str) -> list[dict[str, Any]]:
        p = self.get(project_id)
        return list(p.get("tasks", [])) if p else []

    def set_task_status(self, project_id: str, task_id: str,
                        status: str) -> bool:
        if status not in ("acik", "suruyor", "tamamlandi", "iptal"):
            return False
        data = self._load()
        p = data["projects"].get(project_id)
        if not p:
            return False
        for t in p.get("tasks", []):
            if t["id"] == task_id:
                t["status"] = status
                self._save(data)
                return True
        return False

    def remove_task(self, project_id: str, task_id: str) -> bool:
        data = self._load()
        p = data["projects"].get(project_id)
        if not p:
            return False
        tasks = p.get("tasks", [])
        new = [t for t in tasks if t["id"] != task_id]
        if len(new) == len(tasks):
            return False
        p["tasks"] = new
        self._save(data)
        return True
