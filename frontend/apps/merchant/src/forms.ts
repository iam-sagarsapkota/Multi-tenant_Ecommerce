import { fieldErrors, isApiError } from "@saas/api-client";
import type { FieldValues, Path, UseFormSetError } from "react-hook-form";

/** Show server validation errors on their fields; returns a message for anything else. */
export function applyServerErrors<T extends FieldValues>(
  body: unknown,
  setError: UseFormSetError<T>,
  fields: readonly Path<T>[],
): string | null {
  const errors = fieldErrors(body);
  let unmatched: string | null = null;
  for (const [field, message] of Object.entries(errors)) {
    if ((fields as readonly string[]).includes(field))
      setError(field as Path<T>, { message });
    else unmatched = message;
  }
  if (Object.keys(errors).length) return unmatched;
  return isApiError(body)
    ? body.error.message
    : "Something went wrong. Please try again.";
}

/** Where to go after login: only same-app paths, never "//evil.com" or "https://…" (open redirect). */
export function safeNext(next: string | null): string {
  return next &&
    next.startsWith("/") &&
    !next.startsWith("//") &&
    !next.startsWith("/\\")
    ? next
    : "/";
}
