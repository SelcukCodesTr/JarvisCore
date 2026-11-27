"""SQLite+FTS5 mesaj arşivi — conversations.json'un ölçeklenebilir hali.

Her sohbet mesajı hem ConversationStore'a (JSON, hızlı erişim) hem de
buraya (SQLite, tam metin arama) yazılır. Arama sorguları FTS5 ile
dakikalar içinde milyonlarca kayıtta bile hızlıdır.
"""

from __future__ import annotations

import sqlite3
import time
from pathlib import Path
from typing import Any

DATA = Path(__file__).resolve().parents[3] / "data"
DB_FILE = DATA / "messages.db"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id TEXT NOT NULL,
    project_id TEXT,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    ts REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_msg_conv ON messages(conversation_id, ts);
CREATE VIRTUAL TABLE IF NOT EXISTS messages_fts USING fts5(
    content, content='messages', content_rowid='id');
CREATE TABLE IF NOT EXISTS embeddings (
    msg_id INTEGER PRIMARY KEY,
    dim INTEGER NOT NULL,
    vec BLOB NOT NULL
);
"""


class MessageArchive:
    """Sohbet mesajlarının kalıcı, aranabilir arşivi."""

    def __init__(self, path: Path | str = DB_FILE) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.executescript(_SCHEMA)
        # FTS5 external-content tetikleyicileri
        self._conn.executescript("""
        CREATE TRIGGER IF NOT EXISTS msg_ai AFTER INSERT ON messages BEGIN
            INSERT INTO messages_fts(rowid, content) VALUES (new.id, new.content);
        END;
        CREATE TRIGGER IF NOT EXISTS msg_ad AFTER DELETE ON messages BEGIN
            INSERT INTO messages_fts(messages_fts, rowid, content)
            VALUES('delete', old.id, old.content);
        END;
        """)
        self._conn.commit()

    def add(self, conversation_id: str, role: str, content: str,
            *, project_id: str | None = None, ts: float | None = None) -> int:
        cur = self._conn.execute(
            "INSERT INTO messages (conversation_id, project_id, role,"
            " content, ts) VALUES (?,?,?,?,?)",
            (conversation_id, project_id, role, content,
             ts if ts is not None else time.time()))
        self._conn.commit()
        # Semantik indeksleme — embed servisi varsa arka planda çalışır
        try:
            from .embeddings import embedder
            embedder.enqueue(cur.lastrowid, content)
        except Exception:
            pass
        return cur.lastrowid

    # ---------- semantik arama (embedding) ----------

    @staticmethod
    def _pack(vec: list[float]) -> bytes:
        import array
        return array.array("f", vec).tobytes()

    @staticmethod
    def _unpack(blob: bytes) -> list[float]:
        import array
        a = array.array("f")
        a.frombytes(blob)
        return list(a)

    @staticmethod
    def _cosine(a: list[float], b: list[float]) -> float:
        dot = sum(x * y for x, y in zip(a, b))
        na = sum(x * x for x in a) ** 0.5
        nb = sum(x * x for x in b) ** 0.5
        return dot / (na * nb) if na and nb else 0.0

    def add_embedding(self, msg_id: int, vec: list[float]) -> None:
        self._conn.execute(
            "INSERT OR REPLACE INTO embeddings (msg_id, dim, vec)"
            " VALUES (?,?,?)",
            (msg_id, len(vec), self._pack(vec)))
        self._conn.commit()

    def pending_embeddings(self, limit: int = 20) -> list[tuple[int, str]]:
        """Henüz embed edilmemiş mesajlar (eski arşiv backfill'i)."""
        rows = self._conn.execute(
            "SELECT m.id, m.content FROM messages m"
            " LEFT JOIN embeddings e ON e.msg_id = m.id"
            " WHERE e.msg_id IS NULL ORDER BY m.id LIMIT ?",
            (limit,)).fetchall()
        return [(r["id"], r["content"]) for r in rows]

    def embedded_count(self) -> int:
        return self._conn.execute(
            "SELECT COUNT(*) c FROM embeddings").fetchone()["c"]

    def semantic_search(self, query_vec: list[float], *,
                        limit: int = 10,
                        conversation_id: str | None = None
                        ) -> list[dict[str, Any]]:
        """Kosinüs benzerliği ile en yakın mesajlar."""
        sql = ("SELECT m.id, m.conversation_id, m.project_id, m.role,"
               " m.content, m.ts, e.vec FROM messages m"
               " JOIN embeddings e ON e.msg_id = m.id")
        params: list[Any] = []
        if conversation_id:
            sql += " WHERE m.conversation_id = ?"
            params.append(conversation_id)
        rows = self._conn.execute(sql, params).fetchall()
        scored = [
            (self._cosine(query_vec, self._unpack(r["vec"])), r)
            for r in rows]
        scored.sort(key=lambda t: t[0], reverse=True)
        out = []
        for score, r in scored[:limit]:
            d = dict(r)
            d.pop("vec", None)
            d["score"] = round(score, 4)
            out.append(d)
        return out

    def search(self, query: str, *, limit: int = 20,
               conversation_id: str | None = None) -> list[dict[str, Any]]:
        """FTS5 tam metin araması — eski konuşmalarda konu bulma."""
        sql = ("SELECT m.id, m.conversation_id, m.project_id, m.role,"
               " m.content, m.ts FROM messages m"
               " JOIN messages_fts f ON f.rowid = m.id"
               " WHERE messages_fts MATCH ?")
        params: list[Any] = [query]
        if conversation_id:
            sql += " AND m.conversation_id = ?"
            params.append(conversation_id)
        sql += " ORDER BY m.ts DESC LIMIT ?"
        params.append(limit)
        try:
            rows = self._conn.execute(sql, params).fetchall()
        except sqlite3.OperationalError:
            # FTS5 sözdizimi hatası — LIKE'a düş
            like = f"%{query}%"
            rows = self._conn.execute(
                "SELECT id, conversation_id, project_id, role, content, ts"
                " FROM messages WHERE content LIKE ?"
                + (" AND conversation_id = ?" if conversation_id else "")
                + " ORDER BY ts DESC LIMIT ?",
                ([like, conversation_id, limit] if conversation_id
                 else [like, limit])).fetchall()
        return [dict(r) for r in rows]

    def history(self, conversation_id: str, *, limit: int = 50
                ) -> list[dict[str, Any]]:
        rows = self._conn.execute(
            "SELECT role, content, ts FROM messages"
            " WHERE conversation_id = ? ORDER BY ts DESC LIMIT ?",
            (conversation_id, limit)).fetchall()
        return [dict(r) for r in reversed(rows)]

    def count(self) -> int:
        return self._conn.execute(
            "SELECT COUNT(*) c FROM messages").fetchone()["c"]

    def vacuum(self) -> dict[str, Any]:
        """VACUUM + integrity_check — messages.db şişkinliğini toparlar.
        Uzun sürebilir; admin endpoint'i üzerinden çağrılır."""
        before = self.path.stat().st_size if self.path.exists() else 0
        self._conn.commit()
        self._conn.execute("VACUUM")
        ic = self._conn.execute("PRAGMA integrity_check").fetchone()[0]
        after = self.path.stat().st_size if self.path.exists() else 0
        return {"ok": ic == "ok", "integrity": ic,
                "size_before_mb": round(before / 1e6, 1),
                "size_after_mb": round(after / 1e6, 1),
                "messages": self.count()}

    def close(self) -> None:
        self._conn.close()


archive = MessageArchive()
