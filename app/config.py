"""Cấu hình: bí mật và hạ tầng đọc từ biến môi trường (.env khi chạy local, Environment Variables trên Vercel),
tham số và tên model đọc từ config.yaml."""
from functools import lru_cache
from pathlib import Path
from typing import Literal

import yaml
from dotenv import load_dotenv
from pydantic import BaseModel, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# LiteLLM đọc OPENAI_API_KEY từ os.environ, nên nạp .env vào môi trường.
load_dotenv()


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str
    openai_api_key: str = ""
    config_path: Path = Path(__file__).resolve().parent.parent / "config.yaml"
    log_level: str = "INFO"

    # ---- Bản lite (Vercel): embedding qua API, ảnh slide trong Supabase Storage ----
    deepinfra_api_key: str = ""
    embedding_api_url: str = "https://api.deepinfra.com/v1/openai/embeddings"
    supabase_url: str = ""                         # https://<project>.supabase.co
    supabase_service_key: str = ""                 # service_role key: chỉ đặt ở server (Vercel), KHÔNG đưa ra giao diện
    storage_bucket: str = "slides"
    signed_url_seconds: int = 3600
    tmp_dir: Path = Path("/tmp/rag-quiz")          # Vercel chỉ cho ghi /tmp

    # ---- Đăng nhập Google (OpenID Connect) + phiên phía server, xem app/auth ----
    google_client_id: str = ""
    google_client_secret: str = ""
    google_allowed_domain: str = "ictu.edu.vn"     # chỉ nhận tài khoản @ictu.edu.vn (rỗng = không giới hạn)
    admin_emails: str = ""                         # bản online không còn vai trò quản trị; giữ để đọc cấu hình cũ
    public_base_url: str = "http://localhost:8080" # địa chỉ trình duyệt mở (nginx: / = giao diện, /api = API)
    session_secret: str = ""                       # khóa ký cookie tạm của luồng đăng nhập; bắt buộc khi bật đăng nhập
    session_cookie: str = "rq_session"
    session_idle_days: int = 7                     # không hoạt động quá số ngày này thì phải đăng nhập lại
    session_max_days: int = 30                     # hạn tuyệt đối của một phiên
    cookie_secure: bool = True                     # chạy http://localhost vẫn được (trình duyệt coi localhost là an toàn)
    # ---- Chế độ khách: vào học không cần Google, mỗi trình duyệt một tài khoản khách (app/auth/guest.py) ----
    guest_mode: bool = True                        # bản online mặc định không cần đăng nhập; GUEST_MODE=false để bắt đăng nhập Google
    guest_chat_per_user_per_day: int = 20          # số câu hỏi trợ lý mỗi khách mỗi 24 giờ
    guest_chat_global_per_day: int = 400           # tổng số câu hỏi trợ lý của mọi khách mỗi 24 giờ (trần chi phí OpenAI)
    guest_max_new_per_ip_per_day: int = 300        # số tài khoản khách tạo mới mỗi IP mỗi 24 giờ (cả lớp có thể chung một IP)
    # ---- Tải PDF lên (app/api/uploads.py): file vào thẳng Supabase Storage, máy worker xử lý ----
    upload_max_mb: int = 20                        # dung lượng tối đa một file PDF
    upload_per_user_per_day: int = 3               # số file mỗi người được tải lên mỗi 24 giờ
    upload_max_own_docs: int = 5                   # số slide riêng tối đa mỗi người (gồm cả bài đang chờ xử lý)
    upload_max_in_flight: int = 2                  # số bài mỗi người được chờ/xử lý cùng lúc
    upload_global_per_day: int = 30                # tổng số file của mọi người mỗi 24 giờ (trần chi phí OpenAI)
    worker_online_seconds: int = 120               # nhịp tim worker mới hơn chừng này giây thì coi là đang bật
    auth_required: bool = False                    # True: mọi API cần đăng nhập (bật khi bỏ giao diện Streamlit)

    @field_validator("*", mode="before")
    @classmethod
    def _strip(cls, v):
        """Bỏ khoảng trắng và dấu xuống dòng thừa ở đầu, cuối giá trị. Dán giá trị vào Vercel hay dính phím Enter,
        khiến DATABASE_URL kết thúc bằng ký tự xuống dòng (lỗi: database "postgres<xuống dòng>" does not exist)."""
        return v.strip() if isinstance(v, str) else v

    @property
    def admin_email_set(self) -> set[str]:
        return {e.strip().lower() for e in self.admin_emails.split(",") if e.strip()}



class ModelsConfig(BaseModel):
    """Bản lite chỉ còn chatbot gọi LLM; embedding gọi API (cùng model bge-m3 với vector đã lưu trong DB)."""
    chat_rewriter: str = "openai/gpt-6-luna"
    chat_answer: str = "openai/gpt-6-luna"
    embedding: str = "BAAI/bge-m3"


class LLMConfig(BaseModel):
    temperature_generate: float = 0.7
    temperature_judge: float = 0.0
    temperature_chat: float = 0.2
    timeout: int = 60
    max_retries: int = 3
    reasoning_effort: str | None = "none"


class IngestionConfig(BaseModel):
    render_dpi: int = 150                  # bản lite chỉ dùng khi render lại slide có tô vàng câu trích


class RetrievalConfig(BaseModel):
    top_n: int = 20
    k: int = 5
    rrf_k: int = 60
    sparse_backend: Literal["bge", "tsvector"] = "tsvector"   # lite: không có sparse bge-m3 qua API
    rerank: bool = False


class BankConfig(BaseModel):
    bloom_mix: dict[str, float] = {"remember": 0.4, "understand": 0.4, "apply": 0.2}


class ChatConfig(BaseModel):
    history_turns: int = 4
    max_context_chunks: int = 7
    min_dense_score: float = 0.35
    smalltalk_turns: int = 2


class CourseConfig(BaseModel):
    name: str = "Môn học"


class LearnerConfig(BaseModel):
    """v3, nhóm D: cá nhân hoá theo người học."""
    weakness_decay_days: float = 14        # nửa đời của điểm hiểu nhầm (ngày)
    weakness_top_k: int = 5                # số điểm yếu dùng khi tạo đề luyện điểm yếu
    # phân vị điểm độ khó ước lượng chia 3 mức (D4): dưới q1 = hard, trên q2 = easy
    difficulty_quantiles: tuple[float, float] = (1 / 3, 2 / 3)


class AppConfig(BaseModel):
    course: CourseConfig = CourseConfig()
    models: ModelsConfig = ModelsConfig()
    llm: LLMConfig = LLMConfig()
    ingestion: IngestionConfig = IngestionConfig()
    retrieval: RetrievalConfig = RetrievalConfig()
    bank: BankConfig = BankConfig()
    chat: ChatConfig = ChatConfig()
    learner: LearnerConfig = LearnerConfig()


@lru_cache
def get_settings() -> Settings:
    return Settings()


@lru_cache
def get_config() -> AppConfig:
    raw = get_settings().config_path.read_text(encoding="utf-8")
    return AppConfig(**yaml.safe_load(raw))
