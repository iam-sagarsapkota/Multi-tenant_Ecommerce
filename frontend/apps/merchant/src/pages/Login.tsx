import { zodResolver } from "@hookform/resolvers/zod";
import { api } from "@saas/api-client";
import { Alert, Button, Field } from "@saas/ui";
import { useState } from "react";
import { useForm } from "react-hook-form";
import { Link, useNavigate, useSearchParams } from "react-router";
import { useAuth } from "../auth";
import { AuthCard } from "../components/AuthCard";
import { applyServerErrors, safeNext } from "../forms";
import { loginSchema, type LoginValues } from "../schemas";

export function Login() {
  const { startSession } = useAuth();
  const navigate = useNavigate();
  const [params] = useSearchParams();
  const [formError, setFormError] = useState<string | null>(null);
  const {
    register,
    handleSubmit,
    setError,
    formState: { errors, isSubmitting },
  } = useForm<LoginValues>({ resolver: zodResolver(loginSchema) });

  const onSubmit = handleSubmit(async (values) => {
    setFormError(null);
    const { data, error } = await api.POST("/api/v1/auth/login/", {
      body: values,
    });
    if (!data)
      return setFormError(
        applyServerErrors(error, setError, ["email", "password"]),
      );
    await startSession(data);
    navigate(safeNext(params.get("next")), { replace: true });
  });

  return (
    <AuthCard title="Log in">
      <form onSubmit={onSubmit} noValidate className="space-y-4">
        {formError && <Alert tone="error">{formError}</Alert>}
        <Field
          label="Email"
          type="email"
          autoComplete="email"
          error={errors.email?.message}
          {...register("email")}
        />
        <Field
          label="Password"
          type="password"
          autoComplete="current-password"
          error={errors.password?.message}
          {...register("password")}
        />
        <Button type="submit" className="w-full" disabled={isSubmitting}>
          {isSubmitting ? "Logging in…" : "Log in"}
        </Button>
        <p className="text-center text-sm text-stone-600">
          New here?{" "}
          <Link
            to="/signup"
            className="font-medium text-emerald-800 underline underline-offset-4"
          >
            Create a store
          </Link>
        </p>
      </form>
    </AuthCard>
  );
}
