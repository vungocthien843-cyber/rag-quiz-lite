"""Trả ảnh slide nguồn để hiển thị khi xem lại và khi bấm trích dẫn.
Bản lite: ảnh của chunk = ảnh slide đầu của chunk, nằm trong Supabase Storage (bảng slide_assets)."""
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from sqlalchemy.orm import Session

from app import slides
from app.api.documents import image_response
from app.auth.access import can_view
from app.auth.deps import require_user
from app.db import get_db
from app.models import Chunk, Document, User

router = APIRouter(prefix="/chunks", tags=["chunks"], dependencies=[Depends(require_user)])


@router.get("/{chunk_id}/image")
def get_chunk_image(chunk_id: int, db: Session = Depends(get_db),
                    user: User | None = Depends(require_user)) -> Response:
    chunk = db.get(Chunk, chunk_id)
    doc = db.get(Document, chunk.document_id) if chunk else None
    if not chunk or not doc or not can_view(user, doc) or not chunk.slide_no:
        raise HTTPException(404, "Không có ảnh cho chunk này")
    return image_response(slides.slide_image(db, doc, chunk.slide_no))
