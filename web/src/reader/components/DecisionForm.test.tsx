import "../../shared/theme/jsdomPolyfills";
import { MantineProvider } from "@mantine/core";
import { QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { afterAll, afterEach, describe, expect, it, vi } from "vitest";
import { queryClient } from "../../shared/api/client";
import { reviewDetail } from "../../shared/mocks/hub/reviews";
import { server } from "../../shared/mocks/server";
import { MemoryRouter, Route, Routes } from "react-router";
import { DecisionForm } from "./DecisionForm";

// openapi-fetch keeps the fetch it finds when the client is created: patch it first.
await vi.hoisted(async () => {
  const { server } = await import("../../shared/mocks/server");
  server.listen();
});

afterEach(() => {
  server.resetHandlers();
  localStorage.clear();
  queryClient.clear();
});
afterAll(() => server.close());

const REV = "11111111-1111-4111-8111-111111111111";

function renderForm(digest?: string, onReload?: () => void) {
  const detail = { ...reviewDetail(REV)!, ...(digest ? { digest } : {}) };
  render(
    <MantineProvider>
      <QueryClientProvider client={queryClient}>
        <MemoryRouter initialEntries={["/reviews/x"]}>
          <Routes>
            <Route path="/reviews/x" element={<DecisionForm review={detail} onReload={onReload} />} />
            <Route path="/reviews" element={<p>list</p>} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>
    </MantineProvider>,
  );
}

describe("DecisionForm", () => {
  it("posts the digest, the decision and the CSRF header, then goes back to the list", async () => {
    localStorage.setItem("kh-mock-person", "approver");
    const seen = vi.fn();
    server.use(
      http.post("*/api/v1/reviews/:rev/decision", async ({ request }) => {
        seen(request.headers.get("X-KH-CSRF"), await request.json());
        return HttpResponse.json({ state: "published", revision: REV, number: 3 });
      }),
    );
    renderForm();
    fireEvent.click(screen.getByLabelText("Approve"));
    fireEvent.change(screen.getByLabelText("Note"), { target: { value: "ok" } });
    expect(screen.getByText("2 / 2000")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Save decision" }));
    await screen.findByText("list");
    expect(seen).toHaveBeenCalledWith("mock-csrf-token", {
      decision: "approve",
      digest: "digest-3",
      rendition: null,
      authority: "guideline",
      note: "ok",
    });
  });

  it("shows the changed text with a Reload button on 409", async () => {
    localStorage.setItem("kh-mock-person", "approver");
    const reload = vi.fn();
    renderForm("stale", reload);
    fireEvent.click(screen.getByLabelText("Reject"));
    fireEvent.click(screen.getByRole("button", { name: "Save decision" }));
    await screen.findByText("This proposal changed since you opened it. Reload to see the new version.");
    fireEvent.click(screen.getByRole("button", { name: "Reload" }));
    await waitFor(() => expect(reload).toHaveBeenCalled());
  });
});
