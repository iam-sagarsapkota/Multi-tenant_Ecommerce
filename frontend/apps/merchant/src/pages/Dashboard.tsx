import { api } from "@saas/api-client";
import { Alert } from "@saas/ui";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useAuth } from "../auth";
import { Checklist } from "../components/Checklist";
import { useMembership } from "../permissions";

export function Dashboard() {
  const { store } = useAuth();
  const queryClient = useQueryClient();
  const { ready, role, can } = useMembership();
  const canSetUp = can("settings.store");
  const [notice, setNotice] = useState<string | null>(null);
  const onboarding = useQuery({
    queryKey: ["onboarding", store?.id],
    queryFn: async () => (await api.GET("/api/v1/merchant/onboarding/")).data,
    enabled: !!store && canSetUp,
  });
  const resend = useMutation({
    mutationFn: () => api.POST("/api/v1/auth/verify-email/resend/"),
    onSuccess: () =>
      setNotice("We sent a new verification link to your email."),
  });
  const publish = useMutation({
    mutationFn: () => api.POST("/api/v1/merchant/onboarding/publish/"),
    onSuccess: () =>
      queryClient.invalidateQueries({ queryKey: ["onboarding"] }),
  });

  if (!store) return <Alert>You are not a member of any store yet.</Alert>;
  return (
    <div className="space-y-6">
      <h1 className="text-2xl font-semibold text-stone-900">Home</h1>
      {notice && <Alert tone="success">{notice}</Alert>}
      {ready && !canSetUp ? (
        <p className="text-sm text-stone-700">
          You're signed in as <span className="font-medium">{role}</span> in{" "}
          {store.name}.
        </p>
      ) : onboarding.data?.status === "active" ? (
        <Alert tone="success">Your store is live.</Alert>
      ) : onboarding.data ? (
        <Checklist
          state={onboarding.data}
          onResendEmail={() => resend.mutate()}
          onPublish={() => publish.mutate()}
          publishing={publish.isPending}
        />
      ) : onboarding.isError ? (
        <Alert tone="error">
          Could not load your checklist. Refresh to try again.
        </Alert>
      ) : (
        <p className="text-sm text-stone-600">Loading…</p>
      )}
    </div>
  );
}
