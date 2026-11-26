"""Sinh viên tải PDF lên để hệ thống sinh đề. Vercel không chạy được mô hình (bge-m3, ViT5, NLI, reranker),
nên việc xử lý nằm ở máy worker (Project_NLP/tools/worker.py):

1. POST /uploads            → tạo việc (awaiting_file) và trả link ký để trình duyệt PUT thẳng file vào Supabase Storage
                              (không đi qua hàm Vercel, vốn giới hạn 4,5 MB mỗi yêu cầu).
2. POST /uploads/{id}/submit → kiểm tra file đã lên Storage, chuyển sang pending.
3. Worker nhận việc (processing), chạy pipeline đầy đủ, đẩy kết quả lên rồi đặt ready; bài thành slide riêng
   của người tải (is_shared = false), nên app/auth/access.py giữ kín với người khác.
4. GET /uploads             → giao diện hỏi lại mỗi vài giây để hiện tiến độ.
"""
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.auth.deps import require_login
from app.auth.ratelimit import RateLimiter
from app.config import get_settings
from app.db import get_db
from app.models import Document, UploadJob, User, WorkerHeartbeat
from app.schemas import UploadCreate, UploadCreated, UploadJobOut, UploadsOut
from app.storage import StorageError, get_storage

router = APIRouter(prefix="/uploads", tags=["uploads"])
upload_limiter = RateLimiter(limit=10, window_s=60)

IN_FLIGHT = ("awaiting_file", "pending", "processing")
SHOW_DAYS = 3            # danh sách "bài đang xử lý" chỉ hiện việc trong vài ngày gần đây


def _since(hours: int = 24) -> datetime:
    return datetime.now(timezone.utc) - timedelta(hours=hours)


def _count(db: Session, *where) -> int:
    return db.scalar(select(func.count()).select_from(UploadJob).where(*where)) or 0


def _own_docs(db: Session, user: User) -> int:
    return db.scalar(select(func.count()).select_from(Document).where(
        Document.is_active.is_(True), Document.owner_user_id == user.id, Document.is_shared.is_(False))) or 0


def _to_out(db: Session, job: UploadJob) -> UploadJobOut:
    position = None
    if job.status == "pending":
        position = _count(db, UploadJob.status == "pending", UploadJob.created_at < job.created_at)
    return UploadJobOut(id=job.id, filename=job.filename, status=job.status, stage=job.stage, error=job.error,
                        document_id=job.document_id, position=position, created_at=job.created_at,
                        finished_at=job.finished_at)


def _get_mine(db: Session, user: User, job_id: int) -> UploadJob:
    job = db.get(UploadJob, job_id)
    if job is None or job.user_id != user.id:
        raise HTTPException(404, "Không tìm thấy bài tải lên")
    return job


def _storage():
    try:
        return get_storage()
    except StorageError as exc:
        raise HTTPException(503, str(exc)) from exc


@router.get("", response_model=UploadsOut)
def list_uploads(db: Session = Depends(get_db), user: User = Depends(require_login)) -> UploadsOut:
    s = get_settings()
    jobs = db.scalars(select(UploadJob).where(UploadJob.user_id == user.id, UploadJob.status != "cancelled",
                                              UploadJob.created_at >= _since(24 * SHOW_DAYS))
                      .order_by(UploadJob.created_at.desc()).limit(20))
    beat = db.scalars(select(WorkerHeartbeat).order_by(WorkerHeartbeat.seen_at.desc()).limit(1)).first()
    online = beat is not None and beat.seen_at >= datetime.now(timezone.utc) - timedelta(seconds=s.worker_online_seconds)
    return UploadsOut(
        jobs=[_to_out(db, j) for j in jobs], worker_online=online, worker_device=beat.device if online else None,
        max_upload_mb=s.upload_max_mb, per_day=s.upload_per_user_per_day,
        used_today=_count(db, UploadJob.user_id == user.id, UploadJob.created_at >= _since()),
        max_own_docs=s.upload_max_own_docs, own_docs=_own_docs(db, user),
    )


@router.post("", response_model=UploadCreated, dependencies=[Depends(upload_limiter)])
def create_upload(body: UploadCreate, db: Session = Depends(get_db),
                  user: User = Depends(require_login)) -> UploadCreated:
    s = get_settings()
    name = Path(body.filename).name
    if Path(name).suffix.lower() != ".pdf":
        raise HTTPException(400, "Chỉ nhận file PDF. Với PowerPoint, hãy lưu thành PDF (File → Save As → PDF) rồi tải lên.")
    if body.size_bytes > s.upload_max_mb * 1024 * 1024:
        raise HTTPException(413, f"File vượt quá {s.upload_max_mb} MB")
    if _count(db, UploadJob.user_id == user.id, UploadJob.created_at >= _since()) >= s.upload_per_user_per_day:
        raise HTTPException(429, f"Mỗi người được tải tối đa {s.upload_per_user_per_day} file mỗi ngày. Hãy thử lại vào ngày mai.")
    in_flight = _count(db, UploadJob.user_id == user.id, UploadJob.status.in_(IN_FLIGHT))
    if in_flight >= s.upload_max_in_flight:
        raise HTTPException(429, "Bạn đang có bài chờ xử lý. Đợi bài đó xong rồi tải tiếp.")
    if _own_docs(db, user) + in_flight >= s.upload_max_own_docs:
        raise HTTPException(429, f"Bạn đã có {s.upload_max_own_docs} bài riêng. Xoá bớt bài cũ để tải bài mới.")
    if _count(db, UploadJob.created_at >= _since()) >= s.upload_global_per_day:
        raise HTTPException(429, "Hệ thống đã nhận đủ số bài cho hôm nay. Hãy thử lại vào ngày mai.")

    key = f"uploads/{uuid4().hex}.pdf"
    url = _storage().signed_upload_url(key)
    job = UploadJob(user_id=user.id, filename=name, storage_key=key, size_bytes=body.size_bytes)
    db.add(job)
    db.commit()
    db.refresh(job)
    return UploadCreated(job=_to_out(db, job), upload_url=url)


@router.post("/{job_id}/submit", response_model=UploadJobOut)
def submit_upload(job_id: int, db: Session = Depends(get_db), user: User = Depends(require_login)) -> UploadJobOut:
    job = _get_mine(db, user, job_id)
    if job.status != "awaiting_file":
        return _to_out(db, job)
    storage = _storage()
    size = storage.size(job.storage_key)
    if size is None:
        raise HTTPException(400, "Chưa thấy file trên kho lưu trữ. Hãy tải lại.")
    if size > get_settings().upload_max_mb * 1024 * 1024:
        storage.remove(job.storage_key)
        job.status, job.error = "failed", f"File vượt quá {get_settings().upload_max_mb} MB"
    else:
        job.status, job.size_bytes = "pending", size
    db.commit()
    return _to_out(db, job)


@router.delete("/{job_id}", status_code=204)
def cancel_upload(job_id: int, db: Session = Depends(get_db), user: User = Depends(require_login)) -> Response:
    """Huỷ bài đang chờ, hoặc ẩn bài lỗi/đã xong khỏi danh sách. Bài máy đang xử lý thì không huỷ được."""
    job = _get_mine(db, user, job_id)
    was_waiting = job.status in ("awaiting_file", "pending")
    # Câu UPDATE có điều kiện: worker có thể vừa nhận việc giữa lúc đọc và lúc ghi
    done = db.execute(update(UploadJob).where(UploadJob.id == job.id, UploadJob.status != "processing")
                      .values(status="cancelled")).rowcount
    db.commit()
    if not done:
        raise HTTPException(409, "Máy đang xử lý bài này, không huỷ được nữa")
    if was_waiting:
        try:
            get_storage().remove(job.storage_key)
        except Exception:  # noqa: BLE001 - file thừa trên Storage không ảnh hưởng người dùng
            pass
    return Response(status_code=204)
