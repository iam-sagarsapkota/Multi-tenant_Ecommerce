import { api } from "@saas/api-client";
import { useQuery } from "@tanstack/react-query";
import { useAuth } from "./auth";

/** The caller's role and permission codes in the selected store (FR-RBAC-06).
 *  Only hides UI: the API checks every request itself. */
export function useMembership() {
  const { store } = useAuth();
  const query = useQuery({
    queryKey: ["membership", store?.id],
    queryFn: async () => (await api.GET("/api/v1/merchant/tenant/")).data,
    enabled: !!store,
  });
  const permissions = query.data?.permissions ?? [];
  return {
    ready: query.isSuccess,
    role: query.data?.role ?? null,
    can: (code: string) => permissions.includes(code),
  };
}
