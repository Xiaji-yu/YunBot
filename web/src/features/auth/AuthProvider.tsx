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
  PASSWORD_CHANGE_REQUIRED_EVENT,
  readMustChangePassword,
  readSession,
  UNAUTHORIZED_EVENT,
  writeSession,
} from "../../lib/session";

interface AuthContextValue {
  session: string;
  mustChangePassword: boolean;
  login: (
    token: string,
    totpCode: string,
  ) => Promise<{ mustChangePassword: boolean }>;
  changePassword: (currentPassword: string, newPassword: string) => Promise<void>;
  logout: () => Promise<void>;
}

const AuthContext = createContext<AuthContextValue | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient();
  const [session, setSession] = useState(readSession);
  const [mustChangePassword, setMustChangePassword] = useState(
    () => Boolean(readSession()) && readMustChangePassword(),
  );

  const login = useCallback(async (token: string, totpCode: string) => {
    const result = await api.login(token, totpCode);
    writeSession(result.session);
    const nextSession = readSession() || result.session;
    setSession(nextSession);
    const required = result.must_change_password === true;
    setMustChangePassword(required);
    queryClient.clear();
    return { mustChangePassword: required };
  }, [queryClient]);

  const changePassword = useCallback(
    async (currentPassword: string, newPassword: string) => {
      const result = await api.changePassword(currentPassword, newPassword);
      writeSession(result.session);
      setSession(readSession() || result.session);
      setMustChangePassword(false);
      queryClient.clear();
    },
    [queryClient],
  );

  const logout = useCallback(async () => {
    await api.logout();
    clearSession();
    setSession(readSession());
    setMustChangePassword(false);
    queryClient.clear();
  }, [queryClient]);

  useEffect(() => {
    const onUnauthorized = () => {
      clearSession();
      setSession(readSession());
      setMustChangePassword(false);
      queryClient.clear();
    };
    const onPasswordChangeRequired = () => {
      setMustChangePassword(true);
    };
    window.addEventListener(UNAUTHORIZED_EVENT, onUnauthorized);
    window.addEventListener(
      PASSWORD_CHANGE_REQUIRED_EVENT,
      onPasswordChangeRequired,
    );
    return () => {
      window.removeEventListener(UNAUTHORIZED_EVENT, onUnauthorized);
      window.removeEventListener(
        PASSWORD_CHANGE_REQUIRED_EVENT,
        onPasswordChangeRequired,
      );
    };
  }, [queryClient]);

  const value = useMemo(
    () => ({ session, mustChangePassword, login, changePassword, logout }),
    [session, mustChangePassword, login, changePassword, logout],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  const value = useContext(AuthContext);
  if (!value) throw new Error("useAuth must be used inside AuthProvider");
  return value;
}
