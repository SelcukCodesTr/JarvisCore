"""Artifact (eser) araçları — ToolLayer mixin.

Modelin sohbet içinde kalıcı eser üretmesi/güncellemesi için
`create_artifact`/`update_artifact`/`list_artifacts`/`get_artifact`.
Veri `data/artifacts/` altında yaşar; WRITE_LOCAL/READ_LOCAL
kapısından geçer (onay desenleri öğrenen otonomiye de girer).
"""
from __future__ import annotations

from typing import Any

from marjio.policy.model import Action, ActionType

from .tools_base import MAX_OUTPUT, ToolResult


class ToolsArtifactsMixin:
    def artifact_create(self, title: str = "eser", kind: str = "markdown",
                        content: str = "", conversation_id: str = "",
                        project_id: str = "", note: str = "",
                        *, approved: bool = False) -> ToolResult:
        from marjio.core import artifacts  # noqa: PLC0415
        action = Action(type=ActionType.WRITE_LOCAL,
                        path=str(artifacts.ROOT), approved=approved)
        d, early = self._gate(action)
        if early:
            return early
        res = artifacts.create(
            title, kind, content,
            conversation_id=conversation_id, project_id=project_id,
            note=note)
        if res.get("ok"):
            self.journal.append(
                "artifacts", f"Eser oluşturuldu: {title}",
                data={"id": res["id"], "kind": kind})
        return ToolResult(bool(res.get("ok")), "artifact_create",
                          d.to_dict(), res)

    def artifact_update(self, artifact_id: str = "",
                        content: str | None = None,
                        title: str | None = None, note: str = "",
                        *, approved: bool = False) -> ToolResult:
        from marjio.core import artifacts  # noqa: PLC0415
        action = Action(type=ActionType.WRITE_LOCAL,
                        path=str(artifacts.ROOT), approved=approved)
        d, early = self._gate(action)
        if early:
            return early
        res = artifacts.update(artifact_id or "", content=content,
                               title=title, note=note)
        return ToolResult(bool(res.get("ok")), "artifact_update",
                          d.to_dict(), res)

    def artifact_list(self, conversation_id: str = "",
                      *, approved: bool = False) -> ToolResult:
        from marjio.core import artifacts  # noqa: PLC0415
        action = Action(type=ActionType.READ_LOCAL,
                        path=str(artifacts.ROOT), approved=approved)
        d, early = self._gate(action)
        if early:
            return early
        items = artifacts.listing(conversation_id=conversation_id or "")
        return ToolResult(True, "artifact_list", d.to_dict(),
                          {"artifacts": items, "count": len(items)})

    def artifact_get(self, artifact_id: str = "",
                     *, approved: bool = False) -> ToolResult:
        from marjio.core import artifacts  # noqa: PLC0415
        action = Action(type=ActionType.READ_LOCAL,
                        path=str(artifacts.ROOT), approved=approved)
        d, early = self._gate(action)
        if early:
            return early
        a = artifacts.get(artifact_id or "")
        if a is None:
            return ToolResult(False, "artifact_get", d.to_dict(),
                              {"error": "eser bulunamadı"})
        # Çıktı sınırı — devasa eserler tool çıktısını şişirmez
        content = str(a.get("content") or "")
        a["content"] = content[:MAX_OUTPUT]
        a["content_truncated"] = len(content) > len(a["content"])
        return ToolResult(True, "artifact_get", d.to_dict(),
                          {"artifact": a})
