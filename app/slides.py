"""Ảnh slide cho giao diện học và tô vàng câu trích dẫn trên slide.

Bản lite: PNG từng slide và PDF nguồn nằm trong Supabase Storage (bucket riêng tư), danh sách slide nằm trong
bảng slide_assets; cả hai do tools/sync_to_cloud.py đẩy lên từ bản đầy đủ. Ảnh thường trả bằng link ký có hạn;
ảnh có tô vàng câu trích thì tải PDF về /tmp rồi render bằng PyMuPDF như bản đầy đủ.
"""
import logging
import re
import threading
import unicodedata
from difflib import SequenceMatcher
from functools import lru_cache
from pathlib import Path

import pymupdf
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import get_config
from app.models import Document, SlideAsset
from app.storage import get_storage

log = logging.getLogger(__name__)

HIGHLIGHT_COLOR = (1.0, 0.86, 0.2)
# MuPDF không an toàn khi nhiều luồng dùng cùng lúc. FastAPI chạy endpoint đồng bộ trong threadpool, nên xem lại bài
# và ảnh slide tô vàng có thể gọi pymupdf song song → kẹt (14/11: /attempts/{id}/review treo khi các request chồng nhau).
# Mọi lần dùng pymupdf đi qua một khoá.
_PDF_LOCK = threading.Lock()
MIN_BLOCK_WORDS = 3         # chỉ tính các đoạn khớp liên tiếp từ 3 từ trở lên
MIN_COVERAGE = 0.5          # khớp dưới 50% số từ của câu trích → coi như không có trên slide này
EXACT_COVERAGE = 0.9        # khớp từ 90% → coi là đúng slide chứa câu trích


def slide_count(db: Session, document_id: int) -> int:
    return db.scalar(select(func.count()).where(SlideAsset.document_id == document_id)) or 0


def slide_sizes(db: Session, document_id: int) -> dict[int, tuple[int | None, int | None]]:
    """{slide_no: (rộng, cao)}; giao diện dùng để giữ chỗ khi ảnh chưa tải."""
    rows = db.execute(select(SlideAsset.slide_no, SlideAsset.width, SlideAsset.height)
                      .where(SlideAsset.document_id == document_id))
    return {no: (w, h) for no, w, h in rows}


def png_key(db: Session, document_id: int, slide_no: int) -> str | None:
    return db.scalar(select(SlideAsset.png_key).where(SlideAsset.document_id == document_id,
                                                      SlideAsset.slide_no == slide_no))


def pdf_path(doc: Document) -> Path | None:
    """PDF nguồn tải về /tmp (mỗi instance tải một lần). Lỗi mạng → None, giao diện vẫn có ảnh không tô."""
    if not doc.pdf_key:
        return None
    try:
        return get_storage().cached_file(doc.pdf_key)
    except Exception:  # noqa: BLE001
        log.exception("Không tải được PDF %s", doc.pdf_key)
        return None


def _norm(word: str) -> str:
    return re.sub(r"[^\w]+", "", unicodedata.normalize("NFC", word).lower())


def find_rects(page: pymupdf.Page, text: str) -> tuple[list, bool]:
    """So khớp theo từ (bỏ qua hoa/thường, dấu câu, xuống dòng, NFC/NFD) giữa câu trích và chữ trên trang.

    Trả (các hình chữ nhật cần tô - mỗi dòng một hình, có khớp gần như trọn câu hay không).
    Khớp dưới một nửa số từ thì coi như không tìm thấy để tránh tô nhầm."""
    words = [w for w in page.get_text("words") if _norm(w[4])]
    page_toks = [_norm(w[4]) for w in words]
    ev = [t for t in (_norm(x) for x in (text or "").split()) if t]
    if not ev or not page_toks:
        return [], False
    min_block = min(MIN_BLOCK_WORDS, len(ev))
    blocks = [b for b in SequenceMatcher(None, page_toks, ev, autojunk=False).get_matching_blocks()
              if b.size >= min_block]
    matched = sum(b.size for b in blocks)
    if matched < MIN_COVERAGE * len(ev):
        return [], False
    lines: dict[tuple, pymupdf.Rect] = {}
    for b in blocks:
        for w in words[b.a:b.a + b.size]:
            key = (w[5], w[6])                      # (block, line)
            r = pymupdf.Rect(w[:4])
            lines[key] = lines[key] | r if key in lines else r
    return list(lines.values()), matched >= EXACT_COVERAGE * len(ev)


@lru_cache(maxsize=128)
def _render(pdf: str, slide_no: int, highlight: str, dpi: int) -> bytes:
    with _PDF_LOCK, pymupdf.open(pdf) as doc:
        page = doc[slide_no - 1]
        rects, _ = find_rects(page, highlight)
        if rects:
            annot = page.add_highlight_annot(rects)
            annot.set_colors(stroke=HIGHLIGHT_COLOR)
            annot.update()
        return page.get_pixmap(dpi=dpi).tobytes("png")


def clear_cache() -> None:
    """Bỏ ảnh đã render và vị trí câu trích đã dò trong bộ nhớ."""
    _render.cache_clear()
    _locate.cache_clear()


def slide_image(db: Session, doc: Document, slide_no: int, highlight: str | None = None) -> bytes | str | None:
    """Có `highlight` và có PDF → PNG (bytes) render lại có tô vàng; còn lại → link ký (str) tới PNG trong Storage."""
    if highlight:
        pdf = pdf_path(doc)
        if pdf:
            return _render(str(pdf), slide_no, highlight.strip(), get_config().ingestion.render_dpi)
    key = png_key(db, doc.id, slide_no)
    if key:
        return get_storage().signed_url(key)
    pdf = pdf_path(doc)
    if pdf:
        return _render(str(pdf), slide_no, "", get_config().ingestion.render_dpi)
    return None


def locate(doc: Document, text: str, candidates: list[int]) -> int | None:
    """Tìm slide (trong các slide ứng viên) chứa câu trích; ưu tiên slide khớp nguyên câu.
    Kết quả được nhớ theo (file, câu trích, slide ứng viên): xem lại cùng câu hỏi lần sau không mở PDF nữa."""
    pdf = pdf_path(doc)
    if not pdf or not text:
        return None
    return _locate(str(pdf), text, tuple(candidates))


@lru_cache(maxsize=4096)
def _locate(pdf: str, text: str, candidates: tuple[int, ...]) -> int | None:
    partial = None
    with _PDF_LOCK, pymupdf.open(pdf) as d:
        for n in candidates:
            if not 1 <= n <= d.page_count:
                continue
            rects, exact = find_rects(d[n - 1], text)
            if exact:
                return n
            if rects and partial is None:
                partial = n
    return partial
