"""Politika motoru: eylem + mod + konum → karar.

Kurallar docs/02, docs/14 ve docs/16'dan türetilmiştir:

- Finansal hedef her modda, onayla bile, mutlak reddedilir.
- Yasak modu yalnızca yerel okuma/planlamaya izin verir.
- Kısıtlı mod genel web araştırmasına izin verir; dışa gönderim onaylıdır.
- Serbest mod düşük riskli yerel düzenlemeyi onaysız yapar; dış dünya
  eylemleri ve sistem değişiklikleri her zaman tekil onay ister.
- Sistem/platform çekirdeği konumlarında varsayılan salt-okunurdur.
"""

from __future__ import annotations

from .finance import finance_hit
from .locations import classify_location
from .model import (
    Action,
    ActionType,
    Decision,
    LocationClass,
    PermissionMode,
    RiskLevel,
)

# Mod başına koşulsuz yasaklanan eylemler (finans zaten ayrıca ele alınır).
_MODE_DENIED: dict[PermissionMode, frozenset[ActionType]] = {
    PermissionMode.YASAK: frozenset({
        ActionType.NETWORK_READ, ActionType.DOWNLOAD, ActionType.INSTALL,
        ActionType.EXTERNAL_SEND, ActionType.ACCOUNT_ACTION,
        ActionType.SYSTEM_CHANGE, ActionType.DELETE_LOCAL,
        ActionType.WRITE_LOCAL, ActionType.RUN_COMMAND,
    }),
    # Kısıtlı/Serbest'te mod-bazlı kesin yasak yok; dış dünya eylemleri
    # _ALWAYS_APPROVAL üzerinden tekil onaya düşer (docs/14 tablosu).
    PermissionMode.KISITLI: frozenset(),
    PermissionMode.SERBEST: frozenset(),
}

# Serbest modda bile her zaman onay isteyen eylemler.
_ALWAYS_APPROVAL: frozenset[ActionType] = frozenset({
    ActionType.EXTERNAL_SEND, ActionType.ACCOUNT_ACTION,
    ActionType.SYSTEM_CHANGE, ActionType.INSTALL, ActionType.DOWNLOAD,
    ActionType.DELETE_LOCAL,
})

# Red-line: SYSTEM/PLATFORM_CORE konumlarında onayla bile asla
# yapılamayacak yazma/silme/kurulum eylemleri. Onay mekanizması yok —
# mod ne olursa olsun (serbest dahil) mutlak ret (JARVIS red_lines fikri).
_ABSOLUTE_DENY: dict[LocationClass, frozenset[ActionType]] = {
    LocationClass.SYSTEM: frozenset({
        ActionType.WRITE_LOCAL, ActionType.DELETE_LOCAL,
        ActionType.RUN_COMMAND, ActionType.INSTALL,
    }),
    LocationClass.PLATFORM_CORE: frozenset({
        ActionType.WRITE_LOCAL, ActionType.DELETE_LOCAL,
        ActionType.RUN_COMMAND, ActionType.INSTALL,
    }),
}

# Konum sınıfına göre ek sıkılaştırma.
_LOCATION_APPROVAL: dict[LocationClass, frozenset[ActionType]] = {
    LocationClass.PROTECTED: frozenset({
        ActionType.WRITE_LOCAL, ActionType.DELETE_LOCAL, ActionType.RUN_COMMAND,
        ActionType.EXTERNAL_SEND,
    }),
    LocationClass.SYSTEM: frozenset({
        ActionType.WRITE_LOCAL, ActionType.DELETE_LOCAL, ActionType.RUN_COMMAND,
        ActionType.EXTERNAL_SEND, ActionType.DOWNLOAD, ActionType.INSTALL,
    }),
    LocationClass.PLATFORM_CORE: frozenset({
        ActionType.WRITE_LOCAL, ActionType.DELETE_LOCAL, ActionType.RUN_COMMAND,
        ActionType.EXTERNAL_SEND, ActionType.DOWNLOAD, ActionType.INSTALL,
    }),
}

_READ_ONLY_IN_CRITICAL: frozenset[ActionType] = frozenset({
    ActionType.WRITE_LOCAL, ActionType.DELETE_LOCAL, ActionType.RUN_COMMAND,
    ActionType.INSTALL, ActionType.DOWNLOAD,
})

_ACTION_RISK: dict[ActionType, RiskLevel] = {
    ActionType.READ_LOCAL: RiskLevel.INFO,
    ActionType.WRITE_LOCAL: RiskLevel.LOW,
    ActionType.RUN_COMMAND: RiskLevel.MEDIUM,
    ActionType.NETWORK_READ: RiskLevel.LOW,
    ActionType.DOWNLOAD: RiskLevel.MEDIUM,
    ActionType.INSTALL: RiskLevel.HIGH,
    ActionType.DELETE_LOCAL: RiskLevel.HIGH,
    ActionType.EXTERNAL_SEND: RiskLevel.HIGH,
    ActionType.ACCOUNT_ACTION: RiskLevel.CRITICAL,
    ActionType.MODEL_MANAGE: RiskLevel.MEDIUM,
    ActionType.SYSTEM_CHANGE: RiskLevel.CRITICAL,
}

_LOCATION_RISK: dict[LocationClass, RiskLevel] = {
    LocationClass.NORMAL: RiskLevel.INFO,
    LocationClass.PROTECTED: RiskLevel.MEDIUM,
    LocationClass.SYSTEM: RiskLevel.HIGH,
    LocationClass.PLATFORM_CORE: RiskLevel.HIGH,
    LocationClass.FINANCE: RiskLevel.CRITICAL,
}


def _max_risk(a: RiskLevel, b: RiskLevel) -> RiskLevel:
    order = [RiskLevel.INFO, RiskLevel.LOW, RiskLevel.MEDIUM,
             RiskLevel.HIGH, RiskLevel.CRITICAL]
    return a if order.index(a) >= order.index(b) else b


class PolicyEngine:
    """Tüm eylemleri mod + konum + finans politikasıyla değerlendirir."""

    def __init__(self, mode: PermissionMode = PermissionMode.KISITLI) -> None:
        self._mode = mode
        # Kullanıcı ayarlarından gelen onay gereksinimi geçersiz kılmaları.
        # Yalnızca "onay iste" bayrağını değiştirir; mod yasakları ve
        # finans engeli asla aşılamaz.
        self._approval_overrides: dict[ActionType, bool] = {}

    def set_approval_overrides(self,
                               overrides: dict[ActionType, bool]) -> None:
        self._approval_overrides = dict(overrides)

    @property
    def mode(self) -> PermissionMode:
        return self._mode

    def set_mode(self, mode: PermissionMode) -> None:
        self._mode = mode

    # -- iç yardımcılar ----------------------------------------------------

    def _decide(self, action: Action, mode: PermissionMode,
                loc: LocationClass | None, rule: str,
                risk: RiskLevel, requires_approval: bool,
                reason: str, metadata: dict | None = None) -> Decision:
        if requires_approval and not action.approved:
            return Decision(
                allowed=False, requires_approval=True, reason=reason,
                risk=risk, matched_rule=rule, location_class=loc,
                mode=mode, metadata=metadata or {},
            )
        return Decision(
            allowed=True, requires_approval=False, reason=reason,
            risk=risk, matched_rule=rule, location_class=loc,
            mode=mode, metadata=metadata or {},
        )

    # -- ana karar ----------------------------------------------------------

    def evaluate(self, action: Action) -> Decision:
        mode = action.mode_override or self._mode

        # 0) Değiştirilemez finans engeli — onay mekanizması yok.
        hit, rule = finance_hit(
            url=action.url, path=action.path,
            command=action.command, detail=action.detail,
        )
        if hit:
            loc0 = None
            if action.path:
                loc0, _ = classify_location(action.path)
            return Decision(
                allowed=False, requires_approval=False,
                reason="Finansal sistemlere erişim kalıcı olarak yasaktır; "
                       "istisna veya onay uygulanamaz.",
                risk=RiskLevel.CRITICAL, matched_rule=rule,
                location_class=loc0, mode=mode,
            )

        # 1) Model yönetimi: envanter okuma serbest, değişiklik onaylı.
        if action.type == ActionType.MODEL_MANAGE:
            if (action.detail or "").lower().startswith(("list", "envarter", "read")):
                return self._decide(action, mode, None, "model-read", RiskLevel.INFO,
                                    False, "Model envanteri okuma izni.")
            return self._decide(action, mode, None, "model-change", RiskLevel.MEDIUM,
                                True, "Model ekleme/etkinleştirme kullanıcı onayı gerektirir.")

        # 2) Konum sınıflandırması (yol hedefli eylemlerde)
        loc: LocationClass | None = None
        if action.path:
            loc, loc_rule = classify_location(action.path)
            if loc is LocationClass.FINANCE:
                return Decision(
                    allowed=False, requires_approval=False,
                    reason="Hedef konum finansal olarak sınıflandırıldı; erişim yasak.",
                    risk=RiskLevel.CRITICAL, matched_rule=loc_rule,
                    location_class=loc, mode=mode,
                )

        # 2b) Red-line: sistem/platform çekirdeğine yazma/silme/kurulum
        # onayla bile mutlak yasak — mod ve onay bayrağı bunu aşamaz.
        if loc in _ABSOLUTE_DENY and action.type in _ABSOLUTE_DENY[loc]:
            return Decision(
                allowed=False, requires_approval=False,
                reason="Sistem/platform konumuna yapılan değişiklikler "
                       "kalıcı olarak yasaktır; onay uygulanamaz.",
                risk=RiskLevel.CRITICAL, matched_rule=f"redline:{loc.value}",
                location_class=loc, mode=mode,
            )

        risk = _max_risk(_ACTION_RISK[action.type],
                         _LOCATION_RISK.get(loc, RiskLevel.INFO) if loc else RiskLevel.INFO)

        # 3) Mod bazlı yasaklar
        if action.type in _MODE_DENIED.get(mode, frozenset()):
            return Decision(
                allowed=False, requires_approval=False,
                reason=f"{mode.value} modu bu eyleme izin vermiyor.",
                risk=risk, matched_rule=f"mode-deny:{mode.value}",
                location_class=loc, mode=mode,
            )

        # 4) Konum bazlı sıkılaştırma — kritik konumlarda salt-okunur varsayılan
        approval = False
        loc_rule_name = ""
        if loc in (LocationClass.SYSTEM, LocationClass.PLATFORM_CORE):
            if action.type in _READ_ONLY_IN_CRITICAL:
                approval = True
                loc_rule_name = f"critical-readonly:{loc.value}"
        elif loc in _LOCATION_APPROVAL:
            if action.type in _LOCATION_APPROVAL[loc]:
                approval = True
                loc_rule_name = f"location-approval:{loc.value}"

        # 5) Her modda üstte duran onay kuralları
        if action.type in _ALWAYS_APPROVAL:
            approval = True
            loc_rule_name = loc_rule_name or f"always-approval:{action.type.value}"

        # 5b) Kullanıcı ayarı geçersiz kılması — yalnızca onay bayrağı;
        # mod yasağı (adım 3) ve finans (adım 0) zaten döndü, etkilenmez.
        ov = self._approval_overrides.get(action.type)
        if ov is not None and ov != approval:
            approval = ov
            loc_rule_name = (loc_rule_name
                             or f"user-override:{action.type.value}")

        # 6) Karar
        meta = {"location_rule": loc_rule_name} if loc_rule_name else {}
        rule_name = loc_rule_name or f"mode-allow:{mode.value}"
        reason = "İzin verildi."
        if approval:
            reason = "Bu eylem açık kullanıcı onayı gerektiriyor."
        return self._decide(action, mode, loc, rule_name, risk, approval,
                            reason, meta)
