import { api, type Schemas } from "@saas/api-client";
import { useEffect, useState } from "react";

type State = { kind: "loading" } | { kind: "missing" } | { kind: "ok"; store: Schemas["StoreInfo"] };

/** Placeholder home page: proves subdomain -> tenant routing until the real storefront (step 15). */
export default function App() {
  const [state, setState] = useState<State>({ kind: "loading" });

  useEffect(() => {
    api
      .GET("/api/v1/store/info/")
      .then(({ data }) => setState(data ? { kind: "ok", store: data } : { kind: "missing" }))
      .catch(() => setState({ kind: "missing" }));
  }, []);

  useEffect(() => {
    if (state.kind === "ok") document.title = state.store.name;
  }, [state]);

  return (
    <main className="mx-auto flex min-h-screen max-w-xl flex-col justify-center p-8">
      {state.kind === "loading" ? null : state.kind === "missing" ? (
        <>
          <h1 className="text-2xl font-semibold text-stone-900">Store not found</h1>
          <p className="mt-2 text-stone-600">Check the address and try again.</p>
        </>
      ) : (
        <>
          <h1 className="text-3xl font-semibold text-stone-900">{state.store.name}</h1>
          <p className="mt-2 text-stone-600">
            {state.store.is_open ? "Products are on their way." : "This store is opening soon."}
          </p>
        </>
      )}
    </main>
  );
}
