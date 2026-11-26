"""Test bản lite, không cần DB, mạng hay API key: chạy `pip install -r requirements.txt pytest && pytest -q`."""
import os
import struct
import sys
import zlib
from pathlib import Path

os.environ.setdefault("DATABASE_URL", "postgresql://u:p@localhost:1/x")   # engine tạo lúc import, không kết nối
os.environ["AUTH_REQUIRED"] = "true"
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import httpx  # noqa: E402
import numpy as np  # noqa: E402
import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from api.index import app  # noqa: E402


def _png(w: int, h: int) -> bytes:
    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    chunk = struct.pack(">I", len(ihdr)) + b"IHDR" + ihdr + struct.pack(">I", zlib.crc32(b"IHDR" + ihdr))
    return b"\x89PNG\r\n\x1a\n" + chunk


def test_no_heavy_libraries_loaded():
    heavy = {"torch", "transformers", "FlagEmbedding", "sentence_transformers", "litellm", "openai"}
    assert not heavy & set(sys.modules), "bản lite không được import thư viện nặng lúc khởi động"


def test_health_and_api_prefix():
    c = TestClient(app)
    assert c.get("/api/health").json() == {"status": "ok"}
    assert c.get("/health").status_code == 404          # mọi API nằm dưới /api (khớp rewrite của Vercel)


def test_removed_endpoints_absent():
    paths = TestClient(app).get("/api/openapi.json").json()["paths"]
    assert "post" not in paths.get("/documents", {})                       # không tải slide
    assert "/documents/{document_id}/questions/generate" not in paths
    assert not any(p.startswith("/admin") for p in paths)                  # không còn vai trò quản trị
    assert "post" in paths.get("/uploads", {})                             # tải PDF lên qua Storage + worker
    assert "/users/login" not in paths
    assert not any(p.startswith("/experiment") for p in paths)


def test_requires_login():
    c = TestClient(app)
    assert c.get("/api/documents").status_code == 401
    assert c.get("/api/uploads").status_code == 401
    assert c.get("/api/admin/stats").status_code == 404                     # bản online không còn trang quản trị


def test_embedder_calls_api_and_normalizes(monkeypatch):
    from app import config
    from app.retrieval import embedder

    monkeypatch.setenv("DEEPINFRA_API_KEY", "k")
    config.get_settings.cache_clear()
    embedder.get_embedder.cache_clear()
    seen = {}

    def handler(req: httpx.Request) -> httpx.Response:
        seen["auth"] = req.headers["authorization"]
        seen["body"] = req.read()
        vec = [0.0] * 1024
        vec[0] = 3.0
        return httpx.Response(200, json={"data": [{"index": 0, "embedding": vec}]})

    e = embedder.Embedder()
    e.client = httpx.Client(transport=httpx.MockTransport(handler), headers=e.client.headers)
    r = e.encode_one("xin chào")
    assert seen["auth"] == "Bearer k" and b"BAAI/bge-m3" in seen["body"]
    assert r.sparse is None and np.isclose(np.linalg.norm(r.dense), 1.0)
    config.get_settings.cache_clear()


def test_storage_signed_url(monkeypatch):
    from app import config, storage

    monkeypatch.setenv("SUPABASE_URL", "https://abc.supabase.co")
    monkeypatch.setenv("SUPABASE_SERVICE_KEY", "svc")
    config.get_settings.cache_clear()

    def handler(req: httpx.Request) -> httpx.Response:
        assert req.url.path == "/storage/v1/object/sign/slides/12/slide_001.png"
        return httpx.Response(200, json={"signedURL": "/object/sign/slides/12/slide_001.png?token=t"})

    s = storage.Storage()
    s.client = httpx.Client(transport=httpx.MockTransport(handler))
    assert s.signed_url("12/slide_001.png") == "https://abc.supabase.co/storage/v1/object/sign/slides/12/slide_001.png?token=t"
    config.get_settings.cache_clear()


def test_image_response():
    from fastapi import HTTPException

    from app.api.documents import image_response

    r = image_response("https://x/signed")
    assert r.status_code == 302 and r.headers["location"] == "https://x/signed"
    assert image_response(b"png").media_type == "image/png"
    with pytest.raises(HTTPException):
        image_response(None)


def test_sync_helpers(tmp_path):
    sys.path.insert(0, str(ROOT / "tools"))
    import sync_to_cloud as s

    data = tmp_path / "data"
    (data / "uploads").mkdir(parents=True)
    (data / "renders" / "7").mkdir(parents=True)
    pdf = data / "uploads" / "abc.pdf"
    pdf.write_bytes(b"%PDF")
    assert s.local_file(data, "/app/data/uploads/abc.pdf") == pdf
    assert s.find_pdf(data, 7, "/app/data/uploads/abc.pdf") == pdf
    conv = data / "renders" / "7" / "bai1.pdf"                         # PPTX đã đổi sang PDF lúc nạp
    conv.write_bytes(b"%PDF")
    assert s.find_pdf(data, 7, "/app/data/uploads/bai1.pptx") == conv
    png = data / "renders" / "7" / "slide_001.png"
    png.write_bytes(_png(1280, 720))
    assert s.png_size(png) == (1280, 720)
    assert "owner_user_id" not in s.KEEP_ONLINE["documents"]          # luôn ghi NULL, không giữ chủ cũ
    assert {"users", "attempts", "responses"}.isdisjoint(s.TABLES)


def test_auth_headers_for_new_and_legacy_keys():
    from app.storage import auth_headers

    assert auth_headers("sb_secret_abc") == {"apikey": "sb_secret_abc"}          # khoá mới: không phải JWT
    legacy = auth_headers("eyJhbGciOi.payload.sig")
    assert legacy["apikey"] == "eyJhbGciOi.payload.sig" and legacy["Authorization"].startswith("Bearer eyJ")


def test_sync_dsn_strips_sqlalchemy_driver(monkeypatch):
    sys.path.insert(0, str(ROOT / "tools"))
    import sync_to_cloud as s

    monkeypatch.setenv("X_URL", 'postgresql+psycopg://u:p@localhost:5432/db')
    assert s.dsn("X_URL") == "postgresql://u:p@localhost:5432/db"
    monkeypatch.setenv("X_URL", "postgres://u:p@h:6543/postgres")
    assert s.dsn("X_URL") == "postgres://u:p@h:6543/postgres"


def test_embedder_without_key_raises_unavailable(monkeypatch):
    from app import config
    from app.retrieval import embedder

    monkeypatch.delenv("DEEPINFRA_API_KEY", raising=False)
    monkeypatch.setattr(config.Settings, "model_config", {**config.Settings.model_config, "env_file": None})
    config.get_settings.cache_clear()
    embedder.get_embedder.cache_clear()
    with pytest.raises(embedder.EmbeddingUnavailable):
        embedder.Embedder()
    config.get_settings.cache_clear()


def test_guest_mode_on_by_default():
    from app.config import Settings

    assert Settings.model_fields["guest_mode"].default is True     # bản online không cần đăng nhập


def test_env_values_are_stripped(monkeypatch):
    from app import config
    from app.db import _url

    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@h:6543/postgres\n")
    monkeypatch.setenv("SUPABASE_SERVICE_KEY", "  sb_secret_abc\r\n")
    s = config.Settings()
    assert s.database_url == "postgresql://u:p@h:6543/postgres"
    assert s.supabase_service_key == "sb_secret_abc"
    assert _url("postgresql://u:p@h:6543/postgres\n") == "postgresql+psycopg://u:p@h:6543/postgres"


def test_storage_misconfig_gives_503_reason(monkeypatch):
    from fastapi import HTTPException

    from app.api import documents
    from app.storage import StorageError

    def boom(*a, **k):
        raise StorageError("Kho ảnh từ chối khoá (HTTP 403): kiểm tra SUPABASE_SERVICE_KEY là khoá sb_secret_...")

    monkeypatch.setattr(documents.slides, "slide_image", boom)
    with pytest.raises(HTTPException) as e:
        documents.slide_image_or_503(None, None, 1)
    assert e.value.status_code == 503 and "SUPABASE_SERVICE_KEY" in e.value.detail


def test_vercel_region_near_database():
    import json

    v = json.loads((ROOT / "vercel.json").read_text(encoding="utf-8"))
    assert v["regions"] == ["hnd1"]          # Tokyo, cùng khu vực Supabase ap-northeast-1
