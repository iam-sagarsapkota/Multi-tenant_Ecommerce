import { api } from "@saas/api-client";
import { Alert } from "@saas/ui";
import { useQuery } from "@tanstack/react-query";
import { Link, useSearchParams } from "react-router";
import { AuthCard } from "../components/AuthCard";

export function VerifyEmail() {
  const [params] = useSearchParams();
  const token = params.get("token") ?? "";
  const result = useQuery({
    queryKey: ["verify-email", token],
    queryFn: async () =>
      (await api.POST("/api/v1/auth/verify-email/", { body: { token } }))
        .response.ok,
    enabled: token !== "",
    retry: false,
    staleTime: Infinity,
  });

  return (
    <AuthCard title="Verify your email">
      {result.isPending && token ? (
        <p className="text-sm text-stone-600">Checking your link…</p>
      ) : result.data ? (
        <Alert tone="success">Your email is verified.</Alert>
      ) : (
        <Alert tone="error">
          This link is invalid or has expired. Log in and ask for a new one.
        </Alert>
      )}
      <Link
        to="/"
        className="mt-6 inline-block text-sm font-medium text-emerald-800 underline underline-offset-4"
      >
        Go to your dashboard
      </Link>
    </AuthCard>
  );
}
