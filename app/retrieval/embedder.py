"""bge-m3 qua API (DeepInfra, chuẩn OpenAI /v1/embeddings), không chạy model trong máy.

Cùng model BAAI/bge-m3 với bản đầy đủ đã dùng khi nạp slide, nên vector câu hỏi khớp với vector chunk đã lưu
trong DB, không phải embed lại. API chỉ trả vector dense; nhánh sparse của tìm kiếm dùng tsvector của Postgres
(retrieval.sparse_backend: tsvector).
"""
from dataclasses import dataclass

import httpx
import numpy as np

from app.config import get_config, get_settings
from app.models import EMBED_DIM
from app.singleton import thread_safe_cache


class EmbeddingUnavailable(RuntimeError):
    """Chưa cấu hình dịch vụ embedding (thiếu DEEPINFRA_API_KEY): tìm kiếm slide theo nghĩa không dùng được."""


@dataclass
class EmbeddingResult:
    dense: np.ndarray
    sparse: None = None


class Embedder:
    def __init__(self) -> None:
        s = get_settings()
        if not s.deepinfra_api_key:
            raise EmbeddingUnavailable("Chưa đặt DEEPINFRA_API_KEY (embedding câu hỏi cho trợ lý)")
        self.url = s.embedding_api_url
        self.model = get_config().models.embedding
        self.client = httpx.Client(timeout=20, headers={"Authorization": f"Bearer {s.deepinfra_api_key}"})

    def encode(self, texts: list[str]) -> list[EmbeddingResult]:
        if not texts:
            return []
        r = self.client.post(self.url, json={"model": self.model, "input": texts, "encoding_format": "float"})
        r.raise_for_status()
        data = sorted(r.json()["data"], key=lambda d: d["index"])
        out = []
        for d in data:
            v = np.asarray(d["embedding"], dtype=np.float32)
            if v.shape[0] != EMBED_DIM:
                raise RuntimeError(f"API embedding trả {v.shape[0]} chiều, DB cần {EMBED_DIM}")
            n = float(np.linalg.norm(v))
            out.append(EmbeddingResult(dense=v / n if n else v))   # bge-m3 bản local trả vector đã chuẩn hoá
        return out

    def encode_one(self, text: str) -> EmbeddingResult:
        return self.encode([text])[0]


@thread_safe_cache
def get_embedder() -> Embedder:
    return Embedder()
