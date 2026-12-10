# Dociqen AI

Document intelligence workspace: upload PDFs, Word files, text and scans, then ask questions and get
answers that cite the page they came from. FastAPI backend, SQLite storage, a dependency-light
HTML/CSS/vanilla JS frontend served from the same origin.

## Quick start

Windows (PowerShell or cmd):

```powershell
cd Dociqen_AI
.\run.bat
```

macOS / Linux:

```bash
cd dociqen_ai && ./run.sh
```

Both scripts create `.venv`, install `requirements.txt`, copy `.env.example` to `.env` on first run, and start
the server at **http://localhost:8000**. Open it, create an account, and add `GROQ_API_KEY` to `.env`
(then restart) for full answers. Manual start:

```bash
python -m venv .venv && source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python main.py                                           # or: uvicorn main:app --port 8000
```

Python 3.11+ is recommended. The project was built and tested on Python 3.13 with FastAPI 0.165,
SQLAlchemy 2.1, PyMuPDF 2.1, Pillow 13 and bcrypt 4.0.1 (pinned: newer bcrypt breaks Passlib 1.7.4).

## What works without any keys

| Feature | Needs |
|---|---|
| Register, sign in, threads, history, themes | nothing |
| Upload PDF (text), DOCX, TXT; search; citations | nothing (answers show matching passages) |
| Written answers, summaries | `GROQ_API_KEY` |
| Scanned PDFs and PNG/JPG | `OCR_SPACE_API_KEY`, or `OCR_PROVIDER=tesseract` |
| Continue with Google | `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET` |
| Live web search | nothing (DuckDuckGo HTML) or `TAVILY_API_KEY` (more reliable) |
| Voice input and read-aloud | nothing on the server; a browser with speech support (see Voice) |

## Google sign-in setup

1. Google Cloud Console, APIs and Services, Credentials, create an **OAuth client ID** of type *Web application*.
2. Add the authorised redirect URI `http://localhost:8000/auth/google/callback`
   (use your real `BASE_URL` in production, over HTTPS).
3. Put the client ID and secret in `.env` and restart.

Flow: `GET /api/auth/google` redirects to Google with a signed `state` plus a matching httpOnly cookie.
`GET /auth/google/callback` verifies both, exchanges the code at `https://oauth2.googleapis.com/token`,
reads the profile from the UserInfo API, creates or updates the user, signs a JWT and redirects to
`/#token=...`. The token travels in the URL fragment (never sent to servers or logged) and the client
removes it from the address bar immediately.

If someone had registered a password for an email address before its real owner signed in with Google,
the stored password is cleared at that moment, so a pre-registered password cannot be used to take over
the Google-verified account.

## Project layout

```
main.py                    API routes, chat orchestration, static frontend
config.py  database.py  models.py  security.py
services/
  intent_detection.py      document | realtime | general routing
  llm_service.py           Groq streaming + blocking client
  web_search.py            query synthesis, Tavily / DuckDuckGo
  prompts.py               grounded prompts and context assembly
document_processing/
  extractor.py             PDF (PyMuPDF), DOCX, TXT, images; OCR fallback per scanned page
  ocr.py                   OCR.space or Tesseract
  cleaner.py  chunker.py
retrieval/
  embeddings.py            hashed TF vectors (default) or sentence-transformers
  semantic_search.py       cosine search with per-thread IDF re-weighting
frontend/                  index.html, styles.css, script.js (UI, voice input and output), theme-boot.js,
                           vendor/ (self-hosted scripts and fonts)
tests/                     pytest suite (26 tests)
```

## Interface design

The interface uses a "pine-ink" design system: a deep pine-ink sidebar, a pale paper-green canvas, a single pine accent, and a highlighter amber reserved for citations. All colours are tokens at the top of `styles.css` (Light, Dark and System themes). Inter is used for the UI, Newsreader for headings only, and Geist Mono for code and metadata. Icons are Lucide symbols in an inline sprite. Everything is self-hosted, so the strict CSP is unchanged.

The empty thread is a dashboard: feature cards, a drop zone, recent documents and recent conversations. It only uses data the app has already loaded, so there are no extra API calls. Hover lift, tooltips, a loading skeleton and page transitions respect `prefers-reduced-motion`.

## Voice

The composer has a microphone button for speaking your question and a Listen button under every answer. Everything
runs in the browser through the Web Speech API, so the server and its API are unchanged.

| Control | What it does |
|---|---|
| Microphone (composer) | Dictates into the message box. Click again, press Done, or press Escape to stop. Typing while it listens stops it. |
| Listen (under an answer) | Reads that answer aloud. The button becomes Stop while it reads. |
| Speaker icon (top right) | Turns on Read answers aloud: each new answer is read when it is complete. |
| Voice settings (sliders icon) | Speaking language, voice for answers, reading speed, Read answers aloud, Send when I stop talking, Play sample. |

Turn on **Send when I stop talking** together with **Read answers aloud** for a hands-free conversation: speak, the
question is sent after you pause, the answer is read, then the microphone opens again. Escape or the Done button ends it.

Notes:

- Spoken answers skip citation numbers, code blocks and table markup, and a Hindi (Devanagari) answer switches to a Hindi voice when one is installed.
- Voice input needs Chrome, Edge or Safari. In Firefox the microphone button is shown as unavailable and typing works as usual; Listen works in any browser that has a speech voice.
- The page must be opened from `localhost` or over HTTPS, otherwise the browser will not allow the microphone.
- **Privacy:** Chrome and Edge send dictation audio to their provider's speech service to turn it into text. Do not dictate anything you would not send to that provider. Reading aloud uses voices on your device and sends nothing.
- Your language, voice, speed and toggles are saved in the browser (`localStorage`), per device.

### About the existing AI modules

The original `services/`, `document_processing/` and `retrieval/` code was not available when this
version was built, so these folders contain working implementations with the same responsibilities
and file names (`intent_detection.py`, `semantic_search.py`, and so on). To use your own modules,
copy them over these folders and adapt the few call sites in `main.py`:

| Call in `main.py` | Contract |
|---|---|
| `detect_intent(message, has_documents, force_web)` | returns `"document"`, `"realtime"` or `"general"` |
| `extract_document(bytes, filename)` | returns pages as `(page_number, text)`, plus OCR flag and warnings |
| `chunk_pages(pages)` | returns chunks with `page_number`, `chunk_index`, `text` |
| `embed_texts(list[str])` | returns an `(N, D)` float32 matrix |
| `search(query, chunks)` | returns hits with a `.chunk` and a cosine `.score` in 0..1 |
| `llm_service.stream_chat(messages)` | async generator of text deltas |

### Retrieval, honestly

The default `EMBEDDING_BACKEND=hash` is lexical: signed feature hashing of words and word pairs with
IDF weighting computed from the thread's own chunks. It needs no model download and runs comfortably on
an 8 GB laptop, and it finds passages that share vocabulary with the question. It does not understand
paraphrase. For true semantic matching set `EMBEDDING_BACKEND=sbert` after
`pip install -r requirements-semantic.txt` (not exercised by this project's tests). Chunks store their vector
length, so after switching backends, re-upload documents.

DOCX and TXT have no pages, so text is grouped into logical pages of about 3,000 characters and
citations show those numbers.

## API

All routes except `/api/config`, `/api/health` and the auth routes need `Authorization: Bearer <jwt>`.

| Method and path | Purpose |
|---|---|
| `POST /api/auth/register`, `POST /api/auth/login`, `GET /api/auth/me` | email and password accounts |
| `GET /api/auth/google`, `GET /auth/google/callback` | Google OAuth 2.0 |
| `POST /api/upload` (multipart `file`, optional `conversation_id`) | validate, extract, chunk, embed, index |
| `POST /api/chat` `{conversation_id?, message, web_search?}` | streaming answer (NDJSON events) |
| `GET/POST /api/conversations`, `GET/PATCH/DELETE /api/conversations/{id}` | list (with `?q=` search), create, read, rename, delete |
| `DELETE /api/conversations/{id}/documents?filename=` | remove one document from a thread |
| `GET /api/config` | feature flags for the UI (no secrets) |

Chat streams one JSON object per line: `meta`, `status`, `sources`, `token`, `error`, `done`. If the
client presses Stop or disconnects, the partial answer is still saved.

Interactive docs: http://localhost:8000/api/docs

## Security notes

- Passwords: bcrypt via Passlib; max 72 bytes (a bcrypt limit), minimum 8 characters.
- Sessions: HS256 JWT. `SECRET_KEY` is auto-generated into `data/.secret_key` if unset; set your own for production.
- Failed sign-ins are throttled in memory (6 per 5 minutes per IP and email). Use a reverse proxy rate limit in production.
- Every query is filtered by `user_id`; other users' threads return 404.
- Uploads are checked for type, size and file signature, processed in memory and never written to disk.
  Only extracted text and vectors are stored. If OCR.space is enabled, scanned pages are sent to that service; use
  `OCR_PROVIDER=tesseract` to keep OCR local.
- Assistant output is Markdown rendered through DOMPurify; images, forms and scripts are stripped and links open with `noopener`.
- Responses carry a strict Content-Security-Policy; all fonts and scripts are self-hosted.
- For production serve over HTTPS (set `BASE_URL=https://...`), which also marks the OAuth cookie `Secure`.

## Tests

```bash
pip install -r requirements-dev.txt
pytest
```

The suite covers auth, Google OAuth (with a faked Google), uploads (PDF, DOCX, TXT, scans with OCR faked), retrieval
accuracy, all three chat modes with a faked model, error handling, user isolation, cascade deletes and the search parser.

Third-party front-end assets are listed in `THIRD_PARTY.md`.
