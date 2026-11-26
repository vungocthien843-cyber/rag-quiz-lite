/**
 * Tải PDF lên để hệ thống sinh đề. Trình duyệt đưa file thẳng vào Supabase Storage (link ký do API cấp),
 * rồi máy worker (bản đầy đủ, có GPU) xử lý và đẩy kết quả lên. Bài xong thành "Slide của bạn": chỉ mình bạn thấy.
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertCircle, CheckCircle2, Cpu, FileUp, Loader2, X } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { getJSON, putToSignedUrl, request, sendJSON } from "@/lib/api";
import type { UploadJob, UploadsInfo } from "@/lib/types";
import { cn } from "@/lib/utils";

const ACTIVE = new Set(["awaiting_file", "pending", "processing"]);

/** Các bước máy worker báo về (upload_jobs.stage), theo thứ tự. */
const STAGES: { key: string; label: string }[] = [
  { key: "queued", label: "Máy xử lý đã nhận bài" },
  { key: "downloading", label: "Đang tải file về máy xử lý" },
  { key: "parsing", label: "Đọc nội dung slide" },
  { key: "embedding", label: "Tạo chỉ mục tìm kiếm" },
  { key: "generating", label: "Sinh câu hỏi trắc nghiệm" },
  { key: "syncing", label: "Đưa bài lên hệ thống" },
];

export function useUploads() {
  return useQuery({
    queryKey: ["uploads"],
    queryFn: () => getJSON<UploadsInfo>("/uploads"),
    // Có bài đang chờ/xử lý: hỏi lại 4 giây/lần; không thì 30 giây/lần (để biết máy xử lý bật hay tắt)
    refetchInterval: (q) => (q.state.data?.jobs.some((j) => ACTIVE.has(j.status)) ? 4000 : 30000),
  });
}

function JobStatus({ job, online }: { job: UploadJob; online: boolean }) {
  if (job.status === "awaiting_file") return <p className="text-xs text-muted">Đang tải file lên…</p>;
  if (job.status === "pending")
    return (
      <p className="text-xs text-muted">
        {online ? (job.position ? `Đang chờ, còn ${job.position} bài phía trước` : "Sắp được xử lý") : "Đang chờ máy xử lý bật lên"}
      </p>
    );
  if (job.status === "processing") {
    const cur = Math.max(0, STAGES.findIndex((s) => s.key === job.stage));
    return (
      <div className="mt-1.5">
        <div className="flex gap-1" aria-hidden>
          {STAGES.map((s, i) => (
            <span key={s.key} className={cn("h-1 flex-1 rounded-full", i < cur ? "bg-brand-600" : i === cur ? "animate-pulse bg-brand-500" : "bg-brand-100")} />
          ))}
        </div>
        <p className="mt-1 text-xs text-muted">
          Bước {cur + 1}/{STAGES.length}: {STAGES[cur].label}…
        </p>
      </div>
    );
  }
  if (job.status === "ready")
    return (
      <p className="flex items-center gap-1 text-xs text-emerald-700">
        <CheckCircle2 className="size-3" /> Xong, bài đã có trong “Slide của bạn”
      </p>
    );
  return (
    <p className="flex items-start gap-1 text-xs text-red-700">
      <AlertCircle className="mt-0.5 size-3 shrink-0" /> {job.error || "Xử lý lỗi"}
    </p>
  );
}

/** Danh sách bài đã tải lên gần đây và tiến độ của từng bài. */
export function UploadJobs({ onOpen }: { onOpen: (docId: number) => void }) {
  const uploads = useUploads();
  const qc = useQueryClient();
  const seenReady = useRef<Set<number>>(new Set());
  const data = uploads.data;

  // Bài vừa xong: làm mới thư viện để bài hiện ra
  useEffect(() => {
    const fresh = data?.jobs.filter((j) => j.status === "ready" && !seenReady.current.has(j.id)) ?? [];
    if (fresh.length) {
      fresh.forEach((j) => seenReady.current.add(j.id));
      qc.invalidateQueries({ queryKey: ["documents"] });
      qc.invalidateQueries({ queryKey: ["quota"] });
    }
  }, [data, qc]);

  const dismiss = useMutation({
    mutationFn: (id: number) => request(`/uploads/${id}`, { method: "DELETE" }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["uploads"] }),
  });

  if (!data || data.jobs.length === 0) return null;
  return (
    <section className="mt-4">
      <h3 className="px-1 text-xs font-semibold uppercase tracking-wide text-muted">Bài tải lên gần đây</h3>
      <ul className="mt-1 space-y-1">
        {data.jobs.map((j) => (
          <li key={j.id} className="group relative rounded-lg border border-line bg-white px-3 py-2">
            <div className="flex items-start gap-2 pr-5">
              {ACTIVE.has(j.status) ? (
                <Loader2 className="mt-0.5 size-4 shrink-0 animate-spin text-brand-600" />
              ) : (
                <FileUp className="mt-0.5 size-4 shrink-0 text-muted" />
              )}
              <div className="min-w-0 flex-1">
                <p className="break-all text-sm leading-snug">{j.filename}</p>
                <JobStatus job={j} online={data.worker_online} />
                {j.status === "ready" && j.document_id && (
                  <button onClick={() => onOpen(j.document_id!)} className="mt-1 text-xs font-medium text-brand-700 hover:underline cursor-pointer">
                    Mở bài
                  </button>
                )}
              </div>
            </div>
            {j.status !== "processing" && (
              <button
                onClick={() => dismiss.mutate(j.id)}
                aria-label={ACTIVE.has(j.status) ? `Huỷ ${j.filename}` : `Ẩn ${j.filename}`}
                title={ACTIVE.has(j.status) ? "Huỷ bài này" : "Ẩn khỏi danh sách"}
                className="absolute right-1.5 top-1.5 rounded p-1 text-muted hover:bg-brand-50 cursor-pointer"
              >
                <X className="size-3.5" />
              </button>
            )}
          </li>
        ))}
      </ul>
    </section>
  );
}

/** Ô chọn file và tải lên (3 bước: xin link ký → PUT vào Storage → báo đã xong để vào hàng đợi). */
export function UploadBox({ onClose }: { onClose: () => void }) {
  const qc = useQueryClient();
  const uploads = useUploads();
  const input = useRef<HTMLInputElement>(null);
  const [file, setFile] = useState<File | null>(null);
  const [drag, setDrag] = useState(false);
  const [pct, setPct] = useState(0);
  const [err, setErr] = useState<string | null>(null);
  const info = uploads.data;
  const maxMb = info?.max_upload_mb ?? 20;

  const pick = (f: File | undefined) => {
    setErr(null);
    if (!f) return;
    if (!f.name.toLowerCase().endsWith(".pdf"))
      return setErr("Chỉ nhận file PDF. Với PowerPoint, hãy lưu thành PDF (File → Save As → PDF) rồi tải lên.");
    if (f.size > maxMb * 1024 * 1024) return setErr(`File vượt quá ${maxMb} MB`);
    setFile(f);
  };

  const up = useMutation({
    mutationFn: async () => {
      setPct(0);
      const created = await sendJSON<{ job: UploadJob; upload_url: string }>("/uploads", { filename: file!.name, size_bytes: file!.size });
      try {
        await putToSignedUrl(created.upload_url, file!, setPct);
      } catch (e) {
        await request(`/uploads/${created.job.id}`, { method: "DELETE" }).catch(() => undefined);
        throw e;
      }
      return sendJSON<UploadJob>(`/uploads/${created.job.id}/submit`, {});
    },
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["uploads"] });
      setFile(null);
      onClose();
    },
    onError: (e: Error) => setErr(e.message),
  });

  return (
    <div className="rounded-xl border border-line bg-white p-3">
      <div className="mb-2 flex items-center justify-between">
        <p className="text-sm font-semibold">Tải slide lên để sinh đề</p>
        <button onClick={onClose} aria-label="Đóng" className="rounded p-1 text-muted hover:bg-brand-50 cursor-pointer">
          <X className="size-4" />
        </button>
      </div>
      <div
        role="button"
        tabIndex={0}
        onClick={() => input.current?.click()}
        onKeyDown={(e) => (e.key === "Enter" || e.key === " ") && input.current?.click()}
        onDragOver={(e) => {
          e.preventDefault();
          setDrag(true);
        }}
        onDragLeave={() => setDrag(false)}
        onDrop={(e) => {
          e.preventDefault();
          setDrag(false);
          pick(e.dataTransfer.files[0]);
        }}
        className={cn(
          "grid cursor-pointer place-items-center rounded-lg border-2 border-dashed px-3 py-5 text-center text-sm transition-colors",
          drag ? "border-brand-500 bg-brand-50" : "border-line hover:border-brand-200 hover:bg-brand-50/50",
        )}
      >
        <FileUp className="mb-1 size-5 text-brand-600" />
        {file ? <span className="break-all font-medium">{file.name}</span> : <span>Kéo thả hoặc bấm để chọn file</span>}
        <span className="mt-0.5 text-xs text-muted">PDF · tối đa {maxMb} MB</span>
      </div>
      <input ref={input} type="file" accept=".pdf,application/pdf" hidden onChange={(e) => pick(e.target.files?.[0])} />

      {info && (
        <p className="mt-2 text-xs text-muted">
          Hôm nay bạn đã tải {info.used_today}/{info.per_day} file · đang có {info.own_docs}/{info.max_own_docs} bài riêng. Slide bạn tải lên chỉ
          mình bạn thấy.
        </p>
      )}
      {info && (
        <p className={cn("mt-1 flex items-center gap-1 text-xs", info.worker_online ? "text-emerald-700" : "text-amber-700")}>
          <Cpu className="size-3" />
          {info.worker_online
            ? `Máy xử lý đang bật${info.worker_device?.startsWith("cuda") ? " (GPU)" : ""}: thường mất vài phút mỗi bài`
            : "Máy xử lý đang tắt: bài sẽ nằm chờ đến khi máy bật lại"}
        </p>
      )}
      {err && (
        <p role="alert" className="mt-2 text-xs text-red-700">
          {err}
        </p>
      )}
      {up.isPending && (
        <div className="mt-2 h-1.5 overflow-hidden rounded-full bg-brand-100" aria-label={`Đang tải ${pct}%`}>
          <div className="h-full bg-brand-600 transition-[width]" style={{ width: `${pct}%` }} />
        </div>
      )}
      <Button className="mt-3 w-full" disabled={!file || up.isPending} onClick={() => up.mutate()}>
        {up.isPending ? `Đang tải lên ${pct}%` : "Tải lên và tạo câu hỏi"}
      </Button>
    </div>
  );
}
