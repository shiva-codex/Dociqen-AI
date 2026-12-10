import os
import sys
import tempfile
import uuid
from pathlib import Path

# Isolate every test run: private data dir, private database, no real API keys.
_tmp = tempfile.mkdtemp(prefix="dociqen-test-")
os.environ["DATA_DIR"] = _tmp
os.environ["DATABASE_URL"] = f"sqlite:///{Path(_tmp, 'test.db').as_posix()}"
os.environ["SECRET_KEY"] = "test-secret-key-for-pytest-only-0123456789"
os.environ["BASE_URL"] = "http://testserver"
for key in ("GROQ_API_KEY", "OCR_SPACE_API_KEY", "TAVILY_API_KEY", "GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET"):
    os.environ[key] = ""

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

import main  # noqa: E402


@pytest.fixture()
def client():
    with TestClient(main.app) as test_client:
        yield test_client


@pytest.fixture()
def make_user(client):
    def _make(email=None, password="correct-horse-1"):
        email = email or f"user-{uuid.uuid4().hex[:10]}@example.com"
        response = client.post(
            "/api/auth/register", json={"email": email, "password": password, "full_name": "Test User"}
        )
        assert response.status_code == 201, response.text
        token = response.json()["token"]
        return {"Authorization": f"Bearer {token}"}

    return _make
