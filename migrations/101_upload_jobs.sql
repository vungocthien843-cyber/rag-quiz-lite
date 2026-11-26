-- Bản lite: sinh viên tải PDF lên trang online, máy worker (Project_NLP/tools/worker.py) xử lý rồi đẩy kết quả lên.
-- Bảng riêng, không đụng id của documents (id tài liệu do worker cấp khi đồng bộ). Chạy lại an toàn.
CREATE TABLE IF NOT EXISTS upload_jobs (
  id           SERIAL PRIMARY KEY,
  user_id      INT  NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  filename     TEXT NOT NULL,
  storage_key  TEXT NOT NULL,                    -- uploads/<uuid>.pdf trong bucket slides
  size_bytes   BIGINT NOT NULL,
  status       TEXT NOT NULL DEFAULT 'awaiting_file',   -- awaiting_file → pending → processing → ready | failed | cancelled
  stage        TEXT,                             -- bước của pipeline đang chạy (parsing / embedding / generating / syncing)
  error        TEXT,
  document_id  INT REFERENCES documents(id) ON DELETE SET NULL,
  worker_id    TEXT,
  created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
  claimed_at   TIMESTAMPTZ,
  finished_at  TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS upload_jobs_status_idx ON upload_jobs (status, created_at);
CREATE INDEX IF NOT EXISTS upload_jobs_user_idx ON upload_jobs (user_id, created_at);

-- Worker ghi nhịp tim mỗi vài giây; trang web coi máy xử lý "đang bật" nếu nhịp tim gần đây.
CREATE TABLE IF NOT EXISTS worker_heartbeats (
  worker_id  TEXT PRIMARY KEY,
  seen_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
  device     TEXT                                 -- cuda / cpu, để hiện trên giao diện
);
