import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react";
import { useQueryClient } from "@tanstack/react-query";
import { api } from "../../lib/api/client";
import {
  clearSession,
  readSession,
  UNAUTHORIZED_EVENT,
  writeSession,
} from "../../lib/session";

interface AuthContextValue {
  session: string;
  login: (token: string, totpCode: string) => Promise<void>;
  logout: () => Promise<void>;
}

const AuthContext = createContext<AuthContextValue | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient();
  const [session, setSession] = useState(readSession);

  const login = useCallback(async (token: string, totpCode: string) => {
    const result = await api.login(token, totpCode);
    writeSession(result.session);
    setSession(readSession() || result.session);
    queryClient.clear();
  }, [queryClient]);

  const logout = useCallback(async () => {
    await api.logout();
    clearSession();
    setSession(readSession());
    queryClient.clear();
  }, [queryClient]);

  useEffect(() => {
    const onUnauthorized = () => {
      clearSession();
      setSession(readSession());
      queryClient.clear();
    };
    window.addEventListener(UNAUTHORIZED_EVENT, onUnauthorized);
    return () => window.removeEventListener(UNAUTHORIZED_EVENT, onUnauthorized);
  }, [queryClient]);

  const value = useMemo(
    () => ({ session, login, logout }),
    [session, login, logout],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  const value = useContext(AuthContext);
  if (!value) throw new Error("useAuth must be used inside AuthProvider");
  return value;
}
