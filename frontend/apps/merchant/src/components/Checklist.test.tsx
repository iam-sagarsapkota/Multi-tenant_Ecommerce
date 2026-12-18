import type { Schemas } from "@saas/api-client";
import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { describe, expect, it, vi } from "vitest";
import { Checklist } from "./Checklist";

const state = (
  over: Partial<Schemas["Onboarding"]> = {},
): Schemas["Onboarding"] => ({
  status: "onboarding",
  steps: [
    { key: "store_details", done: true, done_at: "2026-12-17T10:00:00Z" },
    { key: "first_product", done: false, done_at: null },
    { key: "shipping", done: false, done_at: null },
    { key: "payment", done: false, done_at: null },
  ],
  email_verified: false,
  blockers: ["first_product", "shipping", "payment", "email_verification"],
  can_publish: false,
  ...over,
});

const renderList = (
  s: Schemas["Onboarding"],
  onPublish = vi.fn(),
  onResendEmail = vi.fn(),
) =>
  render(
    <MemoryRouter>
      <Checklist
        state={s}
        onPublish={onPublish}
        onResendEmail={onResendEmail}
        publishing={false}
      />
    </MemoryRouter>,
  );

describe("Checklist", () => {
  it("shows progress, each step and the email step", () => {
    renderList(state());
    expect(screen.getByText("1 of 5 done")).toBeTruthy();
    expect(screen.getByText("Add your store details")).toBeTruthy();
    expect(screen.getByText("Verify your email")).toBeTruthy();
    expect(screen.getAllByText("Coming soon")).toHaveLength(3);
  });

  it("keeps Publish disabled until the server says the store can go live", () => {
    const onPublish = vi.fn();
    renderList(state(), onPublish);
    const button = screen.getByRole("button", {
      name: "Publish store",
    }) as HTMLButtonElement;
    expect(button.disabled).toBe(true);
  });

  it("publishes when allowed and can resend the verification email", () => {
    const onPublish = vi.fn();
    const onResend = vi.fn();
    renderList(state({ can_publish: true }), onPublish, onResend);
    fireEvent.click(screen.getByRole("button", { name: "Publish store" }));
    fireEvent.click(screen.getByRole("button", { name: "Resend link" }));
    expect(onPublish).toHaveBeenCalledOnce();
    expect(onResend).toHaveBeenCalledOnce();
  });
});
