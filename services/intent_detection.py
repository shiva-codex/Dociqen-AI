"""Decide how a message should be answered: from documents, from the live web, or directly."""
from __future__ import annotations

import re

DOCUMENT = "document"
REALTIME = "realtime"
GENERAL = "general"

_REALTIME = re.compile(
    r"\b(today|tonight|yesterday|tomorrow|right now|currently|latest|breaking|news|headlines?|trending|"
    r"live|scores?|weather|forecast|temperature|stock|stocks|share price|market cap|exchange rate|"
    r"price of|how much (is|does)|this (week|month|year)|recent(ly)?|just (released|announced)|"
    r"who won|release date|search (the )?(web|internet|online)|look (it )?up|google|"
    r"current (president|prime minister|ceo|champion))\b|\b20(2[5-9]|3\d)\b",
    re.IGNORECASE,
)

_DOCUMENT_REFERENCE = re.compile(
    r"\b(documents?|docs?|pdf|files?|uploaded|upload|attach(ed|ment)?|pages?|sections?|chapters?|"
    r"paragraphs?|tables?|figures?|clauses?|according to|in (this|the|my) (text|paper|report|contract|"
    r"resume|cv|file|document|article|invoice|policy|agreement)|summari[sz]e|summary|tl;?dr|key points|"
    r"extract|invoice|contract)\b",
    re.IGNORECASE,
)

_GENERAL_ONLY = re.compile(
    r"\b(ignore (the )?(document|file)s?|not from the (document|file)|in general|without the (document|file)|"
    r"general question)\b",
    re.IGNORECASE,
)

_SMALL_TALK = re.compile(
    r"^\s*(hi|hello|hey|hii+|namaste|good (morning|afternoon|evening)|thanks?( you)?|thank u|ok(ay)?|cool|"
    r"great|who are you|what can you do|help)\W*$",
    re.IGNORECASE,
)

_SUMMARY = re.compile(
    r"\b(summari[sz]e|summary|overview|tl;?dr|key (points|takeaways)|main (points|ideas)|what is this "
    r"(document|file|paper) about|outline)\b",
    re.IGNORECASE,
)


def references_document(message: str) -> bool:
    return bool(_DOCUMENT_REFERENCE.search(message))


def wants_summary(message: str) -> bool:
    return bool(_SUMMARY.search(message))


def detect_intent(message: str, has_documents: bool, force_web: bool = False) -> str:
    """Return 'document', 'realtime' or 'general'."""
    text = message.strip()
    if force_web:
        return REALTIME
    if not text or _SMALL_TALK.match(text) or _GENERAL_ONLY.search(text):
        return GENERAL

    realtime = bool(_REALTIME.search(text))
    doc_ref = references_document(text)

    if has_documents:
        if realtime and not doc_ref:
            return REALTIME
        return DOCUMENT
    if realtime:
        return REALTIME
    return GENERAL
