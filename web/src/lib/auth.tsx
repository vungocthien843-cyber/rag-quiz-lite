import { useQuery, useQueryClient } from "@tanstack/react-query";
import { createContext, useCallback, useContext, useEffect, type ReactNode } from "react";
import { ApiError, getJSON, onUnauthorized, sendJSON, setCsrfToken, startGoogleLogin } from "./api";
import type { AuthConfig, Me } from "./types";

interface AuthState {
  me: Me | null;
  loading: boolean;
  login: (next?: string) => void;
  guestLogin: () => Promise<void>;
  logout: (everywhere?: boolean) => Promise<void>;
}

const AuthContext = createContext<AuthState | null>(null);

/** Sau khi bấm Đăng xuất thì không tự vào bằng tài khoản khách nữa (nhớ trong tab này). */
const LOGGED_OUT = "rq_logged_out";
function loggedOutFlag(v?: boolean): boolean {
  try {
    if (v === true) sessionStorage.setItem(LOGGED_OUT, "1");
    else if (v === false) sessionStorage.removeItem(LOGGED_OUT);
    return sessionStorage.getItem(LOGGED_OUT) === "1";
  } catch {
    return false;
  }
}

export async function enterAsGuest(): Promise<Me> {
  const me = await sendJSON<Me>("/auth/guest", {});
  setCsrfToken(me.csrf_token);
  return me;
}

let guestInFlight: Promise<Me | null> | null = null;
/** Chế độ khách bật ở máy chủ thì tự tạo tài khoản khách. Nhiều yêu cầu 401 cùng lúc chỉ tạo một tài khoản. */
function autoGuest(): Promise<Me | null> {
  if (loggedOutFlag()) return Promise.resolve(null);
  guestInFlight ??= (async () => {
    try {
      const cfg = await getJSON<AuthConfig>("/auth/config");
      return cfg.guest_mode ? await enterAsGuest() : null;
    } catch {
      return null;
    } finally {
      guestInFlight = null;
    }
  })();
  return guestInFlight;
}

async function fetchMe(): Promise<Me | null> {
  try {
    const me = await getJSON<Me>("/auth/me");
    setCsrfToken(me.csrf_token);
    return me;
  } catch (e) {
    if (e instanceof ApiError && e.status === 401) {
      setCsrfToken(null);
      return autoGuest();
    }
    throw e;
  }
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const qc = useQueryClient();
  const { data, isPending } = useQuery({ queryKey: ["me"], queryFn: fetchMe, staleTime: 5 * 60_000, retry: 1 });

  useEffect(
    () =>
      onUnauthorized(() => {
        setCsrfToken(null);
        qc.setQueryData(["me"], null);
        void autoGuest().then((me) => {          // phiên khách hết hạn: cấp phiên khách mới
          if (me) {
            qc.setQueryData(["me"], me);
            void qc.invalidateQueries();
          }
        });
      }),
    [qc],
  );

  const logout = useCallback(
    async (everywhere = false) => {
      try {
        await sendJSON(everywhere ? "/auth/logout-all" : "/auth/logout", {});
      } finally {
        loggedOutFlag(true);
        setCsrfToken(null);
        qc.clear();
        qc.setQueryData(["me"], null);
      }
    },
    [qc],
  );

  const login = useCallback((next?: string) => {
    loggedOutFlag(false);
    startGoogleLogin(next);
  }, []);

  const guestLogin = useCallback(async () => {
    loggedOutFlag(false);
    const me = await enterAsGuest();
    qc.setQueryData(["me"], me);
  }, [qc]);

  return (
    <AuthContext.Provider value={{ me: data ?? null, loading: isPending, login, guestLogin, logout }}>
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth() {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth phải nằm trong AuthProvider");
  return ctx;
}
