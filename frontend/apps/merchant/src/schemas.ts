import { z } from "zod";

// Mirrors the backend rules so users see errors before submitting; the server stays authoritative.
export const SLUG = /^[a-z0-9][a-z0-9-]{1,28}[a-z0-9]$/;

export const signupSchema = z.object({
  full_name: z.string().trim().min(1, "Enter your name."),
  email: z.email("Enter a valid email."),
  password: z.string().min(10, "Use at least 10 characters."),
  store_name: z.string().trim().min(1, "Enter your store name."),
  slug: z
    .string()
    .regex(
      SLUG,
      "3-30 lowercase letters, digits or hyphens, not at the start or end.",
    )
    .refine((s) => !s.includes("--"), "Use single hyphens."),
});
export type SignupValues = z.infer<typeof signupSchema>;

export const loginSchema = z.object({
  email: z.email("Enter a valid email."),
  password: z.string().min(1, "Enter your password."),
});
export type LoginValues = z.infer<typeof loginSchema>;

export const storeDetailsSchema = z.object({
  name: z.string().trim().min(1, "Enter your store name."),
  contact_email: z.email("Enter a valid email."),
  contact_phone: z
    .string()
    .refine(
      (v) => /^(\+977|00977)?9[678]\d{8}$/.test(v.replace(/[\s\-()]/g, "")),
      "Enter a Nepali mobile number like 98XXXXXXXX.",
    ),
  pan_vat_no: z.string().regex(/^(\d{9})?$/, "PAN/VAT number is 9 digits."),
  address: z.string().max(255),
});
export type StoreDetailsValues = z.infer<typeof storeDetailsSchema>;

/** Turn "Himal Tea House" into "himal-tea-house" as a slug suggestion. */
export const suggestSlug = (name: string) =>
  name
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 30)
    .replace(/-+$/, "");

export const acceptInviteSchema = z.object({
  full_name: z.string().trim().min(1, "Enter your name."),
  password: z.string().min(10, "Use at least 10 characters."),
});
export type AcceptInviteValues = z.infer<typeof acceptInviteSchema>;
