from .ai_stock_context import (
    build_ai_stock_context,
    get_ai_stock_context,
)
from .ai_screener_context import (
    build_ai_screener_context,
    get_ai_screener_context_by_query,
    get_ai_screener_context_by_shape,
)
from .ai_market_regime import (
    build_ai_market_regime_context,
    collect_market_regime,
    load_cached_market_regime,
)
from .ai_market_liquidity import (
    build_ai_market_liquidity_context,
    collect_market_liquidity,
    load_cached_market_liquidity,
)
from .ai_mainline_router import (
    build_ai_mainline_router_context,
    collect_mainline_router,
    load_cached_mainline_router,
)
from .ai_intraday_confirmation import (
    build_ai_intraday_confirmation_context,
    collect_intraday_confirmation,
    load_cached_intraday_confirmation,
)
from .ai_symbol_role_classifier import (
    apply_codex_mini_referee,
    build_ai_symbol_role_context,
    collect_symbol_roles,
    load_cached_symbol_roles,
)
from .ai_structure_entry import (
    apply_codex_54_structure_referee,
    build_ai_structure_entry_context,
    collect_structure_entries,
    load_cached_structure_entries,
)
from .ai_execution_bridge import (
    build_agent_phase_result_from_execution_bridge,
    build_ai_execution_bridge_context,
    collect_execution_bridge,
    execute_execution_bridge_with_agent_bridge,
    load_cached_execution_bridge,
)
from .ai_main_selection_activity import (
    build_latest_strategy_activity,
    format_latest_strategy_activity_prompt,
    get_latest_strategy_activity,
    run_ai_main_selection_activity_command,
)
from .ai_main_selection_readiness import (
    CONTINUOUS_EXECUTION_READINESS_COMMAND_INTERFACE_VERSION,
    format_continuous_execution_readiness_prompt,
    run_ai_main_selection_readiness_command,
)
from .ai_main_selection_rehearsal import (
    CONTINUOUS_EXECUTION_REHEARSAL_COMMAND_INTERFACE_VERSION,
    format_continuous_execution_rehearsal_prompt,
    run_ai_main_selection_rehearsal_command,
)
from .ai_main_selection_continuous_orchestration import (
    CONTINUOUS_EXECUTION_ORCHESTRATION_COMMAND_INTERFACE_VERSION,
    format_continuous_execution_orchestration_prompt,
    run_ai_main_selection_continuous_orchestration_command,
)
from .ai_main_selection_continuous_paper import (
    CONTINUOUS_PAPER_COMMAND_INTERFACE_VERSION,
    format_continuous_paper_prompt,
    run_ai_main_selection_continuous_paper_command,
)
from .stock_recommendation import (
    build_ai_stock_recommendation_context,
    generate_stock_recommendations,
    get_ai_stock_recommendation_context,
)
from .ai_paper_trading import (
    build_ai_paper_trading_context,
    get_ai_paper_trading_context,
    run_ai_paper_trading_command,
)


def get_agent_trading_bridge(*args, **kwargs):
    from .agent_trading_bridge import AgentTradingBridge

    return AgentTradingBridge(*args, **kwargs)


def get_openclaw_group_notifier(*args, **kwargs):
    from .openclaw_group_notifier import OpenClawGroupNotifier

    return OpenClawGroupNotifier(*args, **kwargs)


def get_group_portfolio_card_reporter(*args, **kwargs):
    from .group_portfolio_card import GroupPortfolioCardReporter

    return GroupPortfolioCardReporter(*args, **kwargs)


def get_intel_snapshot(*args, **kwargs):
    from .ai_intel_context import get_intel_snapshot as _get_intel_snapshot

    return _get_intel_snapshot(*args, **kwargs)


def get_intel_summary(*args, **kwargs):
    from .ai_intel_context import get_intel_summary as _get_intel_summary

    return _get_intel_summary(*args, **kwargs)


def get_sse_etf_snapshot(*args, **kwargs):
    from .ai_intel_context import get_sse_etf_snapshot as _get_sse_etf_snapshot

    return _get_sse_etf_snapshot(*args, **kwargs)


def get_sse_etf_summary(*args, **kwargs):
    from .ai_intel_context import get_sse_etf_summary as _get_sse_etf_summary

    return _get_sse_etf_summary(*args, **kwargs)


def get_agent_intel_board(*args, **kwargs):
    from .ai_intel_context import get_agent_intel_board as _get_agent_intel_board

    return _get_agent_intel_board(*args, **kwargs)


def get_agent_intel_board_text(*args, **kwargs):
    from .ai_intel_context import (
        get_agent_intel_board_text as _get_agent_intel_board_text,
    )

    return _get_agent_intel_board_text(*args, **kwargs)


def write_agent_intel_note(*args, **kwargs):
    from .ai_intel_context import write_agent_intel_note as _write_agent_intel_note

    return _write_agent_intel_note(*args, **kwargs)


def delete_agent_intel_note(*args, **kwargs):
    from .ai_intel_context import delete_agent_intel_note as _delete_agent_intel_note

    return _delete_agent_intel_note(*args, **kwargs)


def list_agent_intel_notes(*args, **kwargs):
    from .ai_intel_context import list_agent_intel_notes as _list_agent_intel_notes

    return _list_agent_intel_notes(*args, **kwargs)


def list_selection_agents(*args, **kwargs):
    from .selection_agents import list_selection_agents as _list_selection_agents

    return _list_selection_agents(*args, **kwargs)


def run_selection_agents_phase(*args, **kwargs):
    from .selection_agents import run_selection_agents_phase as _run_selection_agents_phase

    return _run_selection_agents_phase(*args, **kwargs)


def run_ai_main_selection_command(*args, **kwargs):
    from .ai_main_selection import (
        run_ai_main_selection_command as _run_ai_main_selection_command,
    )

    return _run_ai_main_selection_command(*args, **kwargs)


def build_ai_main_selection_dashboard_context(*args, **kwargs):
    from .ai_main_selection_dashboard import (
        build_ai_main_selection_dashboard_context as _build_ai_main_selection_dashboard_context,
    )

    return _build_ai_main_selection_dashboard_context(*args, **kwargs)


def format_main_selection_dashboard_prompt(*args, **kwargs):
    from .ai_main_selection_dashboard import (
        format_main_selection_dashboard_prompt as _format_main_selection_dashboard_prompt,
    )

    return _format_main_selection_dashboard_prompt(*args, **kwargs)


def run_ai_main_selection_dashboard_command(*args, **kwargs):
    from .ai_main_selection_dashboard import (
        run_ai_main_selection_dashboard_command as _run_ai_main_selection_dashboard_command,
    )

    return _run_ai_main_selection_dashboard_command(*args, **kwargs)


def get_ai_main_selection_context(*args, **kwargs):
    from .ai_main_selection import (
        get_ai_main_selection_context as _get_ai_main_selection_context,
    )

    return _get_ai_main_selection_context(*args, **kwargs)


def run_ai_group_intel_sentinel_command(*args, **kwargs):
    from .ai_group_intel_sentinel import (
        run_ai_group_intel_sentinel_command as _run_ai_group_intel_sentinel_command,
    )

    return _run_ai_group_intel_sentinel_command(*args, **kwargs)


def run_main_selection_workflow(*args, **kwargs):
    from .main_selection_workflow import (
        run_main_selection_workflow as _run_main_selection_workflow,
    )

    return _run_main_selection_workflow(*args, **kwargs)


def run_main_selection_workflow_auto(*args, **kwargs):
    from .main_selection_workflow import (
        run_main_selection_workflow_auto as _run_main_selection_workflow_auto,
    )

    return _run_main_selection_workflow_auto(*args, **kwargs)


def get_main_selection_public_summary(*args, **kwargs):
    from .main_selection_workflow import (
        get_main_selection_public_summary as _get_main_selection_public_summary,
    )

    return _get_main_selection_public_summary(*args, **kwargs)

__all__ = [
    "get_agent_trading_bridge",
    "get_openclaw_group_notifier",
    "get_group_portfolio_card_reporter",
    "get_intel_snapshot",
    "get_intel_summary",
    "get_sse_etf_snapshot",
    "get_sse_etf_summary",
    "get_agent_intel_board",
    "get_agent_intel_board_text",
    "write_agent_intel_note",
    "delete_agent_intel_note",
    "list_agent_intel_notes",
    "build_ai_stock_context",
    "get_ai_stock_context",
    "build_ai_screener_context",
    "get_ai_screener_context_by_query",
    "get_ai_screener_context_by_shape",
    "build_ai_market_regime_context",
    "collect_market_regime",
    "load_cached_market_regime",
    "build_ai_market_liquidity_context",
    "collect_market_liquidity",
    "load_cached_market_liquidity",
    "build_ai_mainline_router_context",
    "collect_mainline_router",
    "load_cached_mainline_router",
    "build_ai_intraday_confirmation_context",
    "collect_intraday_confirmation",
    "load_cached_intraday_confirmation",
    "build_ai_symbol_role_context",
    "apply_codex_mini_referee",
    "collect_symbol_roles",
    "load_cached_symbol_roles",
    "build_ai_structure_entry_context",
    "apply_codex_54_structure_referee",
    "collect_structure_entries",
    "load_cached_structure_entries",
    "build_ai_execution_bridge_context",
    "build_agent_phase_result_from_execution_bridge",
    "collect_execution_bridge",
    "execute_execution_bridge_with_agent_bridge",
    "load_cached_execution_bridge",
    "build_latest_strategy_activity",
    "format_latest_strategy_activity_prompt",
    "get_latest_strategy_activity",
    "run_ai_main_selection_activity_command",
    "CONTINUOUS_EXECUTION_READINESS_COMMAND_INTERFACE_VERSION",
    "format_continuous_execution_readiness_prompt",
    "run_ai_main_selection_readiness_command",
    "CONTINUOUS_EXECUTION_REHEARSAL_COMMAND_INTERFACE_VERSION",
    "format_continuous_execution_rehearsal_prompt",
    "run_ai_main_selection_rehearsal_command",
    "CONTINUOUS_EXECUTION_ORCHESTRATION_COMMAND_INTERFACE_VERSION",
    "format_continuous_execution_orchestration_prompt",
    "run_ai_main_selection_continuous_orchestration_command",
    "CONTINUOUS_PAPER_COMMAND_INTERFACE_VERSION",
    "format_continuous_paper_prompt",
    "run_ai_main_selection_continuous_paper_command",
    "build_ai_main_selection_dashboard_context",
    "format_main_selection_dashboard_prompt",
    "run_ai_main_selection_dashboard_command",
    "build_ai_paper_trading_context",
    "get_ai_paper_trading_context",
    "generate_stock_recommendations",
    "build_ai_stock_recommendation_context",
    "get_ai_stock_recommendation_context",
    "run_ai_paper_trading_command",
    "run_ai_main_selection_command",
    "get_ai_main_selection_context",
    "run_ai_group_intel_sentinel_command",
    "list_selection_agents",
    "run_selection_agents_phase",
    "run_main_selection_workflow",
    "run_main_selection_workflow_auto",
    "get_main_selection_public_summary",
]
