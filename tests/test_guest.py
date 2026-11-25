"""Chế độ khách trên DB thật (cần TEST_DATABASE_URL, xem conftest.py). Không gọi LLM, không tốn tiền.
Dữ liệu thử có tiền tố __test_guest__ và được dọn sau mỗi test."""
import os
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(not os.environ.get("TEST_DATABASE_URL"), reason="cần TEST_DATABASE_URL")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import text  # noqa: E402

P = "__test_guest__"


@pytest.fixture
def env(monkeypatch):
    from app import config

    def apply(**kw):
        for k, v in {"GUEST_MODE": "true", "PUBLIC_BASE_URL": "https://testserver", "COOKIE_SECURE": "true",
                     "SESSION_SECRET": "x" * 40, **kw}.items():
            monkeypatch.setenv(k, str(v))
        config.get_settings.cache_clear()

    apply()
    yield apply
    config.get_settings.cache_clear()


@pytest.fixture
def db():
    from app.db import SessionLocal

    with SessionLocal() as s:
        yield s


@pytest.fixture(autouse=True)
def cleanup():
    yield
    from app.db import SessionLocal

    with SessionLocal() as s:
        s.execute(text("DELETE FROM chat_messages WHERE conversation_id IN (SELECT id FROM conversations WHERE user_id IN "
                       "(SELECT id FROM users WHERE code LIKE 'guest-%'))"))
        s.execute(text("DELETE FROM conversations WHERE user_id IN (SELECT id FROM users WHERE code LIKE 'guest-%')"))
        s.execute(text("DELETE FROM responses WHERE user_id IN (SELECT id FROM users WHERE code LIKE 'guest-%')"))
        s.execute(text("DELETE FROM attempts WHERE user_id IN (SELECT id FROM users WHERE code LIKE 'guest-%')"))
        s.execute(text("DELETE FROM quiz_questions WHERE quiz_id IN (SELECT id FROM quizzes WHERE user_id IN "
                       "(SELECT id FROM users WHERE code LIKE 'guest-%'))"))
        s.execute(text("DELETE FROM quizzes WHERE user_id IN (SELECT id FROM users WHERE code LIKE 'guest-%')"))
        s.execute(text("DELETE FROM misconception_stats WHERE user_id IN (SELECT id FROM users WHERE code LIKE 'guest-%')"))
        s.execute(text("DELETE FROM user_skill WHERE user_id IN (SELECT id FROM users WHERE code LIKE 'guest-%')"))
        s.execute(text("DELETE FROM sessions WHERE user_id IN (SELECT id FROM users WHERE code LIKE 'guest-%')"))
        s.execute(text("DELETE FROM users WHERE code LIKE 'guest-%'"))
        s.execute(text(f"DELETE FROM questions WHERE document_id IN (SELECT id FROM documents WHERE filename LIKE '{P}%')"))
        s.execute(text(f"DELETE FROM chunks WHERE document_id IN (SELECT id FROM documents WHERE filename LIKE '{P}%')"))
        s.execute(text(f"DELETE FROM documents WHERE filename LIKE '{P}%'"))
        s.commit()


def new_client() -> TestClient:
    from app.main import app

    return TestClient(app, base_url="https://testserver")


def enter(c: TestClient, **headers) -> dict:
    r = c.post("/api/auth/guest", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def seed_content(db, n_questions: int = 12) -> int:
    doc = db.execute(text(f"INSERT INTO documents (filename, file_path, status, is_shared) "
                          f"VALUES ('{P}bai', '/x', 'ready', true) RETURNING id")).scalar()
    chunk = db.execute(text("INSERT INTO chunks (document_id, source_type, slide_no, raw_text, embed_text) "
                            "VALUES (:d, 'slide', 1, 'noi dung', 'noi dung') RETURNING id"), {"d": doc}).scalar()
    for i in range(n_questions):
        db.execute(text(
            "INSERT INTO questions (document_id, stem, options, answer, rationales, bloom_level, source_chunk_ids, status) "
            "VALUES (:d, :s, CAST(:o AS jsonb), 'A', CAST(:r AS jsonb), 'remember', ARRAY[CAST(:c AS bigint)], 'accepted')"),
            {"d": doc, "s": f"Cau {i}?", "c": chunk,
             "o": '{"A":"a","B":"b","C":"c","D":"d"}', "r": '{"A":"dung","B":"sai","C":"sai","D":"sai"}'})
    db.commit()
    return doc


def test_guest_mode_can_be_turned_off(env):
    env(GUEST_MODE="false")
    c = new_client()
    assert c.get("/api/auth/config").json()["guest_mode"] is False
    assert c.post("/api/auth/guest").status_code == 404
    assert c.get("/api/auth/me").status_code == 401


def test_guest_gets_own_session_but_never_admin(env, db):
    env(ADMIN_EMAILS="admin@ictu.edu.vn")
    doc = seed_content(db)
    c = new_client()
    assert c.get("/api/auth/config").json()["guest_mode"] is True
    assert c.get("/api/documents").status_code == 401                      # chưa vào thì vẫn bị chặn
    me = enter(c)
    assert me["is_guest"] is True and me["is_admin"] is False and me["email"] is None
    assert c.get("/api/auth/me").json()["user_id"] == me["user_id"]        # cookie phiên hoạt động
    assert doc in [d["id"] for d in c.get("/api/documents").json()]        # thấy thư viện chung
    assert c.get(f"/api/documents/{doc}/slides").status_code == 200
    h = {"X-CSRF-Token": me["csrf_token"]}
    for r in (c.get("/api/admin/stats"), c.get("/api/admin/users"), c.get(f"/api/admin/documents/{doc}/questions"),
              c.patch(f"/api/documents/{doc}", json={"session_no": 3}, headers=h),
              c.delete(f"/api/documents/{doc}", headers=h)):
        assert r.status_code in (403, 404), (r.request.url, r.status_code)
    assert db.execute(text("SELECT is_active FROM documents WHERE id=:d"), {"d": doc}).scalar() is True


def test_guests_are_isolated_and_can_take_quiz(env, db):
    doc = seed_content(db, 12)
    a, b = new_client(), new_client()
    ma, mb = enter(a), enter(b)
    assert ma["user_id"] != mb["user_id"]
    ha = {"X-CSRF-Token": ma["csrf_token"]}
    r = a.post("/api/quizzes", json={"scope": {"document_ids": [doc]}, "n": 10}, headers=ha)
    assert r.status_code == 200, r.text
    quiz = r.json()
    answers = {str(q["question_id"]): "A" for q in quiz["questions"]}
    r = a.post("/api/attempts", json={"quiz_id": quiz["quiz_id"], "answers": answers}, headers=ha)
    assert r.status_code == 200, r.text
    attempt_id = r.json()["attempt_id"]
    assert a.get(f"/api/attempts/{attempt_id}/review").status_code == 200
    assert b.get(f"/api/attempts/{attempt_id}/review").status_code == 404   # khách khác không xem được bài của khách này
    assert b.get(f"/api/users/{ma['user_id']}/profile").status_code in (403, 404)
    assert len(a.get("/api/users/me/attempts").json()) == 1 and b.get("/api/users/me/attempts").json() == []


def test_new_guest_cap_per_ip(env):
    env(GUEST_MAX_NEW_PER_IP_PER_DAY=2)
    c = new_client()
    ip = {"x-forwarded-for": "203.0.113.7, 10.0.0.1"}
    enter(c, **ip)
    enter(new_client(), **ip)
    r = new_client().post("/api/auth/guest", headers=ip)
    assert r.status_code == 429
    enter(new_client(), **{"x-forwarded-for": "203.0.113.8"})                # IP khác vẫn vào được


def test_guest_origin_check(env):
    r = new_client().post("/api/auth/guest", headers={"Origin": "https://evil.example"})
    assert r.status_code == 403


def test_guest_chat_limits_return_429_without_calling_llm(env, db):
    env(GUEST_CHAT_PER_USER_PER_DAY=2, GUEST_CHAT_GLOBAL_PER_DAY=3)
    from app.auth.guest import check_guest_chat
    from app.models import User

    a, b = new_client(), new_client()
    ma, mb = enter(a), enter(b)

    def add_questions(uid: int, n: int):
        conv = db.execute(text("INSERT INTO conversations (user_id) VALUES (:u) RETURNING id"), {"u": uid}).scalar()
        for _ in range(n):
            db.execute(text("INSERT INTO chat_messages (conversation_id, role, content) VALUES (:c, 'user', 'hoi')"),
                       {"c": conv})
        db.commit()

    check_guest_chat(db, db.get(User, mb["user_id"]))                       # chưa hỏi gì: được
    add_questions(ma["user_id"], 2)
    r = a.post("/api/chat", json={"message": "xin chao"}, headers={"X-CSRF-Token": ma["csrf_token"]})
    assert r.status_code == 429 and "tối đa 2 câu" in r.json()["detail"]    # vượt mức riêng
    add_questions(mb["user_id"], 1)                                          # tổng 3 = mức chung
    r = b.post("/api/chat", json={"message": "xin chao"}, headers={"X-CSRF-Token": mb["csrf_token"]})
    assert r.status_code == 429 and "giới hạn sử dụng hôm nay" in r.json()["detail"]


def test_is_guest_helper():
    from app.auth.guest import is_guest
    from app.models import User

    assert is_guest(User(code="guest-ab12", email=None, google_sub=None))
    assert not is_guest(User(code="a@ictu.edu.vn", email="a@ictu.edu.vn", google_sub="s"))
    assert not is_guest(User(code="guest-evil", email="x@y.z", google_sub=None))
    assert not is_guest(None)
