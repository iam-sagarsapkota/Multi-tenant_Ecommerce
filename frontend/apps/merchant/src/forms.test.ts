import { describe, expect, it } from "vitest";
import { safeNext } from "./forms";

describe("safeNext", () => {
  it("keeps in-app paths", () => {
    expect(safeNext("/invite?token=abc")).toBe("/invite?token=abc");
  });
  it.each([
    null,
    "",
    "https://evil.com",
    "//evil.com",
    "/\\evil.com",
    "javascript:alert(1)",
  ])("falls back to / for %s", (next) => expect(safeNext(next)).toBe("/"));
});
