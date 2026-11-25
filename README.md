# RAG Quiz (bản online rút gọn)

Bản rút gọn của hệ thống RAG Quiz, chạy trên **Vercel + Supabase** cho sinh viên dùng. Có các chức năng:
- vào học không cần đăng nhập (đăng nhập Google chỉ còn cho quản trị viên),
- xem slide,
- tạo đề, làm bài, xem lại (có chẩn đoán hiểu nhầm và câu trích tô vàng trên slide),
- chatbot có trích dẫn,
- kết quả của tôi,
- trang quản trị.

**Không có** tải slide lên, sinh câu hỏi, thử nghiệm sinh viên. Những việc đó làm ở **bản đầy đủ** (repo `Project_NLP`, chạy Docker trên máy cá nhân), rồi đẩy nội dung lên đây bằng `tools/sync_to_cloud.py`.

```
Máy cá nhân: Project_NLP (Docker) ── tools/sync_to_cloud.py ──► Supabase (Postgres + pgvector, Storage "slides")
                                                                      ▲
Trình duyệt ──► Vercel: web/ (React) + api/index.py (FastAPI, /api/*) ─┘──► OpenAI (chat) · DeepInfra (embed bge-m3)
```

## Khác bản đầy đủ

| | Bản đầy đủ | Bản lite |
|---|---|---|
| Embedding câu hỏi chat | bge-m3 chạy local | bge-m3 qua API DeepInfra (cùng model → vector cũ trong DB vẫn dùng được) |
| Tìm kiếm sparse | sparse bge-m3 | `tsvector` của Postgres |
| Ảnh slide, PDF | ổ đĩa `data/renders` | Supabase Storage, bucket riêng tư, trả link ký có hạn |
| Thư viện Python | torch, transformers, FlagEmbedding… | không có model nào (`requirements.txt`) |

## Triển khai lần đầu

### 1. Supabase
1. Tạo project mới.
2. Vào **SQL Editor**, chạy lần lượt các file trong `migrations/`: `001` → `006`, rồi `100_lite.sql`. File `001` đã tự bật extension `vector`.
3. Vào **Storage**, tạo bucket tên `slides`, **không** bật Public.
4. Ghi lại các thông tin sau:
   - **Project Settings → API:** Project URL và `service_role` key.
   - **Project Settings → Database → Connection string:**
     - Transaction pooler (cổng 6543) cho Vercel.
     - Session pooler hoặc Direct (cổng 5432) cho script đồng bộ.

### 2. Đẩy nội dung bài giảng
Bật Docker của bản đầy đủ. Ở thư mục repo này:
```
cp .env.sync.example .env.sync         # điền LOCAL_DATABASE_URL, CLOUD_DATABASE_URL, SUPABASE_URL, SUPABASE_SERVICE_KEY
pip install -r requirements-sync.txt
python tools/sync_to_cloud.py --dry-run
python tools/sync_to_cloud.py
```

Script chỉ đẩy những bài **trong thư viện chung và đã xử lý xong**: tài liệu, chunk, câu hỏi, ứng viên đáp án nhiễu, ảnh slide và PDF nguồn. Script không bao giờ ghi vào tài khoản, bài làm, hồ sơ hiểu nhầm hay hội thoại trên online. Chạy lại bao nhiêu lần cũng được.

### 3. Google OAuth
Trong Google Cloud Console, vào OAuth client đang dùng và thêm redirect URI `https://<ten-project>.vercel.app/api/auth/callback`.

### 4. Vercel
1. Push repo này lên GitHub, rồi vào Vercel → **Add New Project** và chọn repo. Root directory để mặc định (thư mục gốc). `vercel.json` đã khai báo cách build.
2. Vào **Settings → Environment Variables**, điền mọi biến trong `.env.example`. `DATABASE_URL` dùng chuỗi **Transaction pooler** (cổng 6543).
3. Deploy. Mở `https://<ten-project>.vercel.app/api/health`, phải thấy `{"status":"ok"}`.

## Không cần đăng nhập (chế độ khách, mặc định bật)
Người dùng mở trang là vào học ngay: mỗi trình duyệt tự được cấp một tài khoản khách riêng, không có màn hình đăng nhập.

- Khách làm đề, xem lại, xem kết quả và hỏi trợ lý; dữ liệu của mỗi khách tách biệt và gắn với cookie của trình duyệt đó
  (xoá cookie là mất lịch sử).
- Khách **không bao giờ có quyền quản trị**. Quản trị viên vào bằng đường dẫn ẩn `/login?admin=1` (đăng nhập Google,
  email nằm trong `ADMIN_EMAILS`; cần redirect URI `<PUBLIC_BASE_URL>/api/auth/callback` trong Google Cloud).
- Trợ lý gọi OpenAI nên bị giới hạn: mỗi khách `GUEST_CHAT_PER_USER_PER_DAY` câu/ngày (mặc định 20) và mọi khách cộng lại
  `GUEST_CHAT_GLOBAL_PER_DAY` câu/ngày (mặc định 400). Nên đặt thêm hạn mức chi tiêu hàng tháng trên tài khoản OpenAI.
- Muốn bắt buộc đăng nhập Google như bản đầy đủ: đặt `GUEST_MODE=false` trên Vercel rồi Redeploy.

## Thêm bài giảng mới
1. Ở bản đầy đủ, tải slide lên và chờ sinh xong câu hỏi. Bài phải nằm trong **thư viện chung**.
2. Ở repo này, chạy `python tools/sync_to_cloud.py --doc <id bài>`.

Không cần deploy lại Vercel.

## Chạy thử trên máy
```
pip install -r requirements.txt pytest
pytest -q                                   # test không cần DB/mạng
cp .env.example .env                        # điền như trên, PUBLIC_BASE_URL=http://localhost:8080
uvicorn api.index:app --port 8000           # API ở http://localhost:8000/api
cd web && npm ci && API_PROXY_TARGET=http://localhost:8000/api npm run dev   # http://localhost:8080
```
Chạy thử trên máy thì phải thêm `http://localhost:8080/api/auth/callback` vào redirect URI của Google.

## Giới hạn cần biết
- **Supabase miễn phí:** DB 500 MB, Storage 1 GB. Project tự tạm dừng khi một tuần không có truy cập. Bản online không đẩy cột `sparse` và `stem_embedding` để tiết kiệm dung lượng.
- **Vercel Hobby:** mỗi request tối đa 60 giây (đặt trong `vercel.json`).
  - Lần chat đầu tiên của mỗi instance chậm thêm vài giây vì phải nạp `litellm`.
  - Lần đầu tô vàng một bài phải tải PDF về `/tmp`.
- **Giới hạn tần suất đăng nhập** đếm trong bộ nhớ từng instance, nên trên serverless chỉ có tác dụng một phần.
- **Code sao chép từ bản đầy đủ:** sửa lỗi ở bên đó phải chép tay sang đây.
