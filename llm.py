"""OpenAI-compatible chat completions client for the in-app assistant.

Works with any server exposing ``POST /v1/chat/completions`` (Ollama, LM
Studio, llama.cpp, OpenRouter, OpenAI, etc.). Configuration lives in Settings
and is read from ``db.get_all_settings()`` on demand, so saving Settings takes
effect immediately without a restart. API keys are never logged.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import uuid
from urllib.parse import urlsplit, urlunsplit

import httpx

import db

logger = logging.getLogger("music-release-tracker.llm")

DEFAULT_BASE_URL = "http://127.0.0.1:11434/v1"
DEFAULT_TIMEOUT = 180
MIN_TIMEOUT = 10
MAX_TIMEOUT = 600
# Reasoning models spend a large part of the output budget on hidden
# reasoning before writing a short answer. A low default (the old note
# generator used 1024) makes them stop with finish_reason=length and empty
# content. The default is comfortably above that while still fitting local
# context windows; users can raise it in Settings.
DEFAULT_MAX_TOKENS = 4096
MIN_MAX_TOKENS = 256
MAX_MAX_TOKENS = 32768
# Display-only context size used for the assistant footer's context-fill
# ring. It is never sent to the server; the server's own window governs.
DEFAULT_CONTEXT_WINDOW = 32768
MIN_CONTEXT_WINDOW = 1024
MAX_CONTEXT_WINDOW = 1000000
MAX_RETRIES = 2  # retries after the first attempt (3 attempts total)
MAX_RETRY_SLEEP = 2.0
_CRED_URL_RE = re.compile(r"(https?://)[^/\s@]+@", re.IGNORECASE)


class LLMError(Exception):
    """A user-facing error from the configured LLM server."""

    def __init__(
        self,
        message: str,
        *,
        kind: str = "error",
        status_code: int | None = None,
    ) -> None:
        super().__init__(message)
        self.kind = kind
        self.status_code = status_code


def _clamp_timeout(value) -> int:
    try:
        number = int(float(str(value).strip()))
    except (TypeError, ValueError):
        return DEFAULT_TIMEOUT
    return max(MIN_TIMEOUT, min(number, MAX_TIMEOUT))


def _clamp_max_tokens(value) -> int:
    try:
        number = int(float(str(value).strip()))
    except (TypeError, ValueError):
        return DEFAULT_MAX_TOKENS
    return max(MIN_MAX_TOKENS, min(number, MAX_MAX_TOKENS))


def _clamp_context_window(value) -> int:
    try:
        number = int(float(str(value).strip()))
    except (TypeError, ValueError):
        return DEFAULT_CONTEXT_WINDOW
    return max(MIN_CONTEXT_WINDOW, min(number, MAX_CONTEXT_WINDOW))


def _setting_enabled(value, default: bool = True) -> bool:
    if value is None or value == "":
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    return str(value).strip().lower() in ("1", "true", "yes", "on")


def _display_url(url: str) -> str:
    """URL safe for error messages / status: credentials are redacted."""
    try:
        parts = urlsplit(str(url or ""))
    except ValueError:
        return str(url or "")
    if not parts.username and not parts.password:
        return str(url or "")
    host = parts.hostname or ""
    try:
        port = parts.port
    except ValueError:
        port = None
    if port:
        host = f"{host}:{port}"
    return urlunsplit((parts.scheme, host, parts.path, parts.query, ""))


def _redact_credentials(text: str, base_url: str = "") -> str:
    """Remove embedded URL credentials from free-form error text."""
    out = str(text or "")
    if base_url and ("@" in base_url):
        clean = _display_url(base_url)
        out = out.replace(base_url, clean)
        out = out.replace(base_url.rstrip("/"), clean.rstrip("/"))
    return _CRED_URL_RE.sub(r"\1", out)


def get_config(overrides: dict | None = None) -> dict:
    """Resolve LLM settings, optionally with in-memory test overrides."""
    settings = db.get_all_settings()
    base_url = settings.get("llm_base_url", DEFAULT_BASE_URL) or DEFAULT_BASE_URL
    model = settings.get("llm_model", "") or ""
    api_key = settings.get("llm_api_key", "") or ""
    timeout = _clamp_timeout(settings.get("llm_timeout", DEFAULT_TIMEOUT))
    max_tokens = _clamp_max_tokens(
        settings.get("llm_max_tokens", DEFAULT_MAX_TOKENS)
    )
    max_tokens_enabled = _setting_enabled(
        settings.get("llm_max_tokens_enabled", "1"), True
    )
    context_window = _clamp_context_window(
        settings.get("llm_context_window", DEFAULT_CONTEXT_WINDOW)
    )
    note_backfill = settings.get("llm_note_backfill", "0") == "1"
    dedup_suggestions = settings.get("llm_dedup_suggestions", "0") == "1"

    if isinstance(overrides, dict):
        if overrides.get("base_url") is not None:
            base_url = str(overrides.get("base_url")).strip() or DEFAULT_BASE_URL
        if overrides.get("model") is not None:
            model = str(overrides.get("model")).strip()
        if overrides.get("api_key") is not None:
            api_key = str(overrides.get("api_key")).strip()
        if overrides.get("timeout") is not None:
            timeout = _clamp_timeout(overrides.get("timeout"))
        if overrides.get("max_tokens") is not None:
            max_tokens = _clamp_max_tokens(overrides.get("max_tokens"))
        if overrides.get("max_tokens_enabled") is not None:
            max_tokens_enabled = _setting_enabled(
                overrides.get("max_tokens_enabled"), True
            )
        if overrides.get("context_window") is not None:
            context_window = _clamp_context_window(overrides.get("context_window"))

    return {
        "base_url": base_url.strip(),
        "model": model.strip(),
        "api_key": api_key.strip(),
        "timeout": timeout,
        "max_tokens": max_tokens,
        "max_tokens_enabled": max_tokens_enabled,
        "context_window": context_window,
        "note_backfill": note_backfill,
        "dedup_suggestions": dedup_suggestions,
    }


def is_configured(config: dict | None = None) -> bool:
    cfg = config or get_config()
    return bool(cfg.get("base_url") and cfg.get("model"))


def public_status() -> dict:
    cfg = get_config()
    return {
        "configured": is_configured(cfg),
        "model": cfg["model"],
        "base_url": _display_url(cfg["base_url"]),
        "api_key_set": bool(cfg.get("api_key")),
        "max_tokens": cfg.get("max_tokens", DEFAULT_MAX_TOKENS),
        "max_tokens_enabled": bool(cfg.get("max_tokens_enabled", True)),
        "context_window": int(cfg.get("context_window") or DEFAULT_CONTEXT_WINDOW),
        "note_backfill_enabled": bool(cfg.get("note_backfill")),
        "dedup_suggestions_enabled": bool(cfg.get("dedup_suggestions")),
    }


def _chat_endpoint(base_url: str) -> str:
    url = (base_url or "").strip().rstrip("/")
    if url.endswith("/chat/completions"):
        return url
    if url.endswith("/v1"):
        return url + "/chat/completions"
    path = urlsplit(url).path.rstrip("/")
    if not path:
        # Bare host/port: assume the usual /v1 OpenAI-compatible prefix.
        return url + "/v1/chat/completions"
    # Custom gateway prefixes (e.g. /api/v4, /v1beta/openai) use the base URL
    # as-is followed by /chat/completions.
    return url + "/chat/completions"


def _join_text_parts(parts: list[str]) -> str:
    """Join content parts without silently merging adjacent words."""
    out = ""
    for part in parts:
        if not part:
            continue
        if (
            out
            and not out.endswith((" ", "\n", "\t"))
            and not part.startswith((" ", "\n", "\t"))
        ):
            out += "\n"
        out += part
    return out.strip()


def _normalize_content(content) -> str:
    if content is None:
        return ""
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts: list[str] = []
        for part in content:
            if isinstance(part, str):
                parts.append(part)
            elif isinstance(part, dict):
                text = part.get("text")
                if isinstance(text, str):
                    parts.append(text)
        return _join_text_parts(parts)
    if isinstance(content, dict):
        text = content.get("text")
        return text.strip() if isinstance(text, str) else ""
    return str(content).strip()


_THINK_BLOCK_RE = re.compile(r"<think>(.*?)</think>", re.DOTALL | re.IGNORECASE)
_UNSUPPORTED_HINT_RE = re.compile(
    r"unsupported|not supported|not support|unrecognized|unknown (?:field|parameter|argument)|"
    r"extra (?:inputs|fields)|additional properties|not permitted|not allowed",
    re.IGNORECASE,
)


def _extract_reasoning(message: dict, content: str) -> tuple[str, str]:
    """Pull chain-of-thought text out of a completion.

    Reasoning models surface it in different ways: a dedicated field
    (``reasoning``, ``reasoning_content`` or ``thinking``) or inline
    ``<think>...</think>`` blocks inside ``content``. Complete think blocks are
    stripped from the visible content; an unclosed trailing block is left in
    place so a mid-thought cutoff is still visible. Returns
    ``(content, reasoning)``.
    """
    parts: list[str] = []
    for key in ("reasoning", "reasoning_content", "thinking"):
        value = message.get(key)
        if isinstance(value, str) and value.strip():
            parts.append(value.strip())
    text = content or ""
    blocks = _THINK_BLOCK_RE.findall(text)
    if blocks:
        # Remove completed blocks from the answer; keep anything after an
        # unclosed "<think>" so the user can see the model was cut off.
        text = _THINK_BLOCK_RE.sub("", text).strip()
        combined = "\n\n".join(parts)
        for block in blocks:
            snippet = block.strip()
            # Servers sometimes duplicate the field in the content; skip dupes.
            if snippet and snippet not in combined:
                parts.append(snippet)
    return text.strip(), "\n\n".join(parts)


def _normalize_tool_calls(raw_calls) -> list[dict]:
    calls: list[dict] = []
    if not isinstance(raw_calls, list):
        return calls
    for call in raw_calls:
        if not isinstance(call, dict):
            continue
        function = call.get("function")
        if not isinstance(function, dict):
            continue
        name = str(function.get("name") or "").strip()
        if not name:
            continue
        arguments = function.get("arguments")
        if isinstance(arguments, str):
            args_text = arguments or "{}"
        elif arguments is None:
            args_text = "{}"
        else:
            try:
                args_text = json.dumps(arguments, ensure_ascii=False)
            except (TypeError, ValueError):
                args_text = "{}"
        calls.append({
            "id": str(call.get("id") or f"call_{uuid.uuid4().hex[:12]}"),
            "type": "function",
            "function": {"name": name, "arguments": args_text},
        })
    return calls


def _extract_error(resp: httpx.Response) -> str:
    try:
        data = resp.json()
    except Exception:
        data = None
    detail = ""
    if isinstance(data, dict):
        error = data.get("error")
        if isinstance(error, dict):
            detail = str(error.get("message") or error.get("detail") or "")
        elif error:
            detail = str(error)
        if not detail:
            detail = str(data.get("detail") or data.get("message") or "")
    if not detail:
        detail = (resp.text or "").strip()
    detail = " ".join(detail.split())
    return detail[:400] or "no error details"


def _error_kind(status_code: int, detail: str = "") -> str:
    if status_code in (401, 403):
        return "auth"
    if status_code == 404:
        return "not_found"
    low = (detail or "").lower()
    if status_code == 400 and "model" in low and (
        "not found" in low or "does not exist" in low or "unknown" in low
    ):
        return "not_found"
    return "http"


def _strip_reasoning_content(body: dict) -> bool:
    changed = False
    messages = body.get("messages")
    if not isinstance(messages, list):
        return False
    for msg in messages:
        if isinstance(msg, dict) and "reasoning_content" in msg:
            msg.pop("reasoning_content", None)
            changed = True
    return changed


def _next_fallback_body(body: dict, error_detail: str) -> dict | None:
    """Return an adapted request body for a 400 about unsupported fields.

    Handles newer OpenAI reasoning models (``max_completion_tokens`` and no
    ``temperature``), servers without ``response_format``, and servers that
    reject echoed ``reasoning_content``. Returns None when no known fallback
    applies.
    """
    detail = error_detail or ""
    low = detail.lower()
    generic = bool(_UNSUPPORTED_HINT_RE.search(detail))
    new_body = json.loads(json.dumps(body))

    def _rename_max_tokens() -> bool:
        if "max_tokens" in new_body:
            new_body["max_completion_tokens"] = new_body.pop("max_tokens")
            return True
        return False

    if "max_tokens" in low or "max_completion_tokens" in low:
        if _rename_max_tokens():
            return new_body
    if "temperature" in low and "temperature" in new_body:
        new_body.pop("temperature", None)
        return new_body
    if "response_format" in low and "response_format" in new_body:
        new_body.pop("response_format", None)
        return new_body
    if "reasoning_content" in low and _strip_reasoning_content(new_body):
        return new_body

    if generic:
        if "response_format" in new_body:
            new_body.pop("response_format", None)
            return new_body
        if _strip_reasoning_content(new_body):
            return new_body
        if "temperature" in new_body:
            new_body.pop("temperature", None)
            return new_body
        if _rename_max_tokens():
            return new_body
    return None


def _retry_delay(resp: httpx.Response | None, attempt: int) -> float:
    delay = 0.5 * (2 ** attempt)
    if resp is not None:
        retry_after = resp.headers.get("Retry-After")
        if retry_after:
            try:
                delay = max(delay, float(retry_after))
            except (TypeError, ValueError):
                pass
    return max(0.0, min(delay, MAX_RETRY_SLEEP))


_client: httpx.AsyncClient | None = None
_client_loop: asyncio.AbstractEventLoop | None = None


def _get_http_client() -> httpx.AsyncClient:
    """Return a shared AsyncClient (recreated if the event loop changed)."""
    global _client, _client_loop
    loop = asyncio.get_running_loop()
    if _client is None or _client.is_closed or _client_loop is not loop:
        _client = httpx.AsyncClient(follow_redirects=False)
        _client_loop = loop
    return _client


async def close() -> None:
    """Close the shared HTTP client (called on app shutdown)."""
    global _client, _client_loop
    client, _client, _client_loop = _client, None, None
    if client is not None and not client.is_closed:
        try:
            await client.aclose()
        except Exception:
            pass


async def _post_chat(url: str, headers: dict, body: dict, timeout_s: float) -> httpx.Response:
    client = _get_http_client()
    timeout = httpx.Timeout(timeout_s, connect=min(10.0, timeout_s))
    return await client.post(url, headers=headers, json=body, timeout=timeout)


async def chat(
    messages: list[dict],
    *,
    tools: list[dict] | None = None,
    config: dict | None = None,
    temperature: float = 0.2,
    max_tokens: int | None = None,
    response_format: dict | None = None,
) -> dict:
    """Call chat completions once and normalise the assistant message.

    Returns ``{"role": "assistant", "content": str, "tool_calls": [...],
    "reasoning": str, "finish_reason": str, "usage": dict}``. ``reasoning``
    holds the model's chain-of-thought when the server exposes it (dedicated
    field or ``<think>`` blocks); it is empty for models that do not think out
    loud. Raises :class:`LLMError` with a concise user-facing message on
    failure.
    """
    cfg = config or get_config()
    if not is_configured(cfg):
        raise LLMError(
            "AI assistant is not configured. Open Settings and set the Base URL and Model.",
            kind="not_configured",
        )

    url = _chat_endpoint(cfg["base_url"])
    body: dict = {
        "model": cfg["model"],
        "messages": messages,
        "temperature": temperature,
    }
    if tools:
        body["tools"] = tools
        body["tool_choice"] = "auto"
    # Explicit call budgets (e.g. AI dedup, connection test) win; otherwise
    # use the configured output limit so chat and note generation can handle
    # reasoning models without hitting the server's small default. When the
    # user disables max output tokens, omit the field entirely so the server
    # uses its own default.
    send_max_tokens = bool(cfg.get("max_tokens_enabled", True))
    effective_max_tokens = max_tokens or cfg.get("max_tokens")
    if send_max_tokens and effective_max_tokens:
        body["max_tokens"] = int(effective_max_tokens)
    if response_format:
        body["response_format"] = response_format

    headers = {"Content-Type": "application/json"}
    if cfg.get("api_key"):
        headers["Authorization"] = f"Bearer {cfg['api_key']}"

    timeout_s = float(cfg.get("timeout") or DEFAULT_TIMEOUT)
    display_url = _display_url(cfg["base_url"])
    resp: httpx.Response | None = None
    attempt = 0
    fallback_round = 0
    while True:
        try:
            resp = await _post_chat(url, headers, body, timeout_s)
        except httpx.TimeoutException:
            raise LLMError(
                f"AI server timed out after {int(timeout_s)}s at {display_url}. "
                "Check the model/server or raise the timeout in Settings.",
                kind="timeout",
            )
        except httpx.ConnectError:
            if attempt < MAX_RETRIES:
                await asyncio.sleep(_retry_delay(None, attempt))
                attempt += 1
                continue
            raise LLMError(
                f"Could not connect to the AI server at {display_url}. "
                "Check that it is running and that the Base URL is correct.",
                kind="connection",
            )
        except httpx.HTTPError as e:
            detail = _redact_credentials(str(e), cfg["base_url"])
            raise LLMError(f"AI request failed: {detail}", kind="connection")

        if resp.status_code in (307, 308, 301, 302, 303):
            raise LLMError(
                f"AI server redirected the request ({resp.status_code}). "
                "Check the Base URL in Settings.",
                kind="http",
                status_code=resp.status_code,
            )
        if resp.status_code == 429 or 500 <= resp.status_code <= 599:
            if attempt < MAX_RETRIES:
                delay = _retry_delay(resp, attempt)
                attempt += 1
                await asyncio.sleep(delay)
                continue
        if resp.status_code == 400 and fallback_round < 4:
            detail = _extract_error(resp)
            fallback = _next_fallback_body(body, detail)
            if fallback is not None:
                body = fallback
                fallback_round += 1
                attempt = 0
                continue
        break

    assert resp is not None
    if resp.status_code >= 400:
        detail = _redact_credentials(_extract_error(resp), cfg["base_url"])
        kind = _error_kind(resp.status_code, detail)
        raise LLMError(
            f"AI server returned HTTP {resp.status_code}: {detail}",
            kind=kind,
            status_code=resp.status_code,
        )

    try:
        data = resp.json()
    except ValueError:
        raise LLMError(
            "AI server returned a non-JSON response. Check the Base URL.",
            kind="response",
        )
    if not isinstance(data, dict):
        raise LLMError(
            "AI server returned an unexpected response shape.",
            kind="response",
        )

    choices = data.get("choices")
    if not isinstance(choices, list) or not choices:
        raise LLMError("AI server response contained no choices.", kind="response")
    first = choices[0] if isinstance(choices[0], dict) else {}
    message = first.get("message") if isinstance(first, dict) else None
    if not isinstance(message, dict):
        message = {}

    content, reasoning = _extract_reasoning(
        message, _normalize_content(message.get("content"))
    )
    tool_calls = _normalize_tool_calls(message.get("tool_calls"))
    if not tool_calls and isinstance(message.get("function_call"), dict):
        tool_calls = _normalize_tool_calls([{
            "id": f"call_{uuid.uuid4().hex[:12]}",
            "function": message["function_call"],
        }])

    finish_reason = first.get("finish_reason")
    if not isinstance(finish_reason, str):
        finish_reason = ""
    usage = data.get("usage")
    if not isinstance(usage, dict):
        usage = {}

    return {
        "role": "assistant",
        "content": content,
        "tool_calls": tool_calls,
        "reasoning": reasoning,
        "finish_reason": finish_reason,
        "usage": usage,
    }


async def complete(
    system_prompt: str,
    user_prompt: str,
    *,
    config: dict | None = None,
    temperature: float = 0.2,
    max_tokens: int | None = None,
) -> str:
    """Single-turn text completion (used by artist-note generation)."""
    reply = await chat(
        [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        config=config,
        temperature=temperature,
        max_tokens=max_tokens,
    )
    return (reply.get("content") or "").strip()


async def test_connection(overrides: dict | None = None) -> dict:
    """Check that the configured server/model answers a tiny completion."""
    cfg = get_config(overrides)
    if not is_configured(cfg):
        raise LLMError("Enter a Base URL and Model first.", kind="not_configured")
    reply = await chat(
        [{"role": "user", "content": "Reply with the single word OK."}],
        config=cfg,
        temperature=0,
        max_tokens=256,
    )
    text = (reply.get("content") or "").strip()
    if not text:
        # Reasoning models can spend a small answer budget on hidden thinking.
        # A non-empty reasoning field still proves the model/server answered.
        reasoning = (reply.get("reasoning") or "").strip()
        if not reasoning:
            raise LLMError(
                "Connected, but the server returned an empty reply.",
                kind="response",
            )
        text = reasoning
    return {"model": cfg["model"], "reply": text[:200]}
