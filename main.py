"""Dociqen AI - FastAPI server.

Serves the REST API and the static frontend from a single origin
(default http://localhost:8000).
"""
from __future__ import annotations

import json
import logging
import os
import re
from contextlib import asynccontextmanager
from typing import Any, Optional
from urllib.parse import quote, urlencode

import httpx
import uvicorn
from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, Request, Response, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import delete, exists, func, or_, select
from sqlalchemy.orm import Session

import config
from database import SessionLocal, get_db, init_db
from document_processing import ExtractionError, chunk_pages, extract_document, sniff_matches
from document_processing.ocr import ocr_available
from models import Conversation, DocumentChunk, Message, User, utcnow
from retrieval import embed_texts, search, spread, to_bytes
from security import (
    create_access_token,
    create_oauth_state,
    get_current_user,
    hash_password,
    login_limiter,
    password_problem,
    verify_oauth_state,
    verify_password,
)
from services import llm_service, prompts, web_search
from services.intent_detection import DOCUMENT, GENERAL, REALTIME, detect_intent, references_document, wants_summary

logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"), format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("dociqen")

DEFAULT_TITLE = "New thread"


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    if not config.GROQ_API_KEY:
        log.warning("GROQ_API_KEY is not set: chat will fall back to extractive answers.")
    yield


app = FastAPI(title=config.APP_NAME, version="2.0.0", lifespan=lifespan, docs_url="/api/docs", redoc_url=None, openapi_url="/api/openapi.json")

CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: https:; "
    "font-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'"
)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    path = request.url.path
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "same-origin")
    if not path.startswith("/api/docs"):
        response.headers.setdefault("Content-Security-Policy", CSP)
    if path.startswith("/vendor/"):
        response.headers.setdefault("Cache-Control", "public, max-age=604800")
    elif not path.startswith("/api/"):
        response.headers.setdefault("Cache-Control", "no-cache")
    return response


@app.exception_handler(RequestValidationError)
async def validation_handler(_request: Request, exc: RequestValidationError):
    first = exc.errors()[0] if exc.errors() else {}
    location = [str(p) for p in first.get("loc", [])]
    if "email" in location:
        message = "Enter a valid email address."
    elif "message" in location:
        message = "Message must be between 1 and 8,000 characters."
    elif "title" in location:
        message = "Title must be between 1 and 120 characters."
    else:
        message = str(first.get("msg", "Invalid request.")).removeprefix("Value error, ")
    return JSONResponse(status_code=422, content={"detail": message})


# ---------------------------------------------------------------- schemas


class RegisterIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=200)
    full_name: str = Field(default="", max_length=120)


class LoginIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=200)


class ChatIn(BaseModel):
    conversation_id: Optional[str] = None
    message: str = Field(min_length=1, max_length=8000)
    web_search: bool = False


class RenameIn(BaseModel):
    title: str = Field(min_length=1, max_length=120)


class ConversationCreateIn(BaseModel):
    title: Optional[str] = Field(default=None, max_length=120)


# ---------------------------------------------------------------- serializers


def iso(value) -> str:
    return value.isoformat() + "Z"


def user_out(user: User) -> dict[str, Any]:
    return {
        "id": user.id,
        "email": user.email,
        "full_name": user.full_name,
        "avatar_url": user.avatar_url,
        "auth_provider": user.auth_provider,
        "created_at": iso(user.created_at),
    }


def conversation_out(conv: Conversation) -> dict[str, Any]:
    return {
        "id": conv.id,
        "title": conv.title,
        "active_document_name": conv.active_document_name,
        "created_at": iso(conv.created_at),
        "updated_at": iso(conv.updated_at),
    }


def message_out(message: Message) -> dict[str, Any]:
    return {
        "id": message.id,
        "role": message.role,
        "content": message.content,
        "intent": message.intent,
        "sources": message.sources or [],
        "created_at": iso(message.created_at),
    }


def documents_out(db: Session, conversation_id: str) -> list[dict[str, Any]]:
    rows = db.execute(
        select(
            DocumentChunk.filename,
            func.count(DocumentChunk.id),
            func.max(DocumentChunk.page_number),
        )
        .where(DocumentChunk.conversation_id == conversation_id)
        .group_by(DocumentChunk.filename)
        .order_by(func.min(DocumentChunk.id))
    ).all()
    return [{"filename": name, "chunks": count, "pages": pages} for name, count, pages in rows]


def get_owned_conversation(db: Session, user: User, conversation_id: str) -> Conversation:
    conv = db.scalar(
        select(Conversation).where(Conversation.id == conversation_id, Conversation.user_id == user.id)
    )
    if conv is None:
        raise HTTPException(status_code=404, detail="Conversation not found.")
    return conv


def make_title(message: str) -> str:
    text = re.sub(r"\s+", " ", message).strip()
    if len(text) <= 60:
        return text or DEFAULT_TITLE
    cut = text[:60].rsplit(" ", 1)[0] or text[:60]
    return cut.rstrip(",.;:- ") + "..."


def escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


# ---------------------------------------------------------------- public config


@app.get("/api/config")
def public_config():
    return {
        "google_enabled": bool(config.GOOGLE_CLIENT_ID and config.GOOGLE_CLIENT_SECRET),
        "llm_configured": llm_service.llm_configured(),
        "ocr_available": ocr_available(),
        "max_upload_mb": config.MAX_UPLOAD_BYTES // (1024 * 1024),
        "allowed_extensions": sorted(config.ALLOWED_EXTENSIONS),
    }


@app.get("/api/health")
def health():
    return {"status": "ok"}


# ---------------------------------------------------------------- email / password auth


@app.post("/api/auth/register", status_code=201)
def register(body: RegisterIn, db: Session = Depends(get_db)):
    email = body.email.lower()
    problem = password_problem(body.password)
    if problem:
        raise HTTPException(status_code=422, detail=problem)
    if db.scalar(select(User).where(User.email == email)):
        raise HTTPException(status_code=409, detail="An account with this email already exists.")
    name = body.full_name.strip() or email.split("@")[0]
    user = User(email=email, full_name=name, hashed_password=hash_password(body.password), auth_provider="local")
    db.add(user)
    db.commit()
    return {"token": create_access_token(user.id), "user": user_out(user)}


@app.post("/api/auth/login")
def login(body: LoginIn, request: Request, db: Session = Depends(get_db)):
    email = body.email.lower()
    key = f"{request.client.host if request.client else 'unknown'}:{email}"
    if login_limiter.blocked(key):
        raise HTTPException(status_code=429, detail="Too many failed attempts. Try again in a few minutes.")
    user = db.scalar(select(User).where(User.email == email))
    if user is not None and user.hashed_password is None:
        raise HTTPException(status_code=400, detail="This account uses Google sign-in. Use Continue with Google.")
    if user is None or not verify_password(body.password, user.hashed_password):
        login_limiter.record_failure(key)
        raise HTTPException(status_code=401, detail="Incorrect email or password.")
    login_limiter.reset(key)
    return {"token": create_access_token(user.id), "user": user_out(user)}


@app.get("/api/auth/me")
def me(user: User = Depends(get_current_user)):
    return {"user": user_out(user)}


# ---------------------------------------------------------------- Google OAuth 2.0


def _auth_error_redirect(message: str) -> RedirectResponse:
    response = RedirectResponse(f"/#auth_error={quote(message)}", status_code=302)
    response.delete_cookie("oauth_nonce", path="/")
    return response


@app.get("/api/auth/google")
def google_login():
    if not (config.GOOGLE_CLIENT_ID and config.GOOGLE_CLIENT_SECRET):
        return _auth_error_redirect("Google sign-in is not configured on this server.")
    state, nonce = create_oauth_state()
    params = {
        "client_id": config.GOOGLE_CLIENT_ID,
        "redirect_uri": config.GOOGLE_REDIRECT_URI,
        "response_type": "code",
        "scope": "openid email profile",
        "state": state,
        "access_type": "online",
        "prompt": "select_account",
    }
    response = RedirectResponse(f"{config.GOOGLE_AUTH_URL}?{urlencode(params)}", status_code=302)
    response.set_cookie(
        "oauth_nonce",
        nonce,
        max_age=600,
        httponly=True,
        samesite="lax",
        secure=config.BASE_URL.startswith("https://"),
        path="/",
    )
    return response


@app.get("/auth/google/callback")
def google_callback(
    request: Request,
    code: Optional[str] = None,
    state: Optional[str] = None,
    error: Optional[str] = None,
    db: Session = Depends(get_db),
):
    if error:
        return _auth_error_redirect("Google sign-in was cancelled." if error == "access_denied" else f"Google sign-in failed: {error}")
    if not code or not state or not verify_oauth_state(state, request.cookies.get("oauth_nonce")):
        return _auth_error_redirect("Sign-in session expired or was invalid. Please try again.")

    try:
        with httpx.Client(timeout=httpx.Timeout(15.0, connect=8.0)) as client:
            token_response = client.post(
                config.GOOGLE_TOKEN_URL,
                data={
                    "code": code,
                    "client_id": config.GOOGLE_CLIENT_ID,
                    "client_secret": config.GOOGLE_CLIENT_SECRET,
                    "redirect_uri": config.GOOGLE_REDIRECT_URI,
                    "grant_type": "authorization_code",
                },
            )
            if token_response.status_code != 200:
                log.warning("Google token exchange failed: %s %s", token_response.status_code, token_response.text[:300])
                return _auth_error_redirect("Google rejected the sign-in request. Check the OAuth client settings.")
            access_token = token_response.json().get("access_token")
            if not access_token:
                return _auth_error_redirect("Google did not return an access token.")
            profile_response = client.get(
                config.GOOGLE_USERINFO_URL, headers={"Authorization": f"Bearer {access_token}"}
            )
            if profile_response.status_code != 200:
                return _auth_error_redirect("Could not read your Google profile.")
            profile = profile_response.json()
    except (httpx.HTTPError, ValueError):
        return _auth_error_redirect("Could not reach Google. Please try again.")

    email = (profile.get("email") or "").lower()
    if not email or not profile.get("email_verified", False):
        return _auth_error_redirect("Your Google account does not have a verified email address.")

    user = db.scalar(select(User).where(User.email == email))
    if user is None:
        user = User(
            email=email,
            full_name=profile.get("name") or email.split("@")[0],
            hashed_password=None,
            auth_provider="google",
            avatar_url=profile.get("picture"),
        )
        db.add(user)
    else:
        # A verified Google identity owns this address. Dropping any local password closes
        # the pre-registration takeover path (someone registering a victim's email first).
        user.auth_provider = "google"
        user.hashed_password = None
        if profile.get("picture"):
            user.avatar_url = profile["picture"]
        if not user.full_name and profile.get("name"):
            user.full_name = profile["name"]
    db.commit()

    response = RedirectResponse(f"/#token={create_access_token(user.id)}", status_code=302)
    response.delete_cookie("oauth_nonce", path="/")
    return response


# ---------------------------------------------------------------- conversations


@app.get("/api/conversations")
def list_conversations(
    q: Optional[str] = Query(default=None, max_length=200),
    limit: int = Query(default=200, ge=1, le=500),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    stmt = select(Conversation).where(Conversation.user_id == user.id)
    if q and q.strip():
        like = f"%{escape_like(q.strip())}%"
        message_match = exists().where(
            Message.conversation_id == Conversation.id, Message.content.ilike(like, escape="\\")
        )
        stmt = stmt.where(or_(Conversation.title.ilike(like, escape="\\"), message_match))
    rows = db.scalars(stmt.order_by(Conversation.updated_at.desc()).limit(limit)).all()
    return {"conversations": [conversation_out(c) for c in rows]}


@app.post("/api/conversations", status_code=201)
def create_conversation(
    body: ConversationCreateIn,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    title = (body.title or "").strip() or DEFAULT_TITLE
    conv = Conversation(user_id=user.id, title=title)
    db.add(conv)
    db.commit()
    return {"conversation": conversation_out(conv)}


@app.get("/api/conversations/{conversation_id}")
def get_conversation(
    conversation_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)
):
    conv = get_owned_conversation(db, user, conversation_id)
    return {
        "conversation": conversation_out(conv),
        "messages": [message_out(m) for m in conv.messages],
        "documents": documents_out(db, conv.id),
    }


@app.patch("/api/conversations/{conversation_id}")
def rename_conversation(
    conversation_id: str,
    body: RenameIn,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    conv = get_owned_conversation(db, user, conversation_id)
    title = re.sub(r"\s+", " ", body.title).strip()
    if not title:
        raise HTTPException(status_code=422, detail="Title cannot be empty.")
    conv.title = title
    db.commit()
    return {"conversation": conversation_out(conv)}


@app.delete("/api/conversations/{conversation_id}", status_code=204)
def delete_conversation(
    conversation_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)
):
    conv = get_owned_conversation(db, user, conversation_id)
    db.delete(conv)
    db.commit()
    return Response(status_code=204)


@app.delete("/api/conversations/{conversation_id}/documents")
def delete_document(
    conversation_id: str,
    filename: str = Query(min_length=1, max_length=255),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    conv = get_owned_conversation(db, user, conversation_id)
    result = db.execute(
        delete(DocumentChunk).where(
            DocumentChunk.conversation_id == conv.id, DocumentChunk.filename == filename
        )
    )
    if not result.rowcount:
        raise HTTPException(status_code=404, detail="Document not found in this thread.")
    remaining = documents_out(db, conv.id)
    conv.active_document_name = remaining[-1]["filename"] if remaining else None
    db.commit()
    return {"conversation": conversation_out(conv), "documents": remaining}


# ---------------------------------------------------------------- upload


def _clean_filename(raw: str) -> str:
    name = os.path.basename((raw or "").replace("\\", "/"))
    name = re.sub(r"[\x00-\x1f\x7f]", "", name).strip()
    if len(name) > 120:
        stem, ext = os.path.splitext(name)
        name = stem[: 120 - len(ext)] + ext
    return name


@app.post("/api/upload", status_code=201)
def upload(
    file: UploadFile = File(...),
    conversation_id: Optional[str] = Form(default=None),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    filename = _clean_filename(file.filename or "")
    extension = os.path.splitext(filename)[1].lower()
    if not filename or extension not in config.ALLOWED_EXTENSIONS:
        allowed = ", ".join(sorted(config.ALLOWED_EXTENSIONS))
        raise HTTPException(status_code=415, detail=f"Unsupported file type. Allowed: {allowed}.")

    data = file.file.read(config.MAX_UPLOAD_BYTES + 1)
    if len(data) > config.MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail=f"File exceeds the {config.MAX_UPLOAD_BYTES // (1024 * 1024)} MB limit.")
    if not data:
        raise HTTPException(status_code=422, detail="The file is empty.")
    if not sniff_matches(extension, data[:4096]):
        raise HTTPException(status_code=415, detail=f"The file content does not look like a valid {extension} file.")

    if conversation_id:
        conv = get_owned_conversation(db, user, conversation_id)
    else:
        conv = Conversation(user_id=user.id, title=os.path.splitext(filename)[0][:120] or DEFAULT_TITLE)
        db.add(conv)
        db.flush()

    existing = {d["filename"] for d in documents_out(db, conv.id)}
    if filename not in existing and len(existing) >= config.MAX_DOCS_PER_THREAD:
        raise HTTPException(status_code=409, detail=f"A thread can hold up to {config.MAX_DOCS_PER_THREAD} documents.")

    try:
        extraction = extract_document(data, filename)
    except ExtractionError as exc:
        db.rollback()
        raise HTTPException(status_code=422, detail=str(exc))

    chunks = chunk_pages([(p.page_number, p.text) for p in extraction.pages])
    if not chunks:
        db.rollback()
        raise HTTPException(status_code=422, detail="No readable text was found in this file.")

    try:
        vectors = embed_texts([c.text for c in chunks])
    except RuntimeError as exc:
        db.rollback()
        raise HTTPException(status_code=500, detail=str(exc))

    # Re-uploading the same filename replaces the previous version.
    db.execute(
        delete(DocumentChunk).where(
            DocumentChunk.conversation_id == conv.id, DocumentChunk.filename == filename
        )
    )
    db.add_all(
        DocumentChunk(
            conversation_id=conv.id,
            filename=filename,
            page_number=c.page_number,
            chunk_index=c.chunk_index,
            text=c.text,
            embedding=to_bytes(vectors[i]),
        )
        for i, c in enumerate(chunks)
    )
    conv.active_document_name = filename
    conv.updated_at = utcnow()
    db.commit()

    return {
        "conversation": conversation_out(conv),
        "document": {
            "filename": filename,
            "pages": len(extraction.pages),
            "chunks": len(chunks),
            "ocr_used": extraction.ocr_used,
        },
        "documents": documents_out(db, conv.id),
        "warnings": extraction.warnings,
    }


# ---------------------------------------------------------------- chat


def event(payload: dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False) + "\n"


def prepare_document_context(conversation_id: str, message: str) -> tuple[str, list[dict]]:
    with SessionLocal() as db:
        chunks = db.scalars(select(DocumentChunk).where(DocumentChunk.conversation_id == conversation_id)).all()
        if not chunks:
            return "", []
        hits = spread(message, chunks, 12) if wants_summary(message) else search(message, chunks)
        return prompts.format_document_context(hits)


def offline_answer(intent: str, message: str, sources: list[dict]) -> str:
    """Used when GROQ_API_KEY is missing: still useful, never silent."""
    notice = "The language model is not configured (set `GROQ_API_KEY` in `.env`)."
    if intent == DOCUMENT and sources:
        lines = [f"{notice} Here are the most relevant passages from your documents:\n"]
        for s in sources[:4]:
            snippet = re.sub(r"\s+", " ", s["snippet"]).strip()
            lines.append(f"> {snippet}  \n> **{s['filename']}**, page {s['page']} [S{s['id']}]\n")
        return "\n".join(lines)
    if intent == REALTIME and sources:
        lines = [f"{notice} Here are the top live results:\n"]
        for s in sources[:5]:
            lines.append(f"- [{s['title']}]({s['url']}) [S{s['id']}]  \n  {s['snippet']}")
        return "\n".join(lines)
    return f"{notice} Add your key and restart the server to enable answers."


def persist_assistant(conversation_id: str, text: str, intent: str, sources: list[dict]) -> int:
    with SessionLocal() as db:
        message = Message(
            conversation_id=conversation_id, role="assistant", content=text, intent=intent, sources=sources or None
        )
        db.add(message)
        conv = db.get(Conversation, conversation_id)
        if conv is not None:
            conv.updated_at = utcnow()
        db.commit()
        return message.id


@app.post("/api/chat")
async def chat(body: ChatIn, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    message = body.message.strip()
    if not message:
        raise HTTPException(status_code=422, detail="Message cannot be empty.")

    if body.conversation_id:
        conv = get_owned_conversation(db, user, body.conversation_id)
    else:
        conv = Conversation(user_id=user.id, title=DEFAULT_TITLE)
        db.add(conv)
        db.flush()

    if conv.title == DEFAULT_TITLE:
        conv.title = make_title(message)
    user_message = Message(conversation_id=conv.id, role="user", content=message)
    db.add(user_message)
    conv.updated_at = utcnow()
    db.flush()

    has_documents = bool(
        db.scalar(select(func.count(DocumentChunk.id)).where(DocumentChunk.conversation_id == conv.id))
    )
    history_rows = db.scalars(
        select(Message).where(Message.conversation_id == conv.id, Message.id < user_message.id).order_by(Message.id)
    ).all()
    history = prompts.history_messages(history_rows)
    intent = detect_intent(message, has_documents, force_web=body.web_search)
    missing_document = intent == GENERAL and not has_documents and references_document(message)
    db.commit()

    conversation_id, title, user_message_id = conv.id, conv.title, user_message.id

    async def stream():
        collected: list[str] = []
        sources: list[dict] = []
        saved = False
        active_intent = intent
        try:
            yield event(
                {
                    "type": "meta",
                    "conversation_id": conversation_id,
                    "title": title,
                    "intent": active_intent,
                    "user_message_id": user_message_id,
                }
            )
            system = prompts.general_system(missing_document)
            user_content = message

            if active_intent == DOCUMENT:
                yield event({"type": "status", "text": "Reading your documents"})
                context, sources = await run_in_threadpool(prepare_document_context, conversation_id, message)
                if sources:
                    system = prompts.document_system()
                    user_content = f"Document excerpts:\n\n{context}\n\nQuestion: {message}"
                else:
                    active_intent = GENERAL

            elif active_intent == REALTIME:
                yield event({"type": "status", "text": "Searching the web"})
                query = await run_in_threadpool(web_search.synthesize_query, message, history)
                yield event({"type": "status", "text": f"Searching: {query}"})
                results: list[dict] = []
                try:
                    results = await run_in_threadpool(web_search.search_web, query)
                except web_search.SearchError as exc:
                    log.warning("Live search failed: %s", exc)
                if results:
                    context, sources = prompts.format_web_context(results)
                    system = prompts.realtime_system()
                    user_content = f"Search query: {query}\n\nSearch results:\n\n{context}\n\nQuestion: {message}"
                else:
                    yield event({"type": "status", "text": "Live search returned nothing; answering from general knowledge"})
                    system = prompts.general_system() + (
                        " Live web search was unavailable. Answer from your own knowledge and state clearly "
                        "that the information may be out of date."
                    )

            if sources:
                yield event({"type": "sources", "sources": sources})
            if active_intent != intent:
                yield event({"type": "intent", "intent": active_intent})

            if not llm_service.llm_configured():
                text = offline_answer(active_intent, message, sources)
                collected.append(text)
                yield event({"type": "token", "text": text})
            else:
                messages = [{"role": "system", "content": system}, *history, {"role": "user", "content": user_content}]
                try:
                    async for delta in llm_service.stream_chat(messages):
                        collected.append(delta)
                        yield event({"type": "token", "text": delta})
                except llm_service.LLMError as exc:
                    yield event({"type": "error", "message": str(exc)})

            text = "".join(collected).strip()
            if text:
                message_id = await run_in_threadpool(persist_assistant, conversation_id, text, active_intent, sources)
                saved = True
                yield event({"type": "done", "message_id": message_id})
            else:
                yield event({"type": "done", "message_id": None})
        finally:
            # Client pressed Stop (or disconnected): keep whatever was generated so far.
            text = "".join(collected).strip()
            if text and not saved:
                try:
                    persist_assistant(conversation_id, text, active_intent, sources)
                except Exception:  # pragma: no cover - never mask cancellation
                    log.exception("Could not persist partial answer")

    return StreamingResponse(
        stream(),
        media_type="application/x-ndjson",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# ---------------------------------------------------------------- static frontend (must be last)

app.mount("/", StaticFiles(directory=str(config.FRONTEND_DIR), html=True), name="frontend")


if __name__ == "__main__":
    _default_host = "0.0.0.0" if os.getenv("RENDER") else "127.0.0.1"
    uvicorn.run("main:app", host=os.getenv("HOST", _default_host), port=int(os.getenv("PORT", "8000")), reload=False)
