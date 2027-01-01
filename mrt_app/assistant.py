"""Compatibility module for legacy assistant imports; the routes live in core."""
from . import services as svc






_assistant_system_prompt = svc._assistant_system_prompt




_clean_assistant_history = svc._clean_assistant_history




_clean_assistant_context = svc._clean_assistant_context




_assistant_trace_arguments = svc._assistant_trace_arguments




_assistant_tool_summary = svc._assistant_tool_summary




_assistant_claims_cards = svc._assistant_claims_cards




_assistant_asks_to_propose = svc._assistant_asks_to_propose




async def _run_assistant_chat(history, config, on_event=None, context=""):
    return await svc._run_assistant_chat(history, config, on_event, context)




_assistant_chat_events = svc._assistant_chat_events





