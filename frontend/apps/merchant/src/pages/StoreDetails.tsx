import { zodResolver } from "@hookform/resolvers/zod";
import { api } from "@saas/api-client";
import { Alert, Button, Card, Field } from "@saas/ui";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useForm } from "react-hook-form";
import { Link, useNavigate } from "react-router";
import { useAuth } from "../auth";
import { applyServerErrors } from "../forms";
import { storeDetailsSchema, type StoreDetailsValues } from "../schemas";

const FIELDS = [
  "name",
  "contact_email",
  "contact_phone",
  "pan_vat_no",
  "address",
] as const;

export function StoreDetails() {
  const { store } = useAuth();
  const details = useQuery({
    queryKey: ["store-details", store?.id],
    queryFn: async () =>
      (await api.GET("/api/v1/merchant/onboarding/store-details/")).data,
    enabled: !!store,
  });
  if (!details.data) return <p className="text-sm text-stone-600">Loading…</p>;
  return <StoreDetailsForm initial={details.data} />;
}

function StoreDetailsForm({ initial }: { initial: StoreDetailsValues }) {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [formError, setFormError] = useState<string | null>(null);
  const {
    register,
    handleSubmit,
    setError,
    formState: { errors, isSubmitting },
  } = useForm<StoreDetailsValues>({
    resolver: zodResolver(storeDetailsSchema),
    defaultValues: initial,
  });

  const onSubmit = handleSubmit(async (values) => {
    setFormError(null);
    const { data, error } = await api.PUT(
      "/api/v1/merchant/onboarding/store-details/",
      { body: values },
    );
    if (!data) return setFormError(applyServerErrors(error, setError, FIELDS));
    await queryClient.invalidateQueries();
    navigate("/");
  });

  return (
    <Card className="max-w-xl">
      <h1 className="text-xl font-semibold text-stone-900">Store details</h1>
      <p className="mt-1 text-sm text-stone-600">
        Shown on your storefront and on VAT invoices.
      </p>
      <form onSubmit={onSubmit} noValidate className="mt-6 space-y-4">
        {formError && <Alert tone="error">{formError}</Alert>}
        <Field
          label="Store name"
          error={errors.name?.message}
          {...register("name")}
        />
        <Field
          label="Contact email"
          type="email"
          error={errors.contact_email?.message}
          {...register("contact_email")}
        />
        <Field
          label="Contact phone"
          type="tel"
          placeholder="98XXXXXXXX"
          error={errors.contact_phone?.message}
          {...register("contact_phone")}
        />
        <Field
          label="PAN/VAT number (optional)"
          inputMode="numeric"
          hint="Needed to issue VAT invoices."
          error={errors.pan_vat_no?.message}
          {...register("pan_vat_no")}
        />
        <Field
          label="Address (optional)"
          error={errors.address?.message}
          {...register("address")}
        />
        <div className="flex gap-3 pt-2">
          <Button type="submit" disabled={isSubmitting}>
            {isSubmitting ? "Saving…" : "Save"}
          </Button>
          <Link
            to="/"
            className="inline-flex h-10 items-center px-2 text-sm text-stone-700 underline underline-offset-4"
          >
            Cancel
          </Link>
        </div>
      </form>
    </Card>
  );
}
