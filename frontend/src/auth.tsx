import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from "react";
import { api, setUnauthorizedHandler, type Dict, type Me } from "./api";

interface AuthState {
  me: Me | null;
  system: Dict | null;
  loading: boolean;
  login: (username: string, password: string) => Promise<void>;
  logout: () => Promise<void>;
  can: (permission: string) => boolean;
}

const AuthContext = createContext<AuthState | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [me, setMe] = useState<Me | null>(null);
  const [system, setSystem] = useState<Dict | null>(null);
  const [loading, setLoading] = useState(true);

  const loadSystem = useCallback(async () => {
    try {
      setSystem(await api.get<Dict>("/api/system"));
    } catch {
      setSystem(null);
    }
  }, []);

  useEffect(() => {
    setUnauthorizedHandler(() => setMe(null));
    api
      .get<Me>("/api/auth/me")
      .then(async (m) => {
        setMe(m);
        await loadSystem();
      })
      .catch(() => setMe(null))
      .finally(() => setLoading(false));
  }, [loadSystem]);

  useEffect(() => {
    if (!me) return;
    const timer = window.setInterval(() => { if (!document.hidden) void loadSystem(); }, 15000);
    return () => window.clearInterval(timer);
  }, [me, loadSystem]);

  const login = async (username: string, password: string) => {
    const r = await api.post<{ user: Me }>("/api/auth/login", { username, password });
    setMe(r.user);
    await loadSystem();
  };

  const logout = async () => {
    try {
      await api.post("/api/auth/logout");
    } finally {
      setMe(null);
    }
  };

  const can = (permission: string) => !!me?.permissions.includes(permission);

  return (
    <AuthContext.Provider value={{ me, system, loading, login, logout, can }}>{children}</AuthContext.Provider>
  );
}

export function useAuth(): AuthState {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth outside AuthProvider");
  return ctx;
}
