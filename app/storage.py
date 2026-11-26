"""Supabase Storage tối giản (REST qua httpx): ảnh slide và PDF nguồn nằm trong bucket riêng tư.

Trình duyệt không bao giờ nhận service key: API kiểm tra quyền xem tài liệu rồi mới trả link ký có hạn
(signed URL) hoặc tự tải file về để render.
"""
from pathlib import Path
from urllib.parse import quote

import httpx

from app.config import get_settings
from app.singleton import thread_safe_cache


def auth_headers(key: str) -> dict[str, str]:
    """Khoá kiểu mới (sb_secret_...) không phải JWT: chỉ gửi qua header apikey. Khoá service_role cũ (JWT)
    gửi thêm Authorization: Bearer như trước."""
    h = {"apikey": key}
    if not key.startswith("sb_"):
        h["Authorization"] = f"Bearer {key}"
    return h


class StorageError(RuntimeError):
    """Kho ảnh chưa cấu hình hoặc từ chối yêu cầu; thông báo dành cho người quản trị, không chứa khoá."""


class Storage:
    def __init__(self) -> None:
        s = get_settings()
        if not s.supabase_url or not s.supabase_service_key:
            raise StorageError("Chưa đặt biến môi trường SUPABASE_URL hoặc SUPABASE_SERVICE_KEY")
        self.base = s.supabase_url.rstrip("/") + "/storage/v1"
        self.bucket = s.storage_bucket
        self.client = httpx.Client(timeout=30, headers=auth_headers(s.supabase_service_key))

    def _obj(self, key: str) -> str:
        return f"{self.bucket}/{quote(key)}"

    def signed_url(self, key: str, expires_in: int | None = None) -> str:
        try:
            r = self.client.post(f"{self.base}/object/sign/{self._obj(key)}",
                                 json={"expiresIn": expires_in or get_settings().signed_url_seconds})
        except httpx.HTTPError as exc:
            raise StorageError(f"Không kết nối được kho ảnh (kiểm tra SUPABASE_URL): {type(exc).__name__}") from exc
        if r.status_code in (400, 401, 403):
            raise StorageError(f"Kho ảnh từ chối khoá (HTTP {r.status_code}): kiểm tra SUPABASE_SERVICE_KEY là khoá sb_secret_...")
        r.raise_for_status()
        path = r.json().get("signedURL") or r.json()["signedUrl"]     # dạng "/object/sign/<bucket>/<key>?token=…"
        return self.base + path

    def signed_upload_url(self, key: str) -> str:
        """Link ký cho phép trình duyệt PUT thẳng một file vào Storage (không đi qua Vercel: giới hạn 4,5 MB)."""
        try:
            r = self.client.post(f"{self.base}/object/upload/sign/{self._obj(key)}")
        except httpx.HTTPError as exc:
            raise StorageError(f"Không kết nối được kho lưu trữ: {type(exc).__name__}") from exc
        if r.status_code in (400, 401, 403):
            raise StorageError(f"Kho lưu trữ từ chối tạo link tải lên (HTTP {r.status_code})")
        r.raise_for_status()
        return self.base + r.json()["url"]               # dạng "/object/upload/sign/<bucket>/<key>?token=…"

    def size(self, key: str) -> int | None:
        """Dung lượng file trên Storage, None nếu chưa có."""
        r = self.client.head(f"{self.base}/object/authenticated/{self._obj(key)}")
        if r.status_code >= 400:
            return None
        return int(r.headers.get("content-length", 0))

    def remove(self, *keys: str) -> None:
        if keys:
            self.client.request("DELETE", f"{self.base}/object/{self.bucket}", json={"prefixes": list(keys)})

    def download(self, key: str) -> bytes:
        r = self.client.get(f"{self.base}/object/authenticated/{self._obj(key)}")
        r.raise_for_status()
        return r.content

    def cached_file(self, key: str) -> Path:
        """Tải về /tmp một lần cho mỗi instance (PyMuPDF cần đường dẫn file)."""
        dest = get_settings().tmp_dir / key
        if not dest.is_file():
            dest.parent.mkdir(parents=True, exist_ok=True)
            tmp = dest.with_suffix(dest.suffix + ".part")
            tmp.write_bytes(self.download(key))
            tmp.replace(dest)
        return dest


@thread_safe_cache
def get_storage() -> Storage:
    return Storage()
