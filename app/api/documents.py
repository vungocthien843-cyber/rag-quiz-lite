"""Danh sách bài giảng, xem slide (có tô câu trích). Thư viện chung được đẩy lên từ bản đầy đủ bằng
tools/sync_to_cloud.py; slide riêng do sinh viên tải lên qua app/api/uploads.py (máy worker xử lý)."""
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import RedirectResponse, Response
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app import slides
from app.auth.access import can_edit, get_editable, get_visible, unrestricted, visible_clause
from app.auth.deps import require_user
from app.config import get_settings
from app.db import get_db
from app.models import Chunk, Document, Question, User
from app.schemas import DocumentOut, DocumentPatch, QuotaOut, SlideInfo, SlidesOut
from app.storage import StorageError

router = APIRouter(prefix="/documents", tags=["documents"], dependencies=[Depends(require_user)])


def _to_out(db: Session, doc: Document, user: User | None = None) -> DocumentOut:
    num_chunks = db.scalar(select(func.count()).where(Chunk.document_id == doc.id, Chunk.is_active))
    counts = dict(
        db.execute(
            select(Question.status, func.count()).where(Question.document_id == doc.id).group_by(Question.status)
        ).all()
    )
    return DocumentOut(
        id=doc.id, filename=doc.filename, session_no=doc.session_no, status=doc.status, error=doc.error,
        num_chunks=num_chunks or 0, num_accepted=counts.get("accepted", 0), num_rejected=counts.get("rejected", 0),
        num_slides=slides.slide_count(db, doc.id),
        is_shared=doc.is_shared, is_mine=user is not None and doc.owner_user_id == user.id,
        can_edit=can_edit(user, doc),
        owner_email=None,
    )


@router.get("", response_model=list[DocumentOut])
def list_documents(db: Session = Depends(get_db), user: User | None = Depends(require_user)) -> list[DocumentOut]:
    """Bài người dùng được xem, theo thứ tự thời gian tải."""
    docs = db.scalars(select(Document).where(visible_clause(user)).order_by(Document.created_at))
    return [_to_out(db, d, user) for d in docs]


@router.get("/quota", response_model=QuotaOut)
def get_quota(db: Session = Depends(get_db), user: User | None = Depends(require_user)) -> QuotaOut:
    """Hạn mức slide riêng (tải lên qua /uploads)."""
    s = get_settings()
    used = 0 if user is None else db.scalar(select(func.count()).select_from(Document).where(
        Document.is_active.is_(True), Document.owner_user_id == user.id, Document.is_shared.is_(False))) or 0
    return QuotaOut(unlimited=False, max_docs=s.upload_max_own_docs, used_docs=used, max_upload_mb=s.upload_max_mb)


@router.get("/{document_id}", response_model=DocumentOut)
def get_document(document_id: int, db: Session = Depends(get_db),
                 user: User | None = Depends(require_user)) -> DocumentOut:
    return _to_out(db, get_visible(db, user, document_id), user)


@router.patch("/{document_id}", response_model=DocumentOut)
def patch_document(document_id: int, body: DocumentPatch, db: Session = Depends(get_db),
                   user: User | None = Depends(require_user)) -> DocumentOut:
    doc = get_editable(db, user, document_id)
    if body.is_shared is not None and body.is_shared != doc.is_shared:
        if not unrestricted(user):
            raise HTTPException(403, "Chỉ quản trị viên được đưa bài vào hoặc ra khỏi thư viện chung")
        doc.is_shared = body.is_shared
    if "session_no" in body.model_fields_set:
        doc.session_no = body.session_no
    db.commit()
    return _to_out(db, doc, user)


@router.delete("/{document_id}", status_code=204)
def delete_document(document_id: int, db: Session = Depends(get_db),
                    user: User | None = Depends(require_user)) -> Response:
    """Ẩn bài khỏi bản online (is_active = false): không hiện trong thư viện, không dùng khi tạo đề và trợ lý.
    Câu hỏi, đề và bài làm cũ vẫn giữ để điểm các lần làm trước không đổi. Ảnh trong Storage giữ nguyên."""
    doc = get_editable(db, user, document_id)
    doc.is_active = False
    db.execute(update(Chunk).where(Chunk.document_id == doc.id).values(is_active=False))
    db.commit()
    slides.clear_cache()
    return Response(status_code=204)


@router.get("/{document_id}/slides", response_model=SlidesOut)
def list_slides(document_id: int, db: Session = Depends(get_db),
                user: User | None = Depends(require_user)) -> SlidesOut:
    """Tiêu đề và ghi chú giảng viên của từng slide (lấy từ chunk chứa slide đó)."""
    doc = get_visible(db, user, document_id)
    sizes = slides.slide_sizes(db, doc.id)
    n = max(sizes, default=0)
    chunks = list(db.scalars(select(Chunk).where(Chunk.document_id == doc.id, Chunk.is_active)
                             .order_by(Chunk.slide_no)))
    infos = []
    for no in range(1, n + 1):
        c = next((c for c in chunks if c.slide_no is not None and c.slide_no <= no <= (c.slide_end or c.slide_no)),
                 None)
        size = sizes.get(no) or (None, None)
        infos.append(SlideInfo(slide_no=no, title=c.title if c else None, notes=c.notes if c else None,
                               width=size[0], height=size[1]))
    return SlidesOut(document_id=doc.id, num_slides=n, slides=infos)


def slide_image_or_503(db: Session, doc: Document, slide_no: int, highlight: str | None = None) -> bytes | str | None:
    """Lỗi cấu hình kho ảnh → 503 kèm lý do (thay vì 500 không rõ nguyên nhân)."""
    try:
        return slides.slide_image(db, doc, slide_no, highlight)
    except StorageError as exc:
        raise HTTPException(503, str(exc)) from exc


def image_response(data: bytes | str | None) -> Response:
    """bytes → PNG (ảnh có tô vàng); str → chuyển hướng tới link ký của Supabase Storage."""
    if data is None:
        raise HTTPException(404, "Chưa có ảnh cho slide này")
    if isinstance(data, str):
        # link ký còn hạn signed_url_seconds; trình duyệt chỉ nên nhớ ngắn hơn hạn đó
        return RedirectResponse(data, status_code=302, headers={"Cache-Control": "private, max-age=600"})
    return Response(content=data, media_type="image/png", headers={"Cache-Control": "private, max-age=3600"})


@router.get("/{document_id}/slides/{slide_no}/image")
def get_slide_image(
    document_id: int,
    slide_no: int,
    highlight: str | None = Query(None, max_length=2000, description="Đoạn văn cần tô vàng trên slide"),
    db: Session = Depends(get_db),
    user: User | None = Depends(require_user),
) -> Response:
    doc = get_visible(db, user, document_id)
    if not 1 <= slide_no <= max(slides.slide_count(db, doc.id), 1):
        raise HTTPException(404, "Không có slide này")
    return image_response(slide_image_or_503(db, doc, slide_no, highlight))
