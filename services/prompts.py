"""System prompts and context assembly for the three answering modes."""
from __future__ import annotations

from datetime import datetime, timezone

import config

STYLE = (
    "Write in clear, well-structured Markdown. Use short paragraphs, and lists or tables only when they help. "
    "Put code in fenced blocks with a language tag. Do not use emoji. Match the language the user writes in."
)


def general_system(mentions_missing_document: bool = False) -> str:
    note = ""
    if mentions_missing_document:
        note = (
            " The user seems to refer to a document, but none is attached to this thread. "
            "Say so briefly and ask them to attach one, then help as far as you can without it."
        )
    return (
        "You are Dociqen AI, a precise assistant for document intelligence and general questions. "
        "Be direct and accurate. If you are unsure, say so instead of guessing. " + STYLE + note
    )


def document_system() -> str:
    return (
        "You are Dociqen AI. Answer using ONLY the numbered excerpts provided from the user's documents. "
        "Cite the excerpts you rely on with markers like [S1] or [S2][S4] immediately after the claim. "
        "Never invent a citation number. If the excerpts do not contain the answer, say clearly that the "
        "documents do not cover it, and mention what they do cover if relevant. "
        "Quote exact figures and wording when precision matters. " + STYLE
    )


def realtime_system() -> str:
    today = datetime.now(timezone.utc).strftime("%A, %d %B %Y (UTC)")
    return (
        f"You are Dociqen AI answering from live web search results. Today is {today}. "
        "Use ONLY the numbered results provided. Cite them with markers like [S1] or [S2][S3] right after "
        "each claim. If the results disagree or do not answer the question, say so plainly. "
        "Do not fabricate URLs, dates or numbers. " + STYLE
    )


def format_document_context(hits) -> tuple[str, list[dict]]:
    """Build the excerpt block and the source records returned to the client."""
    blocks: list[str] = []
    sources: list[dict] = []
    used = 0
    for hit in hits:
        chunk = hit.chunk
        text = chunk.text.strip()
        remaining = config.MAX_CONTEXT_CHARS - used
        if remaining < 200:
            break
        if len(text) > remaining:
            text = text[:remaining].rsplit(" ", 1)[0] + " ..."
        index = len(sources) + 1
        blocks.append(f"[S{index}] {chunk.filename}, page {chunk.page_number}\n{text}")
        sources.append(
            {
                "kind": "document",
                "id": index,
                "filename": chunk.filename,
                "page": chunk.page_number,
                "score": round(hit.score, 4),
                "snippet": chunk.text.strip()[:420],
            }
        )
        used += len(text) + 60
    return "\n\n".join(blocks), sources


def format_web_context(results: list[dict]) -> tuple[str, list[dict]]:
    blocks: list[str] = []
    sources: list[dict] = []
    for item in results:
        index = len(sources) + 1
        snippet = item.get("snippet", "")
        blocks.append(f"[S{index}] {item['title']} ({item['url']})\n{snippet}")
        sources.append(
            {
                "kind": "web",
                "id": index,
                "title": item["title"],
                "url": item["url"],
                "domain": item.get("domain", ""),
                "snippet": snippet[:420],
            }
        )
    return "\n\n".join(blocks), sources


def history_messages(rows) -> list[dict[str, str]]:
    """Convert stored messages to chat-completion turns, trimmed to protect token budgets."""
    messages: list[dict[str, str]] = []
    for row in rows[-config.HISTORY_MESSAGES :]:
        content = row.content if len(row.content) <= 1500 else row.content[:1500] + " ..."
        messages.append({"role": row.role, "content": content})
    return messages
