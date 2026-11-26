"""Veri dizini şema migrasyonu motoru (Faz Q / Q7).

`data/` içindeki dosya biçimi değişiklikleri sürümlenmiş adımlarla uygulanır.
Adımlar **idempotent** ve **yıkıcı olmayan**dır: yalnızca eksik dosyaları
güvenli varsayılanlarla oluşturur, var olan kullanıcı verisine dokunmaz.
Her adımdan önce `backup_fn` çağrılır (admin yedekleme entegrasyonu).

Kullanım::

    from jarviscore.core.migrations import Migrator, migrate
    result = Migrator(DATA).migrate()     # başlatmada; hata fırlatır
    result = migrate(DATA)                # toleranslı sarmalayıcı, hata fırlatmaz
    compat = Migrator(DATA).check_compatible()  # downgrade koruması

Not: ``SCHEMA_VERSION`` taban şema sürümüdür (1); tanımlı adımların ulaştığı
güncel hedef ``LATEST_VERSION`` (2). Uyumluluk kontrolü varsayılan olarak
``LATEST_VERSION``'ı kullanır.
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Callable
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[3]
DATA = ROOT / "data"

SCHEMA_VERSION = 1          # taban şema sürümü (geriye uyumlu)
VERSION_NAME = "schema_version"
VERSION_FILE = DATA / VERSION_NAME
SETTINGS_NAME = "settings.json"

# Yedek alındıktan sonra uygulanan, sıralı (hedef_sürüm, adım) çiftleri.
MIGRATION_STEPS: list[tuple[int, Callable[[Path], None]]] = []
STEPS = MIGRATION_STEPS   # kısa takma ad
LATEST_VERSION = SCHEMA_VERSION


def _write_text(path: Path, text: str) -> None:
    """Küçük, atomik metin yazımı (yarım dosya bırakmaz)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def _step_marker(root: Path) -> None:
    """v1 — eksikse schema_version işaretçisini oluştur."""
    marker = root / VERSION_NAME
    if not marker.exists():
        _write_text(marker, "1\n")


def _step_settings_note(root: Path) -> None:
    """v2 — settings.json'a migrations notu ekle (varsa hiç dokunma)."""
    path = root / SETTINGS_NAME
    if not path.exists():
        # Eksik ayar dosyası güvenli bir varsayılanla oluşturulur.
        _write_text(path, json.dumps(
            {"migrations": {"schema_version": 2,
                            "note": "Otomatik şema notu; düzenleyebilirsiniz."}},
            ensure_ascii=False, indent=2) + "\n")
        return
    try:
        current = json.loads(path.read_text(encoding="utf-8") or "{}")
    except (OSError, ValueError):
        return   # bozuk/kullanıcı dosyası — asla üzerine yazılmaz
    if not isinstance(current, dict) or "migrations" in current:
        return   # kullanıcı anahtarı veya önceki not korunur
    current["migrations"] = {
        "schema_version": 2,
        "note": "Otomatik şema notu; düzenleyebilirsiniz.",
    }
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(current, ensure_ascii=False, indent=2) + "\n",
                   encoding="utf-8")
    tmp.replace(path)


MIGRATION_STEPS.extend([
    (1, _step_marker),
    (2, _step_settings_note),
])
LATEST_VERSION = max(v for v, _ in MIGRATION_STEPS)


class MigrationError(RuntimeError):
    """Migrasyon adımı veya yedeği başarısız olduğunda fırlatılır."""


def zip_backup(root: Path, version: int | None = None) -> str:
    """Yerleşik yedekleyici — data/backups/pre-migrate-*.zip üretir.

    `backup_fn` olarak geçilebilir; `version` argümanı yok sayılır.
    Yedeklerin kendisi arşive alınmaz.
    """
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    backups = root / "backups"
    backups.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    suffix = f"-v{version}" if version is not None else ""
    path = backups / f"pre-migrate{suffix}-{stamp}.zip"
    with ZipFile(path, "w", ZIP_DEFLATED) as zf:
        for item in sorted(root.rglob("*")):
            if not item.is_file() or backups in item.parents:
                continue
            zf.write(item, item.relative_to(root))
    return str(path)


class Migrator:
    """Veri dizinini sürüm sürüm ileri taşır.

    Args:
        root: veri dizini (testlerde tmp_path).
        backup_fn: ``(root, target_version) -> path|None`` çağrılabilir;
                   her adımdan önce çalıştırılır.
    """

    def __init__(self, root: Path | str | None = None,
                 backup_fn: Callable[[Path, int], object] | None = None) -> None:
        self.root = Path(root) if root is not None else DATA
        self.version_file = self.root / VERSION_NAME
        self.backup_fn = backup_fn

    def current(self) -> int:
        """Geçerli şema sürümü; dosya yoksa/bozuksa 0."""
        try:
            value = int(self.version_file.read_text(
                encoding="utf-8").strip().splitlines()[0].strip())
        except (OSError, ValueError, IndexError):
            return 0
        return value if value >= 0 else 0

    def check_compatible(self, required: int | None = None) -> dict:
        """Downgrade koruması — veri şeması uygulamadan yeni mi?

        ``current > required`` ise ``ok=False`` ve açıklayıcı ``reason``.
        """
        need = LATEST_VERSION if required is None else int(required)
        current = self.current()
        ok = current <= need
        return {
            "ok": ok,
            "current": current,
            "required": need,
            "reason": ("" if ok else
                       f"Veri şeması v{current}, uygulamanın desteklediği "
                       f"v{need}'den yeni — downgrade engellendi."),
        }

    def migrate(self) -> dict:
        """Bekleyen adımları uygular; adım başına yedek alır.

        ``backup`` alanı migrasyon öncesi alınan ilk yedeğin yoludur.
        Adım hata fırlatırsa sürüm dosyası yükseltilmez ve hata
        ``MigrationError`` olarak iletilir.
        """
        self.root.mkdir(parents=True, exist_ok=True)
        start = self.current()
        applied: list[dict] = []
        backup: str | None = None
        for target, step in MIGRATION_STEPS:
            if target <= start:
                continue
            if self.backup_fn is not None:
                try:
                    result = self.backup_fn(self.root, target)
                except Exception as exc:
                    raise MigrationError(
                        f"v{target} öncesi yedek alınamadı: {exc}") from exc
                if result is not None and backup is None:
                    backup = str(result)   # ilk (migrasyon öncesi) yedek
            try:
                step(self.root)
            except Exception as exc:
                raise MigrationError(
                    f"Migrasyon adımı v{target} ({step.__name__}) başarısız: "
                    f"{exc}") from exc
            _write_text(self.version_file, f"{target}\n")
            applied.append({"version": target, "step": step.__name__})
        return {"from": start, "to": self.current(),
                "steps": applied, "backup": backup}


def migrate(root: Path | str | None = None,
            backup_fn: Callable[[Path, int], object] | None = None) -> dict:
    """Başlatma için toleranslı sarmalayıcı — veri dizini yoksa oluşturur,
    hata fırlatmaz; ``error`` alanıyla döner.
    """
    base = Path(root) if root is not None else DATA
    try:
        return Migrator(base, backup_fn=backup_fn).migrate()
    except Exception as exc:
        start = Migrator(base).current()
        return {"from": start, "to": start, "steps": [], "backup": None,
                "error": str(exc)}
