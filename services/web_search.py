"""Live web search: query synthesis plus Tavily (if keyed) or DuckDuckGo HTML results."""
from __future__ import annotations

import html
import logging
import re
from urllib.parse import parse_qs, urlparse

import httpx

import config
from . import llm_service

log = logging.getLogger("dociqen.web")

_BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0 Safari/537.36"
)


def synthesize_query(message: str, history: list[dict[str, str]] | None = None) -> str:
    """Turn the user's message (plus recent turns) into a compact search query.
    Falls back to the raw message when the LLM is unavailable."""
    fallback = re.sub(r"\s+", " ", message).strip()[:200]
    if not llm_service.llm_configured():
        return fallback
    context = ""
    if history:
        recent = history[-4:]
        context = "\n".join(f"{m['role']}: {m['content'][:300]}" for m in recent)
    prompt = (
        "Rewrite the user's latest message as one concise web search query (max 12 words). "
        "Resolve pronouns using the conversation. Keep names, numbers and dates. "
        "Reply with the query only, no quotes or commentary."
    )
    try:
        query = llm_service.complete(
            [
                {"role": "system", "content": prompt},
                {"role": "user", "content": f"Conversation:\n{context}\n\nLatest message: {message}"},
            ],
            max_tokens=40,
        )
    except llm_service.LLMError as exc:
        log.info("Query synthesis fell back to raw message: %s", exc)
        return fallback
    query = query.strip().strip("\"'`").splitlines()[0] if query.strip() else ""
    return query[:200] or fallback


def _strip_tags(value: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", value)).strip()


def _resolve_ddg_url(href: str) -> str:
    href = html.unescape(href)
    if href.startswith("//"):
        href = "https:" + href
    parsed = urlparse(href)
    if parsed.netloc.endswith("duckduckgo.com") and parsed.path.startswith("/l/"):
        target = parse_qs(parsed.query).get("uddg")
        if target:
            return target[0]
    return href


def parse_duckduckgo(markup: str, limit: int) -> list[dict[str, str]]:
    """Extract (title, url, snippet) from DuckDuckGo's HTML results page."""
    results: list[dict[str, str]] = []
    blocks = re.split(r'<div[^>]+class="[^"]*\bresult\b[^"]*"', markup)[1:]
    for block in blocks:
        if "result--ad" in block[:200]:
            continue
        link = re.search(r'class="result__a"[^>]*href="([^"]+)"[^>]*>(.*?)</a>', block, re.S)
        if not link:
            link = re.search(r'href="([^"]+)"[^>]*class="result__a"[^>]*>(.*?)</a>', block, re.S)
        if not link:
            continue
        url = _resolve_ddg_url(link.group(1))
        if not url.startswith("http") or "duckduckgo.com/y.js" in url:
            continue
        snippet_match = re.search(r'class="result__snippet"[^>]*>(.*?)</a>', block, re.S)
        results.append(
            {
                "title": _strip_tags(link.group(2)) or url,
                "url": url,
                "snippet": _strip_tags(snippet_match.group(1)) if snippet_match else "",
            }
        )
        if len(results) >= limit:
            break
    return results


def _search_tavily(query: str, limit: int) -> list[dict[str, str]]:
    response = httpx.post(
        "https://api.tavily.com/search",
        headers={"Authorization": f"Bearer {config.TAVILY_API_KEY}"},
        json={"query": query, "max_results": limit, "search_depth": "basic"},
        timeout=httpx.Timeout(20.0, connect=8.0),
    )
    response.raise_for_status()
    return [
        {
            "title": item.get("title") or item.get("url", ""),
            "url": item.get("url", ""),
            "snippet": (item.get("content") or "")[:600],
        }
        for item in response.json().get("results", [])
        if item.get("url")
    ][:limit]


def _search_duckduckgo(query: str, limit: int) -> list[dict[str, str]]:
    response = httpx.post(
        "https://html.duckduckgo.com/html/",
        data={"q": query, "kl": "wt-wt"},
        headers={"User-Agent": _BROWSER_UA, "Accept-Language": "en-US,en;q=0.8"},
        timeout=httpx.Timeout(15.0, connect=8.0),
        follow_redirects=True,
    )
    response.raise_for_status()
    return parse_duckduckgo(response.text, limit)


class SearchError(Exception):
    """Search provider failed; message is safe to show."""


def search_web(query: str, limit: int | None = None) -> list[dict[str, str]]:
    limit = limit or config.WEB_RESULTS
    try:
        if config.TAVILY_API_KEY:
            results = _search_tavily(query, limit)
        else:
            results = _search_duckduckgo(query, limit)
    except httpx.HTTPError as exc:
        raise SearchError(f"Web search failed ({exc.__class__.__name__}).") from exc
    for item in results:
        item["domain"] = urlparse(item["url"]).netloc.removeprefix("www.")
    return results
