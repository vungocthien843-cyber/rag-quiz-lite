"""Điểm vào FastAPI bản lite (Vercel).

Khác bản đầy đủ: không nạp model nào lúc khởi động, không có job nạp slide (PDF sinh viên tải lên do
máy worker xử lý, xem app/api/uploads.py). Không có vai trò quản trị. Toàn bộ API được gắn dưới /api
(giống nginx của bản đầy đủ cắt tiền tố /api): Vercel chuyển /api/* tới hàm Python mà vẫn giữ nguyên đường dẫn,
nên app ngoài cùng mount app thật ở /api.
"""
import logging

from fastapi import FastAPI

from app.api import attempts, auth, chat, chunks, documents, quizzes, search, uploads, users
from app.config import get_settings

logging.basicConfig(level=get_settings().log_level)

api = FastAPI(title="RAG Quiz API (lite)")
for module in (auth, documents, search, quizzes, attempts, chat, chunks, users, uploads):
    api.include_router(module.router)


@api.get("/health")
def health() -> dict:
    return {"status": "ok"}


app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/api", api)
