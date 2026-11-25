/** Trang vào hệ thống. Bản online không cần đăng nhập: trang tự cấp tài khoản khách rồi chuyển vào học.
 * Đăng nhập Google chỉ còn cho quản trị viên qua đường dẫn ẩn /login?admin=1 (hoặc khi máy chủ tắt GUEST_MODE). */
import { useQuery } from "@tanstack/react-query";
import { AlertCircle } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { Navigate, useSearchParams } from "react-router-dom";
import { GoogleIcon } from "@/components/GoogleIcon";
import { Button } from "@/components/ui/button";
import { FullPageSpinner } from "@/components/ui/spinner";
import { getJSON } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import type { AuthConfig } from "@/lib/types";

const ERRORS: Record<string, string> = {
  domain: "Chỉ tài khoản Google của trường (@ictu.edu.vn) được đăng nhập.",
  unverified: "Email của tài khoản Google này chưa được xác minh.",
  cancelled: "Bạn đã hủy đăng nhập.",
  expired: "Phiên đăng nhập đã quá hạn. Vui lòng thử lại.",
  state: "Yêu cầu đăng nhập không hợp lệ. Vui lòng thử lại.",
  token: "Không xác minh được tài khoản Google. Vui lòng thử lại.",
  google: "Không kết nối được Google. Vui lòng thử lại sau ít phút.",
  conflict: "Email này đã gắn với một tài khoản Google khác.",
};

export function LoginPage() {
  const { me, loading, login, guestLogin } = useAuth();
  const [params] = useSearchParams();
  const next = params.get("next") ?? "/";
  const error = params.get("error");
  const adminLogin = params.get("admin") === "1" || !!error;
  const cfg = useQuery({ queryKey: ["auth-config"], queryFn: () => getJSON<AuthConfig>("/auth/config"), staleTime: 5 * 60_000, retry: 1 });
  const guestMode = cfg.data?.guest_mode ?? false;

  const [guestError, setGuestError] = useState<string | null>(null);
  const started = useRef(false);
  const enterGuest = useCallback(async () => {
    setGuestError(null);
    try {
      await guestLogin();
    } catch (e) {
      setGuestError(e instanceof Error ? e.message : "Không vào được hệ thống. Vui lòng thử lại.");
    }
  }, [guestLogin]);

  // Tự vào học ngay, không hỏi gì (chỉ chạy một lần mỗi lần mở trang)
  useEffect(() => {
    if (loading || me || adminLogin || !guestMode || started.current) return;
    started.current = true;
    void enterGuest();
  }, [loading, me, adminLogin, guestMode, enterGuest]);

  if (loading) return <FullPageSpinner />;
  if (me) return <Navigate to={next} replace />;
  if (!adminLogin && (cfg.isPending || (guestMode && !guestError))) return <FullPageSpinner />;

  return (
    <main className="flex min-h-full items-center justify-center p-6 sm:p-12">
      <div className="w-full max-w-sm">
        <div className="mb-8 flex items-center gap-3">
          <img src="/logo-ictu.jpg" alt="" className="size-10 rounded-full" />
          <p className="font-semibold">ICTU · Trợ lý học tập</p>
        </div>

        {guestError && !adminLogin && (
          <>
            <div role="alert" className="flex gap-3 rounded-lg border border-red-200 bg-red-50 p-3 text-sm text-red-800">
              <AlertCircle className="mt-0.5 size-4 shrink-0" />
              <span>{guestError}</span>
            </div>
            <Button size="lg" className="mt-6 w-full" onClick={() => void enterGuest()}>
              Thử lại
            </Button>
          </>
        )}

        {(adminLogin || (!guestMode && !cfg.isPending)) && (
          <>
            <h2 className="text-2xl font-semibold tracking-tight">Đăng nhập quản trị</h2>
            {error && (
              <div role="alert" className="mt-6 flex gap-3 rounded-lg border border-red-200 bg-red-50 p-3 text-sm text-red-800">
                <AlertCircle className="mt-0.5 size-4 shrink-0" />
                <span>{ERRORS[error] ?? "Đăng nhập không thành công. Vui lòng thử lại."}</span>
              </div>
            )}
            <Button variant="secondary" size="lg" className="mt-8 w-full" onClick={() => login(next)}>
              <GoogleIcon className="size-5" />
              Đăng nhập bằng Google
            </Button>
          </>
        )}
      </div>
    </main>
  );
}
