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

import re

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
        ActionType.SOCIAL_POST,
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
    ActionType.SOCIAL_POST,
    ActionType.SYSTEM_CHANGE, ActionType.INSTALL, ActionType.DOWNLOAD,
    ActionType.DELETE_LOCAL,
})

# Red-line: SYSTEM/PLATFORM_CORE konumlarında onayla bile asla
# yapılamayacak yazma/silme/kurulum eylemleri. Onay mekanizması yok —
# mod ne olursa olsun (serbest dahil) mutlak ret (MARJIO red_lines fikri).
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

# Komut-içeriği tehlike desenleri — yol/konum sınıfı komutu
# risklendiremediği için RUN_COMMAND'da ayrıca denetlenir.
# Her desen: (regex, risk, kural_adı). Eşleşen komut en az "onay"
# seviyesine çıkar; KRİTİK desenler her modda onay ister.
_DANGER_PATTERNS: tuple[tuple[re.Pattern, RiskLevel, str], ...] = tuple(
    (re.compile(p, re.IGNORECASE), r, n) for p, r, n in [
        # Mutlak yıkıcı — disk/bölüm/önyükleme hasarı
        (r"\bformat\b[^\n]*\b[a-z]:", RiskLevel.CRITICAL, "danger:format"),
        (r"\bdiskpart\b", RiskLevel.CRITICAL, "danger:diskpart"),
        (r"\bbcdedit\b", RiskLevel.CRITICAL, "danger:bcdedit"),
        (r"\bbootrec\b", RiskLevel.CRITICAL, "danger:bootrec"),
        # Sistem kapatma/yeniden başlatma
        (r"\bshutdown\b", RiskLevel.CRITICAL, "danger:shutdown"),
        (r"\brestart-computer\b", RiskLevel.CRITICAL,
         "danger:restart-computer"),
        (r"\bstop-computer\b", RiskLevel.CRITICAL, "danger:stop-computer"),
        # Kayıt defteri / kullanıcı-hesap yönetimi
        (r"\breg\s+(delete|add|import)\b", RiskLevel.HIGH,
         "danger:reg-write"),
        (r"\bnet\s+(user|localgroup|share|stop|start)\b", RiskLevel.HIGH,
         "danger:net-mgmt"),
        (r"\bnetsh\b", RiskLevel.HIGH, "danger:netsh"),
        (r"\bsc\s+(delete|create|config|stop|start)\b", RiskLevel.HIGH,
         "danger:sc-mgmt"),
        # Yetki yükseltme / servis kaçamağı
        (r"\b(runas|sudo|gsudo| Start-Process\b[^\n]*-Verb\s+RunAs)",
         RiskLevel.CRITICAL, "danger:elevate"),
        (r"psexec", RiskLevel.CRITICAL, "danger:psexec"),
        # Gizli/obfuske komutlar
        (r"powershell[^\n]*-enc\b|powershell[^\n]*-encodedcommand",
         RiskLevel.HIGH, "danger:ps-encoded"),
        (r"powershell[^\n]*-w?hidden|pwsh[^\n]*-w?hidden",
         RiskLevel.HIGH, "danger:ps-hidden"),
        (r"certutil[^\n]*-(urlcache|decode)", RiskLevel.HIGH,
         "danger:certutil"),
        (r"bitsadmin[^\n]*/transfer", RiskLevel.HIGH, "danger:bitsadmin"),
        # Zararlı/kalıcı mekanizmalar
        (r"\b(regsvr32|rundll32|mshta|wscript|cscript)\b[^\n]*http",
         RiskLevel.CRITICAL, "danger:script-http"),
        (r"\bschtasks\b[^\n]*/create", RiskLevel.HIGH,
         "danger:schtasks-create"),
        # Sistem dosyası/servis tahribatı
        (r"\b(takeown|icacls)\b[^\n]*[\\/](windows|system32)",
         RiskLevel.HIGH, "danger:acl-system"),
        (r"\b(del|erase|rmdir|rd)\b[^\n]*[\\/](windows|program files|"
         r"programdata)", RiskLevel.CRITICAL, "danger:del-system"),
        (r"\brm\s+-[rf]+\s+[/~]", RiskLevel.CRITICAL, "danger:rm-root"),
        # Ağ/interception
        (r"\b(netsh\s+interface|route\s+(add|delete)|arp\s+-d)",
         RiskLevel.HIGH, "danger:net-config"),
        (r"\b(setx|set|reg\s+add)\b[^\n]*\b(path|pathext)\b",
         RiskLevel.HIGH, "danger:env-path"),
        # B3 — uzaktan kod çalıştırma / yıkıcı git / gizli kabuk kaçamağı
        (r"(curl|wget|iwr|invoke-webrequest)[^\n]*\|\s*"
         r"(bash|sh|python|python3|pwsh|powershell|iex)",
         RiskLevel.CRITICAL, "danger:remote-script"),
        (r"\b(iex|invoke-expression)\b", RiskLevel.HIGH,
         "danger:invoke-expression"),
        (r"\bgit\s+(push[^\n]*--force|reset\s+--hard|clean\s+-[a-z]*f)",
         RiskLevel.HIGH, "danger:git-destructive"),
        (r"\b(taskkill[^\n]*/f|stop-process[^\n]*-force)\b",
         RiskLevel.HIGH, "danger:force-kill"),
        (r"\bset-executionpolicy\b", RiskLevel.HIGH,
         "danger:execution-policy"),
        (r"\b(del|erase)[^\n]*/[fsq]", RiskLevel.HIGH,
         "danger:force-delete"),
        (r"\brmdir\b[^\n]*/s", RiskLevel.HIGH, "danger:recursive-delete"),
        (r"\bvssadmin\b[^\n]*delete[^\n]*shadows", RiskLevel.CRITICAL,
         "danger:shadow-delete"),
        # python_exec her durumda onay ister — kullanıcı override'ı
        # (require_approval_run_command=False) bu deseni asla aşamaz.
        (r"^python_exec:", RiskLevel.HIGH, "danger:python-exec"),
    ])


def _danger_level(command: str | None) -> tuple[RiskLevel, str] | None:
    """RUN_COMMAND metninde tehlikeli desen ara → (risk, kural) veya None."""
    if not command:
        return None
    for pat, risk, name in _DANGER_PATTERNS:
        if pat.search(command):
            return risk, name
    return None


# Hassas dosya adları — READ_LOCAL'de onay ister. Sır deposu
# dosyaları (.env, anahtarlar, kimlik dosyaları) prompt-injection
# ile sessizce okunup modele/journal'a sızmasın. Onay kullanıcı
# override'ıyla KAPATILAMAZ (aşağıda sensitive_hit ile korunur).
_SENSITIVE_READ_RE = re.compile(
    r"(?:^|[\\/])"
    r"(?:\.env(?:\.[\w.-]+)?|"           # .env, .env.local, .env.production
    r"[^\\/]*\.(?:pem|key|pfx|p12|ppk|kdbx|keystore|jks)|"
    r"id_(?:rsa|dsa|ecdsa|ed25519)(?!\.pub)|"
    r"connections\.json|"
    r"ntuser(?:\.dat|\.log))$",
    re.IGNORECASE)


def _sensitive_read(path: str | None) -> bool:
    if not path:
        return False
    return bool(_SENSITIVE_READ_RE.search(str(path).replace("/", "\\")))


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
    ActionType.SOCIAL_POST: RiskLevel.HIGH,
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

        # 2c) Komut-içeriği tehlike taraması — RUN_COMMAND'da yol
        # bağlamı olmayan yıkıcı komutlar (shutdown, reg delete,
        # format, net user...) burada yakalanır. Eşleşme → en az
        # onay; KRİTİK desen YASAK modunda da onaya düşer (yasak
        # modu zaten RUN_COMMAND'u toptan reddediyor).
        danger_hit = None
        if action.type == ActionType.RUN_COMMAND:
            danger_hit = _danger_level(action.command)
            if danger_hit:
                drisk, drank = danger_hit
                risk = _max_risk(risk, drisk)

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

        # 5b) Tehlikeli komut deseni — risk yükseltildi; onay HER
        # modda zorunlu (kullanıcı override'ı bile aşamaz: bu açık
        # onay mekanizması içindir, risk yükseltmesi değil).
        if danger_hit:
            approval = True
            # Kural adları zaten "danger:" önekli — çift önek üretme.
            loc_rule_name = loc_rule_name or (
                drank if drank.startswith("danger:") else f"danger:{drank}")

        # 5c) Kullanıcı ayarı geçersiz kılması — yalnızca onay bayrağı;
        # mod yasağı (adım 3), finans (adım 0) ve tehlike (5b) üstte,
        # etkilenmez.
        ov = self._approval_overrides.get(action.type)
        if ov is not None and ov != approval and not danger_hit:
            approval = ov
            loc_rule_name = (loc_rule_name
                             or f"user-override:{action.type.value}")

        # 5d) Hassas dosya okuma — sır adayları her zaman onay ister.
        # 5c'den SONRA çalışır: kullanıcı override'ı bunu kapatamaz.
        if action.type == ActionType.READ_LOCAL and _sensitive_read(
                action.path):
            approval = True
            loc_rule_name = loc_rule_name or "sensitive-read"

        # 6) Karar
        meta = {"location_rule": loc_rule_name} if loc_rule_name else {}
        rule_name = loc_rule_name or f"mode-allow:{mode.value}"
        reason = "İzin verildi."
        if approval:
            reason = "Bu eylem açık kullanıcı onayı gerektiriyor."
        return self._decide(action, mode, loc, rule_name, risk, approval,
                            reason, meta)
