import { createContext, useCallback, useContext, useEffect, useState } from "react";
import axios from "axios";

import {
  clearStoredApiKey,
  fetchSettings,
  getApiError,
  setStoredApiKey,
} from "../lib/api";
import { inputClass } from "./Ui";

interface AuthActor {
  actor_id: string;
  role: string;
}

interface AuthContextValue {
  actor: AuthActor | null;
  requiresAuth: boolean;
  signOut: () => void;
}

const AuthContext = createContext<AuthContextValue>({
  actor: null,
  requiresAuth: false,
  signOut: () => undefined,
});

export function useAuth(): AuthContextValue {
  return useContext(AuthContext);
}

export default function AuthGate({ children }: { children: React.ReactNode }) {
  const [status, setStatus] = useState<"checking" | "ready" | "login">("checking");
  const [requiresAuth, setRequiresAuth] = useState(false);
  const [actor, setActor] = useState<AuthActor | null>(null);
  const [token, setToken] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const checkSession = useCallback(async () => {
    try {
      const data = await fetchSettings();
      if (!data.security.authentication_enabled) {
        setRequiresAuth(false);
      }
      setActor(data.current_actor ?? null);
      setError(null);
      setStatus("ready");
    } catch (err) {
      const code = axios.isAxiosError(err) ? err.response?.status : undefined;
      if (code === 401) {
        clearStoredApiKey();
        setRequiresAuth(true);
        setError(null);
        setStatus("login");
        return;
      }
      if (code === 403) {
        setRequiresAuth(true);
        setError("This token is valid but needs Operator or Admin access.");
        setStatus("login");
        return;
      }
      setError(getApiError(err, "Could not reach the backend API."));
      setStatus("login");
    }
  }, []);

  useEffect(() => {
    void checkSession();
  }, [checkSession]);

  const handleSignIn = async (event: React.FormEvent) => {
    event.preventDefault();
    const trimmed = token.trim();
    if (!trimmed) {
      setError("Enter an Operator or Admin API key token.");
      return;
    }
    setBusy(true);
    setError(null);
    setStoredApiKey(trimmed);
    try {
      const data = await fetchSettings();
      setActor(data.current_actor ?? null);
      setRequiresAuth(true);
      setToken("");
      setStatus("ready");
    } catch (err) {
      const code = axios.isAxiosError(err) ? err.response?.status : undefined;
      clearStoredApiKey();
      if (code === 403) {
        setError("This token is valid but needs Operator or Admin access.");
      } else if (code === 401) {
        setError("Invalid API key token.");
      } else {
        setError(getApiError(err, "Sign in failed."));
      }
    } finally {
      setBusy(false);
    }
  };

  const signOut = () => {
    clearStoredApiKey();
    setActor(null);
    setToken("");
    setError(null);
    setRequiresAuth(true);
    setStatus("login");
  };

  if (status === "checking") {
    return (
      <div className="flex min-h-screen items-center justify-center bg-[#030504] text-[13px] text-white/60">
        Checking access…
      </div>
    );
  }

  if (status === "login") {
    return (
      <div className="flex min-h-screen items-center justify-center bg-[#030504] px-4">
        <form onSubmit={handleSignIn} className="card w-full max-w-sm space-y-4 p-6">
          <div>
            <div className="overline-tag">RecoverAI</div>
            <h1 className="mt-1 text-[20px] font-semibold text-white">Sign in</h1>
          </div>
          <p className="text-[12px] leading-relaxed text-white/60">
            Authentication is enabled. Enter an Operator or Admin API key token from{" "}
            <span className="font-mono text-white/75">backend/.env</span> (API_KEYS).
          </p>
          <label className="block">
            <span className="field-label">API key token</span>
            <input
              type="password"
              autoFocus
              value={token}
              onChange={(event) => setToken(event.target.value)}
              placeholder="Operator or Admin token"
              autoComplete="off"
              className={inputClass}
            />
          </label>
          {error && (
            <div className="rounded-[8px] border border-[#EF4444]/25 bg-[#EF4444]/10 px-3 py-2 text-[12px] text-[#F87171]">
              {error}
            </div>
          )}
          <button type="submit" disabled={busy} className="btn-primary w-full justify-center">
            {busy ? "Signing in…" : "Sign in"}
          </button>
        </form>
      </div>
    );
  }

  return (
    <AuthContext.Provider value={{ actor, requiresAuth, signOut }}>
      {children}
    </AuthContext.Provider>
  );
}
