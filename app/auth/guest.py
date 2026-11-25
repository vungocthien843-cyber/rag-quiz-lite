"""Chế độ khách (GUEST_MODE=true): vào học không cần đăng nhập Google.

Mỗi trình duyệt tự được cấp một tài khoản khách riêng (cookie phiên như người dùng thường), nên làm đề, xem lại,
kết quả và hội thoại của khách tách biệt nhau và đi qua đúng cơ chế phân quyền (app/auth/access.py). Khách KHÔNG bao
giờ là quản trị viên. Khác với AUTH_REQUIRED=false (không có người dùng nào, coi như quyền không giới hạn).

Trợ lý gọi OpenAI tốn tiền nên khách bị giới hạn số câu hỏi mỗi ngày: mỗi khách một mức, và một mức chung cho mọi
khách (tính bằng DB nên đúng dù có nhiều instance serverless). Số tài khoản khách tạo mới mỗi IP mỗi ngày cũng có trần.
"""
from __future__ import annotations

import secrets
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import AuthSession, ChatMessage, Conversation, User

GUEST_PREFIX = "guest-"


def is_guest(user: User | None) -> bool:
    return bool(user and user.email is None and user.google_sub is None and user.code.startswith(GUEST_PREFIX))


def client_ip(request: Request) -> str | None:
    """Vercel đặt X-Forwarded-For là IP thật của người dùng; không có thì dùng địa chỉ kết nối."""
    xff = request.headers.get("x-forwarded-for")
    if xff:
        return xff.split(",")[0].strip()[:64] or None
    return request.client.host if request.client else None


def _since() -> datetime:
    return datetime.now(timezone.utc) - timedelta(hours=24)


def _guest_only():
    return (User.email.is_(None), User.google_sub.is_(None), User.code.startswith(GUEST_PREFIX))


def check_new_guest_allowed(db: Session, ip: str | None) -> None:
    cap = get_settings().guest_max_new_per_ip_per_day
    if not ip or cap <= 0:
        return
    n = db.scalar(select(func.count()).select_from(AuthSession).join(User, User.id == AuthSession.user_id)
                  .where(AuthSession.ip == ip, AuthSession.created_at >= _since(), *_guest_only())) or 0
    if n >= cap:
        raise HTTPException(429, "Mạng của bạn đã tạo quá nhiều tài khoản khách hôm nay. Hãy đăng nhập bằng Google "
                                 "hoặc thử lại vào ngày mai.")


def create_guest(db: Session) -> User:
    user = User(code=GUEST_PREFIX + secrets.token_hex(8), display_name="Khách", is_admin=False)
    db.add(user)
    db.commit()
    return user


def check_guest_chat(db: Session, user: User) -> None:
    """Gọi trước khi trả lời một câu hỏi của khách; vượt mức thì trả 429 kèm lời nhắn dễ hiểu."""
    s = get_settings()
    base = (select(func.count()).select_from(ChatMessage)
            .join(Conversation, Conversation.id == ChatMessage.conversation_id)
            .where(ChatMessage.role == "user", ChatMessage.created_at >= _since()))
    mine = db.scalar(base.where(Conversation.user_id == user.id)) or 0
    if mine >= s.guest_chat_per_user_per_day:
        raise HTTPException(429, f"Chế độ khách được hỏi trợ lý tối đa {s.guest_chat_per_user_per_day} câu mỗi ngày. "
                                 "Hãy quay lại vào ngày mai.")
    total = db.scalar(base.join(User, User.id == Conversation.user_id).where(*_guest_only())) or 0
    if total >= s.guest_chat_global_per_day:
        raise HTTPException(429, "Trợ lý đã đạt giới hạn sử dụng hôm nay cho chế độ khách. Hãy thử lại vào ngày mai.")
