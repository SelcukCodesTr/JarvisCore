"""Sohbet route paketi — gerçek modül (C1: exec façade kaldırıldı)."""
from marjio.server import app as _srv  # noqa: F401
from ._impl import (  # noqa: F401
    router,
    DEBATE_ROLES, SLASH_COMMANDS, SwarmIn, TEAM_ROLES, TeamIn, _DEFAULT_CONV_ID, _HELP_TEXT, _REM_MUT_STRIP_RE, _RULES_CACHE, _WEEKDAY_ABBR, _WEEKDAY_TR, _chat_impl, _compress_history, _dispatch_intent, _escalation_candidates, _escalation_target, _est_tokens, _format_tool_result, _format_tool_result_raw, _hatirlat_command, _mcp_invoke, _mcp_missing, _mcp_text, _norm_special, _parse_subtasks, _persist_chat, _project_rules, _register_mcp_tools, _reminder_mutation, _reminder_when, _req_mode_token, _resolve_conv_id, _route_model, _ruh_command, _rule_reply, _run_plan, _run_swarm, _run_team, _schedule_reminder_intent, _sources_from_result, _split_first_arg, _tool_reply, _verify_python, chat, chat_stream, datetime, swarm, swarm_stream, team, team_stream, timedelta,
)


def __getattr__(name):
    """app.py global'lerine delege — rebound güvenli (ör. _pending_tools).

    `router` tembel çözülür: chat paketi app.py'den ÖNCE import
    edilirse app include_router'ı kısmi modülü görür; _impl'i o
    anda yükleyip gerçek router'ı döndürür (C16)."""
    if name == "router":
        from . import _impl as _impl_mod
        globals()["router"] = _impl_mod.router
        return _impl_mod.router
    return getattr(_srv, name)
