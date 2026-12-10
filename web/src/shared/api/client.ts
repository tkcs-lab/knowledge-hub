import { QueryClient } from "@tanstack/react-query";
import createClient, { type Middleware } from "openapi-fetch";
import type { paths as AdminPaths } from "./admin-schema";
import { toApiError } from "./errors";
import { queryKeys, staleTime } from "./queries";
import type { paths as HubPaths } from "./schema";

export const queryClient = new QueryClient({
  defaultOptions: { queries: { staleTime: staleTime.list, retry: false } },
});

type FetchFn = (input: Request) => Promise<Response>;

interface Options {
  fetch?: FetchFn;
  /** Where a 401 `unauthorized` goes. */
  signin?: string;
  /** Where a 401 `reauth` goes. */
  login?: string;
}

async function errorCode(response: Response): Promise<string | undefined> {
  try {
    const body: unknown = await response.clone().json();
    const code = (body as { error?: unknown } | null)?.error;
    return typeof code === "string" ? code : undefined;
  } catch {
    return undefined;
  }
}

function redirects(signin: string, login: string): Middleware {
  return {
    async onResponse({ response }) {
      if (response.status === 401) {
        const code = await errorCode(response);
        if (code === "unauthorized") location.assign(signin);
        else if (code === "reauth") location.assign(login);
      }
      return undefined;
    },
  };
}

/** The hub client: same-origin cookies, X-KH-CSRF on POST, 401 redirects. */
export function createHubApi(options: Options = {}) {
  const { fetch: fetchImpl, signin = "/signin", login = "/auth/login" } = options;
  const client = createClient<HubPaths>({
    baseUrl: typeof location === "undefined" ? "http://localhost" : location.origin,
    credentials: "same-origin",
    ...(fetchImpl ? { fetch: fetchImpl } : {}),
  });
  const csrf: Middleware = {
    async onRequest({ request }) {
      if (request.method !== "POST") return undefined;
      const token = await queryClient.ensureQueryData({
        queryKey: queryKeys.me,
        staleTime: staleTime.me,
        queryFn: async () => {
          const r = await client.GET("/api/v1/me");
          if (r.data === undefined) throw toApiError(r.error, r.response.status);
          return r.data;
        },
      });
      request.headers.set("X-KH-CSRF", token.csrf);
      return request;
    },
  };
  client.use(csrf, redirects(signin, login));
  return client;
}

/** The admin client (panel origin): same-origin cookies, 401 redirects to the panel's sign-in. */
export function createAdminApi(options: Options = {}) {
  const { fetch: fetchImpl, signin = "/auth/login", login = "/auth/login" } = options;
  const client = createClient<AdminPaths>({
    baseUrl: typeof location === "undefined" ? "http://localhost" : location.origin,
    credentials: "same-origin",
    ...(fetchImpl ? { fetch: fetchImpl } : {}),
  });
  client.use(redirects(signin, login));
  return client;
}

export const hubApi = createHubApi();
export const adminApi = createAdminApi();
