import "../../shared/theme/jsdomPolyfills";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { afterAll, afterEach, beforeAll, describe, expect, it } from "vitest";
import { people } from "../../shared/mocks/hub/session";
import { server } from "../../shared/mocks/server";
import { MantineProvider } from "@mantine/core";

let ConfidentialityBadge: typeof import("./ConfidentialityBadge").default;
beforeAll(async () => {
  server.listen();
  ConfidentialityBadge = (await import("./ConfidentialityBadge")).default;
});
afterEach(() => server.resetHandlers());
afterAll(() => server.close());

function renderBadge(localOnly: boolean, zone: "public" | "local") {
  server.use(http.get("*/api/v1/me", () => HttpResponse.json({ ...people.reader, zone })));
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MantineProvider>
        <ConfidentialityBadge localOnly={localOnly} />
      </MantineProvider>
    </QueryClientProvider>,
  );
}

describe("ConfidentialityBadge", () => {
  it("shows the confidential text in the local zone", async () => {
    renderBadge(true, "local");
    expect(await screen.findByText("Confidential – local only")).toBeTruthy();
  });
  it("shows Shared in the local zone", async () => {
    renderBadge(false, "local");
    expect(await screen.findByText("Shared")).toBeTruthy();
  });
  it("renders nothing in the public zone", async () => {
    const { container } = renderBadge(true, "public");
    await new Promise((r) => setTimeout(r, 50));
    expect(container.querySelector(".mantine-Badge-root")).toBeNull();
    expect(screen.queryByText("Confidential – local only")).toBeNull();
  });
});
