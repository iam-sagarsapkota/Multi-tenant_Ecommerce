import createClient, { type Middleware } from "openapi-fetch";
import type { components, paths } from "./schema";

export type { components, paths };
export type Schemas = components["schemas"];

/** Body of every API error (PRD §9). */
export interface ApiErrorBody {
  error: {
    code: string;
    message: string;
    details: Record<string, unknown>;
    request_id: string | null;
  };
}

export const isApiError = (value: unknown): value is ApiErrorBody =>
  typeof value === "object" && value !== null && "error" in value;

/** Field errors from a validation_error, as {field: "first message"}. */
export function fieldErrors(body: unknown): Record<string, string> {
  if (!isApiError(body) || body.error.code !== "validation_error") return {};
  return Object.fromEntries(
    Object.entries(body.error.details).map(([field, messages]) => [
      field,
      Array.isArray(messages) ? String(messages[0]) : String(messages),
    ]),
  );
}

// FR-AUTH-04: the access token lives only in memory; the refresh token is an HttpOnly cookie.
let accessToken: string | null = null;
let tenantId: string | null = null;
let refreshing: Promise<SessionBody | null> | null = null;

type SessionBody = Schemas["AccessToken"];

export const setAccessToken = (token: string | null) => {
  accessToken = token;
};
export const setTenantId = (id: string | null) => {
  tenantId = id;
};

const readCookie = (name: string) =>
  document.cookie
    .split("; ")
    .find((c) => c.startsWith(`${name}=`))
    ?.slice(name.length + 1) ?? "";

/** Seconds until the JWT expires (0 if unreadable). */
function secondsLeft(token: string): number {
  try {
    const payload = JSON.parse(atob(token.split(".")[1]!.replace(/-/g, "+").replace(/_/g, "/")));
    return payload.exp - Date.now() / 1000;
  } catch {
    return 0;
  }
}

/**
 * Exchange the refresh cookie for a new session. Concurrent callers share one request,
 * because the server treats a second use of the same refresh token as theft (FR-AUTH-03).
 */
export function refreshSession(): Promise<SessionBody | null> {
  // No CSRF cookie means no session was ever started here: skip a request that would 403.
  if (!readCookie("refresh_csrf")) return Promise.resolve(null);
  refreshing ??= fetch("/api/v1/auth/refresh/", {
    method: "POST",
    credentials: "same-origin",
    headers: { "X-Refresh-CSRF": readCookie("refresh_csrf") },
  })
    .then(async (res) => (res.ok ? ((await res.json()) as SessionBody) : null))
    .catch(() => null)
    .then((session) => {
      accessToken = session?.access ?? null;
      return session;
    })
    .finally(() => {
      refreshing = null;
    });
  return refreshing;
}

const PUBLIC = /^\/api\/v1\/(auth\/(login|signup|register|refresh|logout|verify-email|password-reset|slug-availability)|store\/)/;

const auth: Middleware = {
  async onRequest({ request }) {
    const path = new URL(request.url).pathname;
    if (!PUBLIC.test(path)) {
      if (accessToken && secondsLeft(accessToken) < 30) await refreshSession();
      if (accessToken) request.headers.set("Authorization", `Bearer ${accessToken}`);
    }
    if (tenantId && path.startsWith("/api/v1/merchant/")) request.headers.set("X-Tenant-ID", tenantId);
    return request;
  },
};

export const api = createClient<paths>({ baseUrl: globalThis.location?.origin ?? "", credentials: "same-origin" });
api.use(auth);
