import { zodResolver } from "@hookform/resolvers/zod";
import { api, refreshSession } from "@saas/api-client";
import { Alert, Button, Field } from "@saas/ui";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { useForm } from "react-hook-form";
import { Link, useLocation, useNavigate, useSearchParams } from "react-router";
import { useAuth } from "../auth";
import { AuthCard } from "../components/AuthCard";
import { applyServerErrors } from "../forms";
import { acceptInviteSchema, type AcceptInviteValues } from "../schemas";

const linkClass = "font-medium text-emerald-800 underline underline-offset-4";

export function AcceptInvite() {
  const [params] = useSearchParams();
  const token = params.get("token") ?? "";
  const location = useLocation();
  const navigate = useNavigate();
  const { status, user, startSession, logout } = useAuth();
  const [formError, setFormError] = useState<string | null>(null);
  const [joining, setJoining] = useState(false);
  const {
    register,
    handleSubmit,
    setError,
    formState: { errors, isSubmitting },
  } = useForm<AcceptInviteValues>({
    resolver: zodResolver(acceptInviteSchema),
  });

  const preview = useQuery({
    queryKey: ["invite", token],
    queryFn: async () => {
      const { data, error } = await api.POST(
        "/api/v1/auth/invitations/preview/",
        { body: { token } },
      );
      if (!data) throw error;
      return data;
    },
    enabled: !!token,
    retry: false,
  });

  // New account: the response carries a session, like sign-up.
  const createAccount = handleSubmit(async (values) => {
    setFormError(null);
    const { data, error } = await api.POST("/api/v1/auth/invitations/accept/", {
      body: { token, ...values },
    });
    if (!data?.access)
      return setFormError(
        applyServerErrors(error, setError, ["full_name", "password"]),
      );
    await startSession(
      { access: data.access, user: data.user },
      data.tenant.id,
    );
    navigate("/", { replace: true });
  });

  // Existing account, already logged in: join, then reload the store list with the new store selected.
  const join = async () => {
    setJoining(true);
    setFormError(null);
    const { data, error } = await api.POST("/api/v1/auth/invitations/accept/", {
      body: { token },
    });
    const session = data ? await refreshSession() : null;
    if (!data || !session) {
      setJoining(false);
      return setFormError(applyServerErrors(error, setError, []));
    }
    await startSession(session, data.tenant.id);
    navigate("/", { replace: true });
  };

  if (!token || preview.isError)
    return (
      <AuthCard title="Invitation">
        <Alert tone="error">
          This invitation link is invalid or has expired. Ask the store owner to
          send a new one.
        </Alert>
      </AuthCard>
    );
  if (!preview.data || status === "loading")
    return (
      <AuthCard title="Invitation">
        <p className="text-sm text-stone-600">Loading…</p>
      </AuthCard>
    );

  const invite = preview.data;
  const loggedInAsOther =
    status === "authenticated" && user?.email !== invite.email;
  return (
    <AuthCard
      title={`Join ${invite.store_name}`}
      subtitle={`You're invited as ${invite.role}.`}
    >
      <div className="space-y-4">
        {formError && <Alert tone="error">{formError}</Alert>}
        {loggedInAsOther ? (
          <>
            <Alert>
              This invitation is for {invite.email}, but you're logged in as{" "}
              {user?.email}.
            </Alert>
            <Button variant="ghost" className="w-full" onClick={logout}>
              Log out
            </Button>
          </>
        ) : invite.has_account && status === "authenticated" ? (
          <Button className="w-full" onClick={join} disabled={joining}>
            {joining ? "Joining…" : `Join ${invite.store_name}`}
          </Button>
        ) : invite.has_account ? (
          <p className="text-sm text-stone-700">
            You already have an account.{" "}
            <Link
              to={`/login?next=${encodeURIComponent(location.pathname + location.search)}`}
              className={linkClass}
            >
              Log in as {invite.email}
            </Link>{" "}
            to accept.
          </p>
        ) : (
          <form onSubmit={createAccount} noValidate className="space-y-4">
            <p className="text-sm text-stone-700">
              Create your account for{" "}
              <span className="font-medium">{invite.email}</span>.
            </p>
            <Field
              label="Your name"
              autoComplete="name"
              error={errors.full_name?.message}
              {...register("full_name")}
            />
            <Field
              label="Password"
              type="password"
              autoComplete="new-password"
              hint="At least 10 characters."
              error={errors.password?.message}
              {...register("password")}
            />
            <Button type="submit" className="w-full" disabled={isSubmitting}>
              {isSubmitting ? "Joining…" : "Create account and join"}
            </Button>
          </form>
        )}
      </div>
    </AuthCard>
  );
}
