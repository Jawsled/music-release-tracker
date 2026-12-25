"""Simple web search for the in-app assistant.

Two backends, both keyless by default:

- ``ddg``: DuckDuckGo's HTML endpoint (no API key, best-effort scraping).
- ``searxng``: a SearXNG instance's JSON API (self-hosted, set the URL).

The local LLM has no internet access of its own; this module is the tool it
can call when it needs facts that are not in the library. Results are
untrusted external text: they are cleaned, bounded and returned as data only.
Settings (``web_search_backend``, ``searxng_url``) live in the app database.
"""
from __future__ import annotations

import html as html_module
import logging
import re
from html.parser import HTMLParser
from urllib.parse import parse_qs, urlparse

import httpx

import cache
import db

logger = logging.getLogger("music-release-tracker.websearch")

DEFAULT_BACKEND = "ddg"
DEFAULT_SEARXNG_URL = "http://127.0.0.1:8080"
BACKENDS = ("ddg", "searxng", "off")
DEFAULT_RESULTS = 5
MAX_RESULTS = 8
MAX_QUERY_CHARS = 300
MAX_SNIPPET_CHARS = 300
TTL_SEARCH = 10 * 60  # seconds; repeat questions in one chat stay cheap
TIMEOUT = 15.0
_USER_AGENT = "MusicReleaseTracker/0.1.0 (https://github.com/placeholder)"

_WHITESPACE_RE = re.compile(r"\s+")


def get_config() -> dict:
    """Resolve web-search settings from the database."""
    settings = db.get_all_settings()
    backend = str(settings.get("web_search_backend", DEFAULT_BACKEND) or DEFAULT_BACKEND).strip().lower()
    if backend not in BACKENDS:
        backend = DEFAULT_BACKEND
    searxng_url = str(settings.get("searxng_url", DEFAULT_SEARXNG_URL) or "").strip()
    return {
        "backend": backend,
        "searxng_url": searxng_url.rstrip("/") or DEFAULT_SEARXNG_URL,
        "enabled": backend != "off",
    }


def _clean(text) -> str:
    text = html_module.unescape(str(text or ""))
    text = re.sub(r"<[^>]+>", " ", text)
    return _WHITESPACE_RE.sub(" ", text).strip()


def _decode_ddg_url(href: str) -> str:
    """Turn a DuckDuckGo redirect link into the real result URL."""
    href = (href or "").strip()
    if not href:
        return ""
    if href.startswith("//"):
        href = "https:" + href
    parsed = urlparse(href)
    host = (parsed.netloc or "").lower()
    if host.endswith("duckduckgo.com"):
        if parsed.path.startswith("/l/"):
            target = parse_qs(parsed.query).get("uddg")
            if target:
                return target[0].strip()
        # Ad/tracking link or an internal DuckDuckGo page: not a result.
        return ""
    if parsed.scheme not in ("http", "https"):
        return ""
    return href


_VOID_TAGS = {
    "area", "base", "br", "col", "embed", "hr", "img", "input", "link",
    "meta", "param", "source", "track", "wbr",
}


class _DDGParser(HTMLParser):
    """Collect title/URL/snippet entries from DuckDuckGo's HTML results."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.results: list[dict] = []
        self._depth = 0
        self._capture_kind = ""
        self._capture_depth = 0
        self._buffer: list[str] = []
        self._current: dict | None = None

    def handle_starttag(self, tag, attrs):
        tag_l = tag.lower()
        if tag_l not in _VOID_TAGS:
            self._depth += 1
        elif tag_l in ("br", "hr") and self._capture_kind:
            self._buffer.append(" ")
        classes = (dict(attrs).get("class") or "").split()
        if tag == "a" and "result__a" in classes:
            href = dict(attrs).get("href") or ""
            self._current = {"title": "", "url": _decode_ddg_url(href), "snippet": ""}
            self._start_capture("title")
        elif self._current is not None and "result__snippet" in classes:
            self._start_capture("snippet")

    def handle_startendtag(self, tag, attrs):
        # Void elements (br, img, ...) must not change our depth bookkeeping.
        return

    def _start_capture(self, kind: str) -> None:
        self._capture_kind = kind
        self._capture_depth = self._depth
        self._buffer = []

    def handle_data(self, data):
        if self._capture_kind:
            self._buffer.append(data)

    def handle_endtag(self, tag):
        if self._capture_kind and self._depth == self._capture_depth:
            text = _clean("".join(self._buffer))
            if self._capture_kind == "title" and self._current is not None:
                self._current["title"] = text
                if self._current.get("url") and text:
                    self.results.append(self._current)
            elif self._capture_kind == "snippet" and self._current is not None:
                self._current["snippet"] = text
            self._capture_kind = ""
            self._buffer = []
        self._depth -= 1


def _parse_ddg_html(text: str) -> list[dict]:
    parser = _DDGParser()
    try:
        parser.feed(text or "")
        parser.close()
    except Exception:  # HTMLParser is lenient; keep whatever was parsed
        pass
    return parser.results


def _parse_searxng_json(data, limit: int) -> list[dict]:
    results: list[dict] = []
    items = data.get("results") if isinstance(data, dict) else None
    for item in items or []:
        if not isinstance(item, dict):
            continue
        title = _clean(item.get("title"))
        url = str(item.get("url") or "").strip()
        snippet = _clean(item.get("content"))[:MAX_SNIPPET_CHARS]
        if not title or not url.startswith(("http://", "https://")):
            continue
        results.append({"title": title, "url": url, "snippet": snippet})
        if len(results) >= limit:
            break
    return results


def _trim_results(results: list[dict], limit: int) -> list[dict]:
    seen: set[str] = set()
    out: list[dict] = []
    for item in results:
        url = item.get("url") or ""
        if not url or url in seen:
            continue
        seen.add(url)
        out.append({
            "title": (item.get("title") or "")[:200],
            "url": url,
            "snippet": (item.get("snippet") or "")[:MAX_SNIPPET_CHARS],
        })
        if len(out) >= limit:
            break
    return out


async def _search_ddg(client: httpx.AsyncClient, query: str) -> list[dict]:
    resp = await client.post(
        "https://html.duckduckgo.com/html/",
        data={"q": query},
        headers={"User-Agent": _USER_AGENT},
    )
    resp.raise_for_status()
    text = resp.text or ""
    # DuckDuckGo serves a 202 status or an "anomaly" page when rate-limiting /
    # challenging scrapers; report that instead of a misleading 0 results.
    if resp.status_code == 202 or "anomaly-modal" in text or "anomaly.js" in text:
        raise ValueError(
            "DuckDuckGo temporarily blocked the search (rate limit) - "
            "try again later or configure SearXNG in Settings"
        )
    return _parse_ddg_html(text)


async def _search_searxng(client: httpx.AsyncClient, base_url: str, query: str) -> list[dict]:
    resp = await client.get(
        f"{base_url.rstrip('/')}/search",
        params={"q": query, "format": "json", "categories": "general"},
        headers={"User-Agent": _USER_AGENT},
    )
    resp.raise_for_status()
    try:
        data = resp.json()
    except ValueError:
        raise ValueError(
            "SearXNG did not return JSON - enable the JSON format in its settings"
        )
    return _parse_searxng_json(data, MAX_RESULTS)


async def search(query, max_results: int = DEFAULT_RESULTS, backend: str | None = None) -> dict:
    """Search the web and return compact, cleaned results.

    Returns ``{"query", "backend", "results", "count"}`` or ``{"error"}``.
    """
    query = _WHITESPACE_RE.sub(" ", str(query or "")).strip()[:MAX_QUERY_CHARS]
    if not query:
        return {"error": "A search query is required"}
    try:
        limit = max(1, min(int(max_results), MAX_RESULTS))
    except (TypeError, ValueError):
        limit = DEFAULT_RESULTS

    cfg = get_config()
    chosen = str(backend or cfg["backend"]).strip().lower()
    if chosen not in BACKENDS:
        chosen = cfg["backend"]
    if chosen == "off":
        return {"error": "Web search is turned off in Settings"}

    instance = cfg["searxng_url"] if chosen == "searxng" else ""
    cache_key = f"web_search:{chosen}:{instance}:{limit}:{query.lower()}"

    async def fetch() -> dict:
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(TIMEOUT, connect=8.0),
            follow_redirects=True,
        ) as client:
            if chosen == "searxng":
                raw = await _search_searxng(client, cfg["searxng_url"], query)
            else:
                raw = await _search_ddg(client, query)
        return {"results": _trim_results(raw, limit)}

    try:
        payload = await cache.cached(cache_key, TTL_SEARCH, fetch)
    except httpx.HTTPStatusError as e:
        logger.warning(f"Web search failed: {e}", extra={"detail": str(e)})
        return {"error": f"Web search failed ({e.response.status_code}) - try again later"}
    except Exception as e:
        logger.warning(f"Web search failed: {e}", extra={"detail": str(e)})
        return {"error": f"Web search failed: {type(e).__name__}: {e}"}

    results = list((payload or {}).get("results") or [])[:limit]
    return {
        "query": query,
        "backend": chosen,
        "count": len(results),
        "results": results,
    }
