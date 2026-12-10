"""Groq chat-completions client (OpenAI-compatible API), streaming and blocking."""
from __future__ import annotations

import json
from typing import AsyncIterator

import httpx

import config


class LLMError(Exception):
    """Raised with a message that is safe to show to the user."""


def llm_configured() -> bool:
    return bool(config.GROQ_API_KEY)


def _headers() -> dict[str, str]:
    return {
        "Authorization": f"Bearer {config.GROQ_API_KEY}",
        "Content-Type": "application/json",
    }


def _explain_http_error(status: int, body: str, retry_after: str | None) -> str:
    if status == 401:
        return "The Groq API key was rejected. Check GROQ_API_KEY in .env."
    if status == 404:
        return f"Groq could not find the model '{config.GROQ_MODEL}'. Set GROQ_MODEL to an available model."
    if status == 413:
        return "The request was too large for the model. Try a shorter question or fewer documents."
    if status == 429:
        wait = f" Try again in about {retry_after}s." if retry_after else ""
        return "Groq rate limit reached." + wait
    detail = ""
    try:
        detail = json.loads(body).get("error", {}).get("message", "")
    except (ValueError, AttributeError):
        pass
    return f"Groq returned an error ({status}). {detail}".strip()


async def stream_chat(
    messages: list[dict[str, str]], temperature: float = 0.2, max_tokens: int = 1800
) -> AsyncIterator[str]:
    """Yield text deltas. Raises LLMError on failure."""
    if not llm_configured():
        raise LLMError("GROQ_API_KEY is not set.")
    payload = {
        "model": config.GROQ_MODEL,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
        "stream": True,
    }
    timeout = httpx.Timeout(90.0, connect=10.0)
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            async with client.stream(
                "POST",
                f"{config.GROQ_BASE_URL}/chat/completions",
                headers=_headers(),
                json=payload,
            ) as response:
                if response.status_code != 200:
                    body = (await response.aread()).decode("utf-8", "replace")
                    raise LLMError(
                        _explain_http_error(
                            response.status_code, body, response.headers.get("retry-after")
                        )
                    )
                async for line in response.aiter_lines():
                    if not line or not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        break
                    try:
                        event = json.loads(data)
                        delta = event["choices"][0]["delta"].get("content")
                    except (ValueError, KeyError, IndexError):
                        continue
                    if delta:
                        yield delta
    except httpx.TimeoutException as exc:
        raise LLMError("The language model timed out. Please try again.") from exc
    except httpx.HTTPError as exc:
        raise LLMError(f"Could not reach Groq: {exc.__class__.__name__}.") from exc


def complete(messages: list[dict[str, str]], temperature: float = 0.0, max_tokens: int = 120) -> str:
    """Blocking completion for short utility prompts (query rewriting)."""
    if not llm_configured():
        raise LLMError("GROQ_API_KEY is not set.")
    try:
        response = httpx.post(
            f"{config.GROQ_BASE_URL}/chat/completions",
            headers=_headers(),
            json={
                "model": config.GROQ_MODEL,
                "messages": messages,
                "temperature": temperature,
                "max_tokens": max_tokens,
            },
            timeout=httpx.Timeout(30.0, connect=10.0),
        )
    except httpx.HTTPError as exc:
        raise LLMError(f"Could not reach Groq: {exc.__class__.__name__}.") from exc
    if response.status_code != 200:
        raise LLMError(
            _explain_http_error(response.status_code, response.text, response.headers.get("retry-after"))
        )
    try:
        return response.json()["choices"][0]["message"]["content"].strip()
    except (ValueError, KeyError, IndexError) as exc:
        raise LLMError("Unexpected response from Groq.") from exc
