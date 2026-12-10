import io
import json

import pymupdf
import pytest
from docx import Document
from PIL import Image

import config
import main
from services import web_search


# ------------------------------------------------------------------ helpers


def make_pdf(pages: list[str]) -> bytes:
    doc = pymupdf.open()
    for text in pages:
        page = doc.new_page()
        page.insert_textbox(pymupdf.Rect(60, 60, 540, 780), text, fontsize=11)
    data = doc.tobytes()
    doc.close()
    return data


def make_docx(paragraphs: list[str]) -> bytes:
    doc = Document()
    for p in paragraphs:
        doc.add_paragraph(p)
    table = doc.add_table(rows=1, cols=2)
    table.rows[0].cells[0].text = "Region"
    table.rows[0].cells[1].text = "Revenue"
    buffer = io.BytesIO()
    doc.save(buffer)
    return buffer.getvalue()


def make_png() -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (200, 100), "white").save(buffer, format="PNG")
    return buffer.getvalue()


def parse_stream(response) -> list[dict]:
    return [json.loads(line) for line in response.text.splitlines() if line.strip()]


def upload(client, headers, name, data, conversation_id=None):
    form = {"conversation_id": conversation_id} if conversation_id else {}
    return client.post("/api/upload", headers=headers, files={"file": (name, data)}, data=form)


@pytest.fixture()
def fake_llm(monkeypatch):
    seen = {}

    async def fake_stream(messages, **_kwargs):
        seen["messages"] = messages
        for part in ["Revenue was ", "4.2 million dollars ", "[S1]."]:
            yield part

    monkeypatch.setattr(main.llm_service, "llm_configured", lambda: True)
    monkeypatch.setattr(main.llm_service, "stream_chat", fake_stream)
    monkeypatch.setattr(main.llm_service, "complete", lambda *a, **k: "acme corp revenue")
    return seen


# ------------------------------------------------------------------ auth


def test_register_login_me(client):
    r = client.post("/api/auth/register", json={"email": "Ada@Example.com", "password": "longenough1", "full_name": "Ada"})
    assert r.status_code == 201
    assert r.json()["user"]["email"] == "ada@example.com"

    assert client.post("/api/auth/register", json={"email": "ada@example.com", "password": "longenough1"}).status_code == 409

    login = client.post("/api/auth/login", json={"email": "ada@example.com", "password": "longenough1"})
    assert login.status_code == 200
    token = login.json()["token"]
    me = client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 200 and me.json()["user"]["full_name"] == "Ada"


def test_bad_credentials_and_validation(client):
    client.post("/api/auth/register", json={"email": "bob@example.com", "password": "longenough1"})
    assert client.post("/api/auth/login", json={"email": "bob@example.com", "password": "wrong-pass"}).status_code == 401
    assert client.post("/api/auth/register", json={"email": "not-an-email", "password": "longenough1"}).status_code == 422
    short = client.post("/api/auth/register", json={"email": "c@example.com", "password": "short"})
    assert short.status_code == 422 and "8 characters" in short.json()["detail"]


def test_login_throttle(client):
    client.post("/api/auth/register", json={"email": "t@example.com", "password": "longenough1"})
    statuses = [
        client.post("/api/auth/login", json={"email": "t@example.com", "password": "nope-nope"}).status_code
        for _ in range(8)
    ]
    assert statuses[0] == 401 and statuses[-1] == 429
    main.login_limiter._failures.clear()


def test_protected_routes_require_token(client):
    for method, path in [("get", "/api/conversations"), ("get", "/api/auth/me"), ("post", "/api/chat")]:
        assert getattr(client, method)(path).status_code == 401
    bad = client.get("/api/conversations", headers={"Authorization": "Bearer garbage"})
    assert bad.status_code == 401


# ------------------------------------------------------------------ google oauth


def test_google_not_configured_redirects_with_error(client):
    r = client.get("/api/auth/google", follow_redirects=False)
    assert r.status_code == 302 and "auth_error=" in r.headers["location"]
    assert client.get("/api/config").json()["google_enabled"] is False


def test_google_flow_end_to_end(client, monkeypatch):
    monkeypatch.setattr(config, "GOOGLE_CLIENT_ID", "cid")
    monkeypatch.setattr(config, "GOOGLE_CLIENT_SECRET", "secret")

    r = client.get("/api/auth/google", follow_redirects=False)
    assert r.status_code == 302
    location = r.headers["location"]
    assert location.startswith("https://accounts.google.com/o/oauth2/v2/auth?")
    assert "client_id=cid" in location and "response_type=code" in location
    state = dict(p.split("=", 1) for p in location.split("?", 1)[1].split("&"))["state"]
    assert "oauth_nonce" in r.cookies

    class FakeResponse:
        def __init__(self, status, payload):
            self.status_code, self._payload, self.text = status, payload, json.dumps(payload)

        def json(self):
            return self._payload

    class FakeClient:
        def __init__(self, *a, **k):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def post(self, url, data=None, **_):
            assert url == config.GOOGLE_TOKEN_URL and data["code"] == "abc" and data["grant_type"] == "authorization_code"
            return FakeResponse(200, {"access_token": "gtoken"})

        def get(self, url, headers=None, **_):
            assert url == config.GOOGLE_USERINFO_URL and headers["Authorization"] == "Bearer gtoken"
            return FakeResponse(
                200, {"email": "G.User@Example.com", "email_verified": True, "name": "G User", "picture": "https://x/y.png"}
            )

    monkeypatch.setattr(main.httpx, "Client", FakeClient)
    cb = client.get(f"/auth/google/callback?code=abc&state={state}", follow_redirects=False)
    assert cb.status_code == 302 and cb.headers["location"].startswith("/#token=")
    token = cb.headers["location"].split("token=", 1)[1]
    me = client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"}).json()["user"]
    assert me["email"] == "g.user@example.com" and me["auth_provider"] == "google" and me["avatar_url"] == "https://x/y.png"

    # Second sign-in updates the same user instead of duplicating it
    r2 = client.get("/api/auth/google", follow_redirects=False)
    state2 = dict(p.split("=", 1) for p in r2.headers["location"].split("?", 1)[1].split("&"))["state"]
    cb2 = client.get(f"/auth/google/callback?code=abc&state={state2}", follow_redirects=False)
    token2 = cb2.headers["location"].split("token=", 1)[1]
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {token2}"}).json()["user"]["id"] == me["id"]


def test_google_callback_rejects_bad_state(client, monkeypatch):
    monkeypatch.setattr(config, "GOOGLE_CLIENT_ID", "cid")
    monkeypatch.setattr(config, "GOOGLE_CLIENT_SECRET", "secret")
    r = client.get("/auth/google/callback?code=abc&state=forged", follow_redirects=False)
    assert r.status_code == 302 and "auth_error=" in r.headers["location"]
    denied = client.get("/auth/google/callback?error=access_denied", follow_redirects=False)
    assert "cancelled" in denied.headers["location"]


def test_google_signin_clears_preregistered_password(client, monkeypatch):
    monkeypatch.setattr(config, "GOOGLE_CLIENT_ID", "cid")
    monkeypatch.setattr(config, "GOOGLE_CLIENT_SECRET", "secret")
    client.post("/api/auth/register", json={"email": "victim@example.com", "password": "attacker-pass1"})

    class FR:
        def __init__(self, payload):
            self.status_code, self._p, self.text = 200, payload, ""

        def json(self):
            return self._p

    class FC:
        def __init__(self, *a, **k):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def post(self, *a, **k):
            return FR({"access_token": "t"})

        def get(self, *a, **k):
            return FR({"email": "victim@example.com", "email_verified": True, "name": "Victim"})

    monkeypatch.setattr(main.httpx, "Client", FC)
    r = client.get("/api/auth/google", follow_redirects=False)
    state = dict(p.split("=", 1) for p in r.headers["location"].split("?", 1)[1].split("&"))["state"]
    client.get(f"/auth/google/callback?code=c&state={state}", follow_redirects=False)
    login = client.post("/api/auth/login", json={"email": "victim@example.com", "password": "attacker-pass1"})
    assert login.status_code == 400


# ------------------------------------------------------------------ upload


def test_upload_validation(client, make_user, monkeypatch):
    h = make_user()
    assert upload(client, h, "malware.exe", b"MZ....").status_code == 415
    assert upload(client, h, "fake.pdf", b"this is not a pdf").status_code == 415
    assert upload(client, h, "empty.txt", b"").status_code == 422
    monkeypatch.setattr(main.config, "MAX_UPLOAD_BYTES", 100)
    assert upload(client, h, "big.txt", b"x" * 500).status_code == 413


def test_upload_pdf_docx_txt(client, make_user):
    h = make_user()
    pdf = make_pdf(
        [
            "Acme Corp quarterly report. Revenue for the third quarter reached 4.2 million dollars driven by cloud subscriptions.",
            "Risk factors. Supply chain disruption and currency volatility could reduce margins in the fourth quarter.",
        ]
    )
    r = upload(client, h, "report.pdf", pdf)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["document"]["pages"] == 2 and body["document"]["chunks"] >= 2
    conv_id = body["conversation"]["id"]
    assert body["conversation"]["active_document_name"] == "report.pdf"

    r2 = upload(client, h, "notes.docx", make_docx(["Meeting notes about hiring plans for next year."]), conv_id)
    assert r2.status_code == 201 and {d["filename"] for d in r2.json()["documents"]} == {"report.pdf", "notes.docx"}

    r3 = upload(client, h, "plain.txt", "Hindi aur English dono chalte hain.\n\nSecond paragraph here.".encode(), conv_id)
    assert r3.status_code == 201

    detail = client.get(f"/api/conversations/{conv_id}", headers=h).json()
    assert len(detail["documents"]) == 3


def test_scanned_pdf_without_ocr_is_rejected_then_ocr_works(client, make_user, monkeypatch):
    h = make_user()
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_image(pymupdf.Rect(50, 50, 300, 200), stream=make_png())
    scanned = doc.tobytes()
    r = upload(client, h, "scan.pdf", scanned)
    assert r.status_code == 422 and "OCR" in r.json()["detail"]

    from document_processing import extractor

    monkeypatch.setattr(extractor, "ocr_available", lambda: True)
    monkeypatch.setattr(
        extractor, "ocr_image_bytes", lambda data, name="": "Scanned invoice number 4471 total due 920 dollars"
    )
    ok = upload(client, h, "scan.pdf", scanned)
    assert ok.status_code == 201 and ok.json()["document"]["ocr_used"] is True


def test_reupload_replaces_document(client, make_user):
    h = make_user()
    first = upload(client, h, "a.txt", b"First version of the file with enough text to index.")
    conv_id = first.json()["conversation"]["id"]
    second = upload(client, h, "a.txt", b"Second version replaces the first one entirely and is longer.", conv_id)
    assert second.status_code == 201
    assert len(second.json()["documents"]) == 1


# ------------------------------------------------------------------ chat


def test_document_chat_streams_and_persists(client, make_user, fake_llm):
    h = make_user()
    pdf = make_pdf(
        [
            "Acme Corp quarterly report. Revenue for the third quarter reached 4.2 million dollars driven by cloud subscriptions.",
            "Risk factors. Supply chain disruption and currency volatility could reduce margins in the fourth quarter.",
        ]
    )
    conv_id = upload(client, h, "report.pdf", pdf).json()["conversation"]["id"]

    r = client.post("/api/chat", headers=h, json={"conversation_id": conv_id, "message": "What was the third quarter revenue?"})
    assert r.status_code == 200
    events = parse_stream(r)
    kinds = [e["type"] for e in events]
    assert kinds[0] == "meta" and "sources" in kinds and kinds[-1] == "done"
    meta = events[0]
    assert meta["intent"] == "document" and meta["conversation_id"] == conv_id
    sources = next(e for e in events if e["type"] == "sources")["sources"]
    assert sources[0]["filename"] == "report.pdf" and sources[0]["page"] == 1 and 0 < sources[0]["score"] <= 1
    answer = "".join(e["text"] for e in events if e["type"] == "token")
    assert answer == "Revenue was 4.2 million dollars [S1]."

    system_prompt = fake_llm["messages"][0]["content"]
    user_prompt = fake_llm["messages"][-1]["content"]
    assert "ONLY the numbered excerpts" in system_prompt and "[S1] report.pdf, page 1" in user_prompt

    detail = client.get(f"/api/conversations/{conv_id}", headers=h).json()
    assert [m["role"] for m in detail["messages"]] == ["user", "assistant"]
    assert detail["messages"][1]["intent"] == "document" and detail["messages"][1]["sources"][0]["page"] == 1
    assert detail["conversation"]["title"] == "report"  # upload-first threads keep the filename


def test_retrieval_picks_the_right_page(client, make_user, fake_llm):
    h = make_user()
    pdf = make_pdf(
        [
            "Introduction. This handbook describes onboarding for new engineers and the tools they receive.",
            "Security policy. Passwords must be rotated every ninety days and stored in the approved vault.",
            "Holiday calendar. The office closes for Diwali and for the winter break in late December.",
        ]
    )
    conv_id = upload(client, h, "handbook.pdf", pdf).json()["conversation"]["id"]
    r = client.post("/api/chat", headers=h, json={"conversation_id": conv_id, "message": "How often must passwords be rotated?"})
    sources = next(e for e in parse_stream(r) if e["type"] == "sources")["sources"]
    assert sources[0]["page"] == 2


def test_general_chat_without_documents(client, make_user, fake_llm):
    h = make_user()
    r = client.post("/api/chat", headers=h, json={"message": "Explain recursion in one sentence."})
    events = parse_stream(r)
    assert events[0]["intent"] == "general" and not any(e["type"] == "sources" for e in events)
    assert fake_llm["messages"][0]["role"] == "system"
    assert events[0]["title"] == "Explain recursion in one sentence."


def test_realtime_chat_uses_search_results(client, make_user, fake_llm, monkeypatch):
    results = [
        {"title": "Acme news", "url": "https://news.example.com/a", "snippet": "Acme shares rose 4 percent.", "domain": "news.example.com"},
        {"title": "Acme profile", "url": "https://example.org/b", "snippet": "Acme is a cloud company.", "domain": "example.org"},
    ]
    monkeypatch.setattr(web_search, "search_web", lambda q, limit=None: results)
    h = make_user()
    r = client.post("/api/chat", headers=h, json={"message": "What is the latest news about Acme today?"})
    events = parse_stream(r)
    assert events[0]["intent"] == "realtime"
    sources = next(e for e in events if e["type"] == "sources")["sources"]
    assert sources[0]["kind"] == "web" and sources[0]["url"] == "https://news.example.com/a"
    assert "Search results" in fake_llm["messages"][-1]["content"]


def test_web_search_toggle_forces_realtime(client, make_user, fake_llm, monkeypatch):
    monkeypatch.setattr(web_search, "search_web", lambda q, limit=None: [])
    h = make_user()
    r = client.post("/api/chat", headers=h, json={"message": "Tell me about octopuses", "web_search": True})
    events = parse_stream(r)
    assert events[0]["intent"] == "realtime"
    assert any(e["type"] == "status" and "general knowledge" in e["text"] for e in events)


def test_search_failure_falls_back_gracefully(client, make_user, fake_llm, monkeypatch):
    def boom(q, limit=None):
        raise web_search.SearchError("down")

    monkeypatch.setattr(web_search, "search_web", boom)
    h = make_user()
    events = parse_stream(client.post("/api/chat", headers=h, json={"message": "latest weather news", "web_search": True}))
    assert events[-1]["type"] == "done" and any(e["type"] == "token" for e in events)


def test_llm_error_event_and_no_empty_assistant_message(client, make_user, monkeypatch):
    async def failing(messages, **_):
        raise main.llm_service.LLMError("Groq rate limit reached.")
        yield  # pragma: no cover

    monkeypatch.setattr(main.llm_service, "llm_configured", lambda: True)
    monkeypatch.setattr(main.llm_service, "stream_chat", failing)
    h = make_user()
    r = client.post("/api/chat", headers=h, json={"message": "hello there friend"})
    events = parse_stream(r)
    assert any(e["type"] == "error" and "rate limit" in e["message"] for e in events)
    conv_id = events[0]["conversation_id"]
    detail = client.get(f"/api/conversations/{conv_id}", headers=h).json()
    assert [m["role"] for m in detail["messages"]] == ["user"]


def test_offline_mode_returns_passages(client, make_user):
    h = make_user()
    conv_id = upload(client, h, "n.txt", b"The warranty period for the device is twenty four months from purchase.").json()["conversation"]["id"]
    r = client.post("/api/chat", headers=h, json={"conversation_id": conv_id, "message": "How long is the warranty period?"})
    events = parse_stream(r)
    text = "".join(e["text"] for e in events if e["type"] == "token")
    assert "GROQ_API_KEY" in text and "warranty" in text.lower()


def test_missing_document_reference_hint(client, make_user, fake_llm):
    h = make_user()
    client.post("/api/chat", headers=h, json={"message": "Summarize the attached pdf"})
    assert "none is attached" in fake_llm["messages"][0]["content"]


# ------------------------------------------------------------------ conversations CRUD and isolation


def test_conversation_crud_search_and_isolation(client, make_user, fake_llm):
    a, b = make_user(), make_user()
    created = client.post("/api/conversations", headers=a, json={}).json()["conversation"]
    cid = created["id"]
    assert created["title"] == "New thread"

    renamed = client.patch(f"/api/conversations/{cid}", headers=a, json={"title": "  Budget review  "})
    assert renamed.json()["conversation"]["title"] == "Budget review"
    assert client.patch(f"/api/conversations/{cid}", headers=a, json={"title": ""}).status_code == 422

    client.post("/api/chat", headers=a, json={"conversation_id": cid, "message": "zebra crossing rules"})
    found_by_message = client.get("/api/conversations", headers=a, params={"q": "zebra"}).json()["conversations"]
    found_by_title = client.get("/api/conversations", headers=a, params={"q": "budget"}).json()["conversations"]
    assert [c["id"] for c in found_by_message] == [cid] == [c["id"] for c in found_by_title]
    assert client.get("/api/conversations", headers=a, params={"q": "100%_"}).json()["conversations"] == []

    # user B can neither see nor touch it
    assert client.get("/api/conversations", headers=b).json()["conversations"] == []
    assert client.get(f"/api/conversations/{cid}", headers=b).status_code == 404
    assert client.patch(f"/api/conversations/{cid}", headers=b, json={"title": "x"}).status_code == 404
    assert client.delete(f"/api/conversations/{cid}", headers=b).status_code == 404
    assert client.post("/api/chat", headers=b, json={"conversation_id": cid, "message": "hi"}).status_code == 404

    assert client.delete(f"/api/conversations/{cid}", headers=a).status_code == 204
    assert client.get(f"/api/conversations/{cid}", headers=a).status_code == 404


def test_delete_conversation_cascades_chunks_and_messages(client, make_user, fake_llm):
    from sqlalchemy import func, select

    from database import SessionLocal
    from models import DocumentChunk, Message

    h = make_user()
    conv_id = upload(client, h, "n.txt", b"Some text that will be indexed into chunks for the test.").json()["conversation"]["id"]
    client.post("/api/chat", headers=h, json={"conversation_id": conv_id, "message": "what does it say about text?"})
    client.delete(f"/api/conversations/{conv_id}", headers=h)
    with SessionLocal() as db:
        assert db.scalar(select(func.count(DocumentChunk.id)).where(DocumentChunk.conversation_id == conv_id)) == 0
        assert db.scalar(select(func.count(Message.id)).where(Message.conversation_id == conv_id)) == 0


def test_delete_single_document(client, make_user):
    h = make_user()
    first = upload(client, h, "one.txt", b"Alpha document content that is long enough to be indexed.")
    cid = first.json()["conversation"]["id"]
    upload(client, h, "two.txt", b"Beta document content that is also long enough to be indexed.", cid)
    r = client.delete(f"/api/conversations/{cid}/documents", headers=h, params={"filename": "two.txt"})
    assert r.status_code == 200 and [d["filename"] for d in r.json()["documents"]] == ["one.txt"]
    assert r.json()["conversation"]["active_document_name"] == "one.txt"
    assert client.delete(f"/api/conversations/{cid}/documents", headers=h, params={"filename": "nope.txt"}).status_code == 404


# ------------------------------------------------------------------ static + misc


def test_frontend_and_headers(client):
    r = client.get("/")
    assert r.status_code == 200 and "text/html" in r.headers["content-type"]
    assert "script-src 'self'" in r.headers["content-security-policy"]
    assert r.headers["x-content-type-options"] == "nosniff"
    assert client.get("/api/health").json() == {"status": "ok"}


def test_ddg_parser():
    markup = """
    <div class="result results_links results_links_deep web-result">
      <h2 class="result__title"><a rel="nofollow" class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.com%2Fpage%3Fa%3D1&amp;rut=abc">Example <b>Page</b></a></h2>
      <a class="result__snippet" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.com">A &amp; B snippet with <b>bold</b> text</a>
    </div>
    <div class="result result--ad"><a class="result__a" href="https://duckduckgo.com/y.js?ad=1">Sponsored</a></div>
    <div class="result results_links"><a class="result__a" href="https://direct.org/x">Direct</a><a class="result__snippet">Plain</a></div>
    """
    parsed = web_search.parse_duckduckgo(markup, 5)
    assert [r["url"] for r in parsed] == ["https://example.com/page?a=1", "https://direct.org/x"]
    assert parsed[0]["title"] == "Example Page" and parsed[0]["snippet"] == "A & B snippet with bold text"
