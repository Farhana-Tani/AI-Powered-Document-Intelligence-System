import random
import shutil
import time
import warnings

import pytest
from fastapi.testclient import TestClient

warnings.filterwarnings("ignore")
from app.config import Settings
from app.main import create_app

HAS_TESSERACT = shutil.which("tesseract") is not None
needs_ocr = pytest.mark.skipif(not HAS_TESSERACT, reason="tesseract not installed")


@pytest.fixture
def rng():
    return random.Random(7)


@pytest.fixture
def settings(tmp_path):
    return Settings(data_dir=tmp_path, database_url=f"sqlite:///{tmp_path/'t.db'}", workers=2, rate_limit_per_minute=0,
                    api_keys=[], auth_required=False, max_upload_mb=5, ocr_workers=2)


@pytest.fixture
def make_client(settings):
    clients = []

    def _make(llm=None, **over):
        for k, v in over.items():
            setattr(settings, k, v)
        app = create_app(settings, llm=llm)
        c = TestClient(app)
        c.__enter__()
        clients.append(c)
        return c
    yield _make
    for c in clients:
        c.__exit__(None, None, None)


@pytest.fixture
def client(make_client):
    return make_client()


def wait_done(client, doc_id, timeout=90):
    t = time.time()
    while time.time() - t < timeout:
        st = client.get(f"/api/documents/{doc_id}/status").json()
        if st["status"] in ("completed", "needs_review", "failed"):
            return st
        time.sleep(0.15)
    raise TimeoutError(f"document {doc_id} still {st}")


def upload(client, name, data, mime="application/octet-stream"):
    r = client.post("/api/documents", files=[("files", (name, data, mime))])
    assert r.status_code == 200, r.text
    return r.json()
