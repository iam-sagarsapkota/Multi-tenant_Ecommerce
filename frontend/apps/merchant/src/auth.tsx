import {
  api,
  refreshSession,
  setAccessToken,
  setTenantId,
  type Schemas,
} from "@saas/api-client";
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react";

type User = Schemas["User"];
type Store = Schemas["Tenant"];
type Status = "loading" | "anonymous" | "authenticated";

interface Auth {
  status: Status;
  user: User | null;
  stores: Store[];
  store: Store | null;
  startSession: (
    session: { access: string; user: User },
    preferStoreId?: string,
  ) => Promise<void>;
  logout: () => Promise<void>;
  selectStore: (id: string) => void;
}

const AuthContext = createContext<Auth | null>(null);
const STORE_KEY = "merchant.storeId";

export function AuthProvider({ children }: { children: ReactNode }) {
  const [status, setStatus] = useState<Status>("loading");
  const [user, setUser] = useState<User | null>(null);
  const [stores, setStores] = useState<Store[]>([]);
  const [store, setStore] = useState<Store | null>(null);

  const selectStore = useCallback(
    (id: string) => {
      const next = stores.find((s) => s.id === id) ?? null;
      setTenantId(next?.id ?? null);
      setStore(next);
      if (next) localStorage.setItem(STORE_KEY, next.id);
    },
    [stores],
  );

  const startSession = useCallback(
    async (session: { access: string; user: User }, preferStoreId?: string) => {
      setAccessToken(session.access);
      const { data } = await api.GET("/api/v1/auth/me/stores/");
      const list = data ?? [];
      const wanted = preferStoreId ?? localStorage.getItem(STORE_KEY);
      const chosen = list.find((s) => s.id === wanted) ?? list[0] ?? null;
      setTenantId(chosen?.id ?? null);
      setUser(session.user);
      setStores(list);
      setStore(chosen);
      setStatus("authenticated");
    },
    [],
  );

  const logout = useCallback(async () => {
    await api.POST("/api/v1/auth/logout/");
    setAccessToken(null);
    setTenantId(null);
    setUser(null);
    setStores([]);
    setStore(null);
    setStatus("anonymous");
  }, []);

  // Restore the session from the refresh cookie on page load.
  useEffect(() => {
    refreshSession().then((session) =>
      session ? startSession(session) : setStatus("anonymous"),
    );
  }, [startSession]);

  const value = useMemo(
    () => ({ status, user, stores, store, startSession, logout, selectStore }),
    [status, user, stores, store, startSession, logout, selectStore],
  );
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

// eslint-disable-next-line react-refresh/only-export-components -- the hook belongs with its provider
export function useAuth(): Auth {
  const auth = useContext(AuthContext);
  if (!auth) throw new Error("useAuth outside AuthProvider");
  return auth;
}
