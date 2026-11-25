# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

Online, slimmed-down copy of the RAG Quiz system (full version lives in a separate repo, `D:\Project_NLP`). It runs on **Vercel + Supabase** and only serves students (no login: automatic guest accounts; Google login kept for admins): slide viewer, quiz creation/taking/review, cited chatbot, results, admin pages. There is **no** slide upload, question generation, local ML model or student experiment here — content is produced by the full version and pushed with `tools/sync_to_cloud.py`. Code comments, prompts and UI text are Vietnamese; keep them so.

Most of `app/` and `web/` was copied from the full version. When porting a fix from there, re-check the lite-specific points below rather than copying files wholesale.

## Commands

```
pip install -r requirements.txt pytest
pytest -q                                    # tests/test_lite.py: no DB, network or API keys needed (tests/test_guest.py skips)
TEST_DATABASE_URL=postgresql://... pytest -q   # also runs tests/test_guest.py against a Postgres with migrations 001-006 + 100 applied
pytest -q tests/test_lite.py::test_sync_helpers
uvicorn api.index:app --port 8000            # API at http://localhost:8000/api (needs .env)
cd web && npm ci && npm run build            # typecheck + build (same as Vercel)
cd web && API_PROXY_TARGET=http://localhost:8000/api npm run dev
python tools/sync_to_cloud.py --dry-run      # needs .env.sync and the full version's Docker db running
```

## Lite-specific architecture (differs from the full version)

- **Entry & routing:** `api/index.py` exposes `app` for Vercel. `app/main.py` mounts the real FastAPI app under `/api` because Vercel keeps the `/api/...` path when rewriting to the function (`vercel.json`). No startup lifespan; nothing heavy may be imported at module load — `tests/test_lite.py::test_no_heavy_libraries_loaded` enforces this (cold start ≈1 s).
- **Bundle size limit:** Vercel Python functions max 500 MB unzipped. Current deps ≈190 MB. Do not add litellm (≈250 MB with deps), torch/transformers, or pymupdf ≥ 2 (pulls onnxruntime). `app/llm_client.py` uses the `openai` SDK directly (lazy import); model names in `config.yaml` keep LiteLLM style `openai/<model>`.
- **DB:** Supabase transaction pooler → `app/db.py` uses `NullPool` and `prepare_threshold=None`. Schema = `migrations/001–006` (copied) + `100_lite.sql` (`slide_assets`, `documents.pdf_key`).
- **Retrieval:** `app/retrieval/embedder.py` calls DeepInfra's OpenAI-compatible embeddings API for `BAAI/bge-m3` — must stay the same model the full version used to embed chunks. Sparse branch uses Postgres `tsvector` (`retrieval.sparse_backend: tsvector`); no reranker.
- **Slides:** PNGs and source PDFs live in a private Supabase Storage bucket (`app/storage.py`). Plain images → 302 to a signed URL; highlighted evidence → PDF cached in `/tmp`, rendered with PyMuPDF (`app/slides.py`). Slide counts/sizes come from `slide_assets`, not the filesystem. `chunks.image_path` holds stale container paths from the full version — don't use it for file access.
- **No login for users — guest mode (`GUEST_MODE`, default true)**: `POST /api/auth/guest` makes a real `users` row (`code` starts with `guest-`, no email, never admin) plus a normal session cookie, so all access control and CSRF logic apply unchanged. The SPA auto-enters as guest on 401 (`web/src/lib/auth.tsx`, `web/src/pages/LoginPage.tsx`); guests have no logout. Google login survives only for admins via the hidden `/login?admin=1`. Guests are rate-limited in `app/auth/guest.py` (per-IP account creation, per-user and global daily chat quotas counted in the DB). Never use `AUTH_REQUIRED=false` on the public site: it makes anonymous callers unrestricted, including admin APIs.
- **Access control** is unchanged: every content read goes through `app/auth/access.py`.
- **Sync (`tools/sync_to_cloud.py`):** one-way upsert of `documents → chunks → questions → distractor_candidates` (shared + ready docs only, ids preserved, never deletes), skips `chunks.sparse` / `questions.stem_embedding`, keeps online-managed columns listed in `KEEP_ONLINE`, never touches users/attempts/responses/sessions/chat. Then uploads PNG/PDF and fills `slide_assets`.
