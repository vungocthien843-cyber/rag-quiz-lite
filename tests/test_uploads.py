"""Tải PDF lên (app/api/uploads.py) trên DB thật (cần TEST_DATABASE_URL đã chạy thêm migrations/101_upload_jobs.sql).
Storage được thay bằng bản giả: không gọi Supabase, không tốn tiền."""
import os
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(not os.environ.get("TEST_DATABASE_URL"), reason="cần TEST_DATABASE_URL")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import text  # noqa: E402

from tests.test_guest import cleanup, db, enter, env, new_client  # noqa: E402,F401  (dùng lại fixture)

MB = 1024 * 1024


class FakeStorage:
    def __init__(self):
        self.files: dict[str, int] = {}
        self.removed: list[str] = []

    def signed_upload_url(self, key):
        return f"https://fake.supabase.co/storage/v1/object/upload/sign/slides/{key}?token=t"

    def size(self, key):
        return self.files.get(key)

    def remove(self, *keys):
        self.removed += keys


@pytest.fixture
def storage(monkeypatch):
    from app.api import uploads

    fake = FakeStorage()
    monkeypatch.setattr(uploads, "get_storage", lambda: fake)
    yield fake


@pytest.fixture(autouse=True)
def clean_jobs():
    from app.api import uploads

    uploads.upload_limiter.reset()          # các test cùng một IP: không để giới hạn tần suất cộng dồn
    yield
    from app.db import SessionLocal

    with SessionLocal() as s:
        s.execute(text("DELETE FROM upload_jobs WHERE user_id IN (SELECT id FROM users WHERE code LIKE 'guest-%')"))
        s.execute(text("DELETE FROM worker_heartbeats WHERE worker_id LIKE '__test%'"))
        s.commit()


def guest():
    c = new_client()
    me = enter(c)
    return c, {"X-CSRF-Token": me["csrf_token"]}, me


def create(c, h, name="bai.pdf", size=MB):
    return c.post("/api/uploads", json={"filename": name, "size_bytes": size}, headers=h)


def test_upload_flow_and_queue(env, storage):
    c, h, _ = guest()
    assert c.get("/api/uploads").json()["worker_online"] is False
    r = create(c, h)
    assert r.status_code == 200, r.text
    job = r.json()["job"]
    assert job["status"] == "awaiting_file" and "token=" in r.json()["upload_url"]

    # chưa PUT file → không cho submit
    assert c.post(f"/api/uploads/{job['id']}/submit", headers=h).status_code == 400
    from app.db import SessionLocal
    with SessionLocal() as s:
        key = s.execute(text("SELECT storage_key FROM upload_jobs WHERE id=:i"), {"i": job["id"]}).scalar()
        s.execute(text("INSERT INTO worker_heartbeats (worker_id, seen_at, device) VALUES ('__test_w', now(), 'cuda')"))
        s.commit()
    assert key.startswith("uploads/") and key.endswith(".pdf")
    storage.files[key] = 2 * MB
    r = c.post(f"/api/uploads/{job['id']}/submit", headers=h)
    assert r.json()["status"] == "pending" and r.json()["position"] == 0
    out = c.get("/api/uploads").json()
    assert out["worker_online"] is True and out["worker_device"] == "cuda" and out["used_today"] == 1


def test_validation_and_limits(env, storage):
    c, h, _ = guest()
    assert create(c, h, name="bai.pptx").status_code == 400
    assert create(c, h, size=21 * MB).status_code == 413
    assert create(c, h).status_code == 200
    assert create(c, h).status_code == 200
    assert create(c, h).status_code == 429             # tối đa 2 bài chờ cùng lúc
    env(UPLOAD_MAX_IN_FLIGHT=10)
    assert create(c, h).status_code == 200
    assert create(c, h).status_code == 429             # tối đa 3 file mỗi ngày


def test_jobs_are_private(env, storage):
    a, ha, _ = guest()
    b, hb, _ = guest()
    job = create(a, ha).json()["job"]
    assert b.post(f"/api/uploads/{job['id']}/submit", headers=hb).status_code == 404
    assert b.delete(f"/api/uploads/{job['id']}", headers=hb).status_code == 404
    assert b.get("/api/uploads").json()["jobs"] == []
    assert a.delete(f"/api/uploads/{job['id']}", headers=ha).status_code == 204
    assert a.get("/api/uploads").json()["jobs"] == [] and storage.removed


def test_cannot_cancel_while_processing(env, storage):
    c, h, _ = guest()
    job = create(c, h).json()["job"]
    from app.db import SessionLocal
    with SessionLocal() as s:
        s.execute(text("UPDATE upload_jobs SET status='processing' WHERE id=:i"), {"i": job["id"]})
        s.commit()
    assert c.delete(f"/api/uploads/{job['id']}", headers=h).status_code == 409


def test_requires_session(env):
    c = new_client()
    assert c.post("/api/uploads", json={"filename": "a.pdf", "size_bytes": 1}).status_code == 401
