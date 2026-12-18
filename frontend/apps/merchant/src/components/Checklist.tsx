import type { Schemas } from "@saas/api-client";
import { Button } from "@saas/ui";
import { Link } from "react-router";

type Onboarding = Schemas["Onboarding"];

const STEPS: Record<string, { label: string; to?: string }> = {
  store_details: {
    label: "Add your store details",
    to: "/onboarding/store-details",
  },
  first_product: { label: "Add your first product" },
  shipping: { label: "Set up a shipping method" },
  payment: { label: "Choose how customers pay" },
};

interface Props {
  state: Onboarding;
  onResendEmail: () => void;
  onPublish: () => void;
  publishing: boolean;
}

/** Onboarding checklist shown on the dashboard until the store is live (FR-DSH-01). */
export function Checklist({
  state,
  onResendEmail,
  onPublish,
  publishing,
}: Props) {
  const done =
    state.steps.filter((s) => s.done).length + (state.email_verified ? 1 : 0);
  const total = state.steps.length + 1;
  return (
    <section
      aria-labelledby="checklist-title"
      className="rounded-lg border border-stone-200 bg-white"
    >
      <div className="border-b border-stone-200 p-6">
        <h2
          id="checklist-title"
          className="text-lg font-semibold text-stone-900"
        >
          Get your store ready
        </h2>
        <p className="mt-1 text-sm text-stone-600">
          {done} of {total} done
        </p>
      </div>
      <ol className="divide-y divide-stone-200">
        {state.steps.map((step) => {
          const meta = STEPS[step.key] ?? { label: step.key };
          return (
            <li key={step.key} className="flex items-center gap-3 px-6 py-4">
              <StepMark done={step.done} />
              <span
                className={
                  step.done ? "text-stone-500 line-through" : "text-stone-900"
                }
              >
                {meta.label}
              </span>
              <span className="ml-auto text-sm">
                {step.done ? (
                  <span className="text-emerald-800">Done</span>
                ) : meta.to ? (
                  <Link
                    to={meta.to}
                    className="font-medium text-emerald-800 underline underline-offset-4"
                  >
                    Start
                  </Link>
                ) : (
                  <span className="text-stone-500">Coming soon</span>
                )}
              </span>
            </li>
          );
        })}
        <li className="flex items-center gap-3 px-6 py-4">
          <StepMark done={state.email_verified} />
          <span
            className={
              state.email_verified
                ? "text-stone-500 line-through"
                : "text-stone-900"
            }
          >
            Verify your email
          </span>
          <span className="ml-auto text-sm">
            {state.email_verified ? (
              <span className="text-emerald-800">Done</span>
            ) : (
              <button
                type="button"
                onClick={onResendEmail}
                className="font-medium text-emerald-800 underline underline-offset-4"
              >
                Resend link
              </button>
            )}
          </span>
        </li>
      </ol>
      <div className="flex items-center justify-between gap-4 border-t border-stone-200 p-6">
        <p className="text-sm text-stone-600">
          Customers can order once you publish.
        </p>
        <Button onClick={onPublish} disabled={!state.can_publish || publishing}>
          {publishing ? "Publishing…" : "Publish store"}
        </Button>
      </div>
    </section>
  );
}

function StepMark({ done }: { done: boolean }) {
  return (
    <span
      aria-label={done ? "Done" : "Not done"}
      className={
        done
          ? "flex size-5 items-center justify-center rounded-full bg-emerald-800 text-xs text-white"
          : "size-5 rounded-full border-2 border-stone-300"
      }
    >
      {done ? "✓" : null}
    </span>
  );
}
