import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api, tokenStore, unwrap, type Schemas } from "./api/client";

type AuthState = {
  token: string | null;
  me: Schemas["MeOut"] | undefined;
  loading: boolean;
  signIn: (token: string) => void;
  signOut: () => void;
  /** Whether this person's roles in the project allow something. The API decides; this only hides buttons. */
  can: (projectId: string, permission: string) => boolean;
};

const AuthContext = createContext<AuthState | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [token, setToken] = useState<string | null>(() => tokenStore.get());
  const qc = useQueryClient();
  const me = useQuery({
    queryKey: ["me", token],
    queryFn: () => unwrap(api.GET("/api/v1/me")),
    enabled: !!token,
    retry: false,
  });

  const signOut = useCallback(() => {
    const current = tokenStore.get();
    if (current) {
      // Revoke the session server-side; sign out locally regardless of the outcome.
      void fetch("/api/v1/auth/logout", {
        method: "POST",
        headers: { Authorization: `Bearer ${current}` },
      }).catch(() => undefined);
    }
    tokenStore.set(null);
    setToken(null);
    qc.clear();
  }, [qc]);

  useEffect(() => {
    const onUnauthorized = () => signOut();
    window.addEventListener("asw:unauthorized", onUnauthorized);
    return () => window.removeEventListener("asw:unauthorized", onUnauthorized);
  }, [signOut]);

  const value = useMemo<AuthState>(
    () => ({
      token,
      me: me.data,
      loading: !!token && me.isLoading,
      signIn: (t: string) => {
        tokenStore.set(t);
        setToken(t);
      },
      signOut,
      can: (projectId: string, permission: string) =>
        me.data?.project_permissions[projectId]?.includes(permission) ?? false,
    }),
    [token, me.data, me.isLoading, signOut],
  );
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthState {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth outside AuthProvider");
  return ctx;
}
