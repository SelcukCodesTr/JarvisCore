"""Politika modeli: eylemler, izin modları, konum sınıfları ve kararlar."""

from __future__ import annotations

import enum
from dataclasses import dataclass, field
from typing import Any


class PermissionMode(str, enum.Enum):
    """Sohbetten değiştirilen çalışma modu (docs/14)."""

    YASAK = "yasak"          # Yerel planlama ve okuma; internet/dış dünya yasak
    KISITLI = "kisitli"      # Genel web araştırması + yerel taslak; dışa gönderim onaylı
    SERBEST = "serbest"      # Görev kapsamı araştırma + düşük riskli düzenleme


class ActionType(str, enum.Enum):
    """Değerlendirilen eylem türleri."""

    READ_LOCAL = "read_local"                # Yerel dosya/klasör okuma
    WRITE_LOCAL = "write_local"              # Proje dosyası yazma/değiştirme
    DELETE_LOCAL = "delete_local"            # Dosya/klasör silme
    RUN_COMMAND = "run_command"              # Terminal/komut çalıştırma
    NETWORK_READ = "network_read"            # Genel web/doküman okuma (araştırma)
    DOWNLOAD = "download"                    # Paket/kod indirme
    INSTALL = "install"                      # Program/paket kurulumu
    EXTERNAL_SEND = "external_send"          # E-posta, paylaşım, dışa veri gönderme
    ACCOUNT_ACTION = "account_action"        # Hesap açma/form doldurma/sosyal medya
    SOCIAL_POST = "social_post"              # Sosyal medyada herkese açık post
    MODEL_MANAGE = "model_manage"            # Model envanteri/etkinleştirme
    SYSTEM_CHANGE = "system_change"          # Windows/OS ayarı değiştirme


class LocationClass(str, enum.Enum):
    """Çalışma konumu güven sınıfı (docs/16)."""

    NORMAL = "normal"                # Kullanıcının seçtiği proje klasörü
    PROTECTED = "korumali"           # Önemli kişisel proje/arşiv
    SYSTEM = "sistem"                # Windows/Program Files/sürücü alanları
    PLATFORM_CORE = "platform_cekirdek"  # Linux sistem dizinleri, servis, önyükleme
    FINANCE = "finans"               # Banka/ödeme/muhasebe/yatırım/kripto


class RiskLevel(str, enum.Enum):
    INFO = "bilgi"
    LOW = "dusuk"
    MEDIUM = "orta"
    HIGH = "yuksek"
    CRITICAL = "kritik"


@dataclass(frozen=True)
class Action:
    """Politika motorunun değerlendirdiği tek bir istek."""

    type: ActionType
    # Hedef: dosya yolu, URL/alan adı, komut metni vb. en az bir alan dolu olmalı.
    path: str | None = None
    url: str | None = None
    command: str | None = None
    detail: str = ""
    # Çağıranın önerdiği mod; None ise motor mevcut modu kullanır.
    mode_override: PermissionMode | None = None
    # Onay merkezinden geçen eylemler için True; motor onayı tekrar sormaz.
    approved: bool = False

    def describe(self) -> str:
        target = self.path or self.url or self.command or self.detail or "-"
        return f"{self.type.value} -> {target}"


@dataclass(frozen=True)
class Decision:
    """Politika kararının sonucu."""

    allowed: bool
    requires_approval: bool = False
    reason: str = ""
    risk: RiskLevel = RiskLevel.INFO
    matched_rule: str = ""
    location_class: LocationClass | None = None
    mode: PermissionMode | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "allowed": self.allowed,
            "requires_approval": self.requires_approval,
            "reason": self.reason,
            "risk": self.risk.value,
            "matched_rule": self.matched_rule,
            "location_class": self.location_class.value if self.location_class else None,
            "mode": self.mode.value if self.mode else None,
            "metadata": self.metadata,
        }
