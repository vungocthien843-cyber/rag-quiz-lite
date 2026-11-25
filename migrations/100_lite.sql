-- Bản lite: ảnh slide và PDF nguồn nằm trong Supabase Storage thay cho ổ đĩa data/renders.
-- tools/sync_to_cloud.py ghi hai chỗ này.
CREATE TABLE IF NOT EXISTS slide_assets (
  document_id INT  NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
  slide_no    INT  NOT NULL,
  width       INT,
  height      INT,
  png_key     TEXT NOT NULL,
  PRIMARY KEY (document_id, slide_no)
);
ALTER TABLE documents ADD COLUMN IF NOT EXISTS pdf_key TEXT;
