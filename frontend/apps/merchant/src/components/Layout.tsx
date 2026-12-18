import { Button } from "@saas/ui";
import { Link, Outlet } from "react-router";
import { useAuth } from "../auth";

export function Layout() {
  const { user, store, stores, selectStore, logout } = useAuth();
  return (
    <div className="min-h-screen bg-stone-50">
      <header className="border-b border-stone-200 bg-white">
        <div className="mx-auto flex h-14 max-w-4xl items-center gap-4 px-4">
          <Link to="/" className="font-semibold text-stone-900">
            {store?.name ?? "Merchant dashboard"}
          </Link>
          {stores.length > 1 && (
            <select
              aria-label="Switch store"
              className="h-8 rounded-md border border-stone-300 bg-white px-2 text-sm"
              value={store?.id}
              onChange={(e) => selectStore(e.target.value)}
            >
              {stores.map((s) => (
                <option key={s.id} value={s.id}>
                  {s.name}
                </option>
              ))}
            </select>
          )}
          <span className="ml-auto text-sm text-stone-600">{user?.email}</span>
          <Button variant="ghost" onClick={logout}>
            Log out
          </Button>
        </div>
      </header>
      <main className="mx-auto max-w-4xl px-4 py-8">
        <Outlet />
      </main>
    </div>
  );
}
