"""Đặt biến môi trường trước khi test nào import app.db (engine được tạo lúc import).

Test không cần DB chạy với chuỗi giả. Test tích hợp (tests/test_guest.py) cần Postgres đã chạy migrations 001-006 + 100:
    TEST_DATABASE_URL=postgresql://user:pass@localhost:5432/rq_lite_test pytest -q
"""
import os

os.environ.setdefault("DATABASE_URL", "postgresql://u:p@localhost:1/x")
if os.environ.get("TEST_DATABASE_URL"):
    os.environ["DATABASE_URL"] = os.environ["TEST_DATABASE_URL"]
os.environ["AUTH_REQUIRED"] = "true"
