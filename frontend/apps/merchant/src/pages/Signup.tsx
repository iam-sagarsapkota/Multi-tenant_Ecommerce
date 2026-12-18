import { zodResolver } from "@hookform/resolvers/zod";
import { api } from "@saas/api-client";
import { Alert, Button, Field } from "@saas/ui";
import { useQuery } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { useForm, useWatch } from "react-hook-form";
import { Link, useNavigate } from "react-router";
import { useAuth } from "../auth";
import { AuthCard } from "../components/AuthCard";
import { applyServerErrors } from "../forms";
import { SLUG, signupSchema, suggestSlug, type SignupValues } from "../schemas";

const FIELDS = [
  "full_name",
  "email",
  "password",
  "store_name",
  "slug",
] as const;
const ROOT_DOMAIN = import.meta.env.VITE_PLATFORM_ROOT_DOMAIN ?? "localhost";

function useDebounced<T>(value: T, ms: number): T {
  const [debounced, setDebounced] = useState(value);
  useEffect(() => {
    const id = setTimeout(() => setDebounced(value), ms);
    return () => clearTimeout(id);
  }, [value, ms]);
  return debounced;
}

export function Signup() {
  const { startSession } = useAuth();
  const navigate = useNavigate();
  const [formError, setFormError] = useState<string | null>(null);
  const {
    register,
    handleSubmit,
    setError,
    setValue,
    control,
    getFieldState,
    formState: { errors, isSubmitting },
  } = useForm<SignupValues>({
    resolver: zodResolver(signupSchema),
    defaultValues: { slug: "" },
  });

  const slug = useDebounced(useWatch({ control, name: "slug" }), 400);
  const availability = useQuery({
    queryKey: ["slug-availability", slug],
    queryFn: async () =>
      (
        await api.GET("/api/v1/auth/slug-availability/", {
          params: { query: { slug } },
        })
      ).data,
    enabled: SLUG.test(slug),
    staleTime: 30_000,
  });

  const onSubmit = handleSubmit(async (values) => {
    setFormError(null);
    const { data, error } = await api.POST("/api/v1/auth/signup/", {
      body: values,
    });
    if (!data) return setFormError(applyServerErrors(error, setError, FIELDS));
    await startSession(data, data.tenant.id);
    navigate("/", { replace: true });
  });

  const slugHint = availability.data
    ? availability.data.available
      ? `Your store will be at ${slug}.${ROOT_DOMAIN}`
      : availability.data.reason
    : `Your store address: your-name.${ROOT_DOMAIN}`;

  return (
    <AuthCard
      title="Create your store"
      subtitle="Free for 14 days. No payment details needed."
    >
      <form onSubmit={onSubmit} noValidate className="space-y-4">
        {formError && <Alert tone="error">{formError}</Alert>}
        <Field
          label="Your name"
          autoComplete="name"
          error={errors.full_name?.message}
          {...register("full_name")}
        />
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
          autoComplete="new-password"
          hint="At least 10 characters."
          error={errors.password?.message}
          {...register("password")}
        />
        <Field
          label="Store name"
          error={errors.store_name?.message}
          {...register("store_name", {
            onChange: (e) => {
              if (!getFieldState("slug").isDirty)
                setValue("slug", suggestSlug(e.target.value));
            },
          })}
        />
        <Field
          label="Store address"
          autoCapitalize="none"
          spellCheck={false}
          hint={slugHint}
          error={
            errors.slug?.message ??
            (availability.data?.available === false
              ? (availability.data.reason ?? undefined)
              : undefined)
          }
          {...register("slug", {
            setValueAs: (v: string) => v.trim().toLowerCase(),
          })}
        />
        <Button type="submit" className="w-full" disabled={isSubmitting}>
          {isSubmitting ? "Creating your store…" : "Create store"}
        </Button>
        <p className="text-center text-sm text-stone-600">
          Already have a store?{" "}
          <Link
            to="/login"
            className="font-medium text-emerald-800 underline underline-offset-4"
          >
            Log in
          </Link>
        </p>
      </form>
    </AuthCard>
  );
}
