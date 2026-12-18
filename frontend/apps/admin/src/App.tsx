import { useEffect, useState } from "react";

export default function App() {
  const [api, setApi] = useState("checking…");

  useEffect(() => {
    fetch("/health/ready")
      .then((r) => r.json() as Promise<{ status: string }>)
      .then((body) => setApi(body.status))
      .catch(() => setApi("unreachable"));
  }, []);

  return (
    <main className="mx-auto max-w-xl p-8">
      <h1 className="text-2xl font-semibold">Super admin</h1>
      <p className="mt-2 text-sm text-gray-600">
        API status: <span data-testid="api-status">{api}</span>
      </p>
    </main>
  );
}
