import { Card } from "@saas/ui";
import type { ReactNode } from "react";

export function AuthCard({
  title,
  subtitle,
  children,
}: {
  title: string;
  subtitle?: ReactNode;
  children: ReactNode;
}) {
  return (
    <main className="flex min-h-screen items-center justify-center bg-stone-50 px-4 py-12">
      <div className="w-full max-w-md">
        <p className="mb-6 text-center text-sm font-semibold tracking-wide text-emerald-800">
          Merchant dashboard
        </p>
        <Card>
          <h1 className="text-xl font-semibold text-stone-900">{title}</h1>
          {subtitle && (
            <p className="mt-1 text-sm text-stone-600">{subtitle}</p>
          )}
          <div className="mt-6">{children}</div>
        </Card>
      </div>
    </main>
  );
}
