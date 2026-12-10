import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createAdminApi, createHubApi, queryClient } from "./client";

const ME = {
  email: "a@example.com",
  groups: [],
  approver_groups: [],
  admin: false,
  admin_url: null,
  csrf: "tok-123",
  datasets: [],
  session_expires_at: "2030-01-01T00:00:00Z",
};

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });

describe("api client", () => {
  const assign = vi.fn();

  beforeEach(() => {
    assign.mockReset();
    queryClient.clear();
    vi.stubGlobal("location", { origin: "http://localhost", assign });
  });
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("sends X-KH-CSRF from /api/v1/me on POST and not on GET", async () => {
    const seen: { method: string; url: string; csrf: string | null }[] = [];
    const fetchImpl = vi.fn(async (request: Request) => {
      seen.push({ method: request.method, url: new URL(request.url).pathname, csrf: request.headers.get("X-KH-CSRF") });
      return new URL(request.url).pathname === "/api/v1/me" ? json(ME) : json({ ok: true });
    });
    const api = createHubApi({ fetch: fetchImpl });

    await api.GET("/api/v1/me");
    expect(seen[0]).toEqual({ method: "GET", url: "/api/v1/me", csrf: null });

    await api.POST("/api/v1/reviews/{rev}/decision", {
      params: { path: { rev: "r1" } },
      body: { decision: "reject", digest: "d", rendition: null, authority: null, note: "no" } as never,
    });
    const post = seen.find((s) => s.method === "POST");
    expect(post?.url).toBe("/api/v1/reviews/r1/decision");
    expect(post?.csrf).toBe("tok-123");
  });

  it("fetches /api/v1/me once for several POSTs (cached answer)", async () => {
    let meCalls = 0;
    const fetchImpl = vi.fn(async (request: Request) => {
      if (new URL(request.url).pathname === "/api/v1/me") {
        meCalls += 1;
        return json(ME);
      }
      return json({});
    });
    const api = createHubApi({ fetch: fetchImpl });
    const call = () =>
      api.POST("/api/v1/reviews/{rev}/decision", { params: { path: { rev: "r" } }, body: {} as never });
    await call();
    await call();
    expect(meCalls).toBe(1);
  });

  it("sends 401 unauthorized to /signin", async () => {
    const api = createHubApi({
      fetch: async () => json({ error: "unauthorized", message: "Sign in" }, 401),
    });
    await api.GET("/api/v1/me");
    expect(assign).toHaveBeenCalledWith("/signin");
  });

  it("sends 401 reauth to /auth/login", async () => {
    const api = createHubApi({
      fetch: async () => json({ error: "reauth", message: "Sign in again" }, 401),
    });
    await api.GET("/api/v1/me");
    expect(assign).toHaveBeenCalledWith("/auth/login");
  });

  it("does not redirect on other errors", async () => {
    const api = createHubApi({ fetch: async () => json({ error: "forbidden", message: "no" }, 403) });
    await api.GET("/api/v1/me");
    expect(assign).not.toHaveBeenCalled();
  });

  it("the admin client redirects a 401 to the panel sign-in", async () => {
    const api = createAdminApi({ fetch: async () => json({ error: "unauthorized", message: "Sign in" }, 401) });
    await api.GET("/api/me");
    expect(assign).toHaveBeenCalledWith("/auth/login");
  });
});
