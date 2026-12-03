"""Orkestratör facade — Faz C4 bölünmesi.

Gerçek sorumluluklar ayrı modüllerde:
- `orc_rules.py`  — `rule_intent` + ~40 sıralı regex kuralı ve
  path/hatırlatma/model-adı yardımcıları (deterministik niyet).
- `orc_agent.py`  — `run_agent` çok turlu ajan döngüsü + model
  retry/devam/overflow dayanıklılık katmanı.
- `orc_parse.py`  — model ```tool``` blok ayrıştırma (C3'ten beri).
- `orc_claims.py` — iddia doğrulama (verify_claims, devam_note).
- `prompts.py`    — TOOL_CONTRACT (model'e öğretilen araç şeması).

Bu dosya geriye dönük uyumluluk için tüm sembolleri yeniden dışa
aktarır — mevcut `from marjio.core.orchestrator import X` çağrıları
bozulmaz.
"""
from __future__ import annotations

from .prompts import TOOL_CONTRACT  # noqa: F401
from .orc_claims import (  # noqa: F401
    _ABS_PATH_RE, _BACKTICK_RE, _CLAIM_RE, _CREATE_CLAIM_RE,
    _EFFECT_TOOL_HINTS, _FOLD, _NUM_CLAIM_RE, _PATHISH_RE,
    _PENDING_CLAIM_RE, _candidate_paths, _effected, _fold,
    _num_variants, _numeric_claim_warnings, devam_note,
    verify_claims)
from .orc_parse import (  # noqa: F401
    _INJECTION_RULE, _TOOL_BLOCK_RE, _TOOL_FENCE_RE, _TOOL_JSON_RE,
    _TOOL_OPEN_RE, _loads_tool_json, model_messages,
    parse_model_tool_call, parse_model_tool_calls, strip_tool_blocks)
from .orc_rules import (  # noqa: F401
    _AGENT_MARK_RE, _DIR_STOP, _FILE_EXT_RE, _MODELISH_TOKENS,
    _PATH_RE, _REM_WEEKDAYS, _SCHED_TIME_RE, _SYS_INSTALL_ALIASES,
    _SYS_INSTALL_ALIAS_RE, _dir_chain, _dir_names, _dir_targets,
    _find_path, _model_name_ok, _reminder_rule, _reminder_text,
    _system_install_rule, normalize_path, rule_intent)
from .orc_agent import (  # noqa: F401
    MAX_TOOL_ROUNDS, _CONTINUATION_LIMIT, _FAKE_TOOL_RE,
    _LENGTH_FINISHES, _MODEL_RETRIES, _TOOL_FEED_LIMIT,
    _TRANSIENT_ERR_RE, _OVERFLOW_ERR_RE, _UNTRUSTED_CLOSE,
    _UNTRUSTED_OPEN, _call_model, _feed_text, _is_overflow_error,
    _is_transient_error, _looks_like_fake_tool_output,
    _norm_model_result, _tool_feed, compress_agent_messages,
    microcompact_tool_calls, microcompact_tool_results, run_agent)
