import { describe, expect, it } from "vitest";
import { signupSchema, storeDetailsSchema, suggestSlug } from "./schemas";

const base = {
  full_name: "Ram",
  email: "ram@himal.np",
  password: "a-long-pass-123",
  store_name: "Himal",
};
const slugOk = (slug: string) =>
  signupSchema.safeParse({ ...base, slug }).success;

describe("signup slug rules (mirror FR-TEN-02 on the server)", () => {
  it.each(["abc", "a".repeat(30), "nepal-tea-2", "123"])("accepts %s", (slug) =>
    expect(slugOk(slug)).toBe(true),
  );
  it.each([
    "ab",
    "a".repeat(31),
    "-shop",
    "shop-",
    "my--shop",
    "my_shop",
    "My-Shop",
  ])("rejects %s", (slug) => expect(slugOk(slug)).toBe(false));
});

describe("suggestSlug", () => {
  it("builds a slug from the store name", () => {
    expect(suggestSlug("  Himal Tea & Co. ")).toBe("himal-tea-co");
    expect(suggestSlug("A".repeat(29) + " shop")).toBe("a".repeat(29));
  });
});

describe("store details phone", () => {
  const details = {
    name: "S",
    contact_email: "s@s.np",
    pan_vat_no: "",
    address: "",
  };
  it.each([
    "9812345678",
    "+977-9812345678",
    "+977 981 234 5678",
    "009779812345678",
  ])("accepts %s", (phone) =>
    expect(
      storeDetailsSchema.safeParse({ ...details, contact_phone: phone })
        .success,
    ).toBe(true),
  );
  it.each(["981234567", "9512345678", "01-4123456"])("rejects %s", (phone) =>
    expect(
      storeDetailsSchema.safeParse({ ...details, contact_phone: phone })
        .success,
    ).toBe(false),
  );
});
