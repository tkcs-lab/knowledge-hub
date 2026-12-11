import "../../shared/theme/jsdomPolyfills";
import { MantineProvider } from "@mantine/core";
import { QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterAll, afterEach, describe, expect, it, vi } from "vitest";
import { queryClient } from "../../shared/api/client";
import { server } from "../../shared/mocks/server";
import Review from "./Review";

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

function renderReview() {
  localStorage.setItem("kh-mock-person", "approver");
  return render(
    <MantineProvider>
      <QueryClientProvider client={queryClient}>
        <MemoryRouter initialEntries={["/reviews/11111111-1111-4111-8111-111111111111"]}>
          <Routes>
            <Route path="/reviews/:rev" element={<Review />} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>
    </MantineProvider>,
  );
}

describe("Review", () => {
  it("Review body shown as text", async () => {
    const { container } = renderReview();
    expect(await screen.findByText("Up to 15 percent.<script>alert(1)</script>")).toBeTruthy();
    expect(container.querySelector("script")).toBeNull();
    const marks = container.querySelectorAll("mark[data-marker]");
    expect(marks).toHaveLength(1);
    expect(marks[0].textContent).toBe("⟨U+202E⟩");
  });

  it("shows the source diff before the metadata table and the formatted text only on request", async () => {
    const { container } = renderReview();
    await screen.findByText("Source changes");
    const headings = screen.getAllByRole("heading", { level: 2 }).map((h) => h.textContent);
    expect(headings.indexOf("Source changes")).toBeLessThan(headings.indexOf("Metadata changes"));
    expect(container.querySelector("h1")?.textContent).toBe("Sales discount policy");
    expect(screen.queryByRole("heading", { name: "Discounts" })).toBeNull();
    fireEvent.click(screen.getByLabelText("Show formatted"));
    expect(await screen.findByRole("heading", { name: "Discounts" })).toBeTruthy();
    expect(container.querySelector("script")).toBeNull();
  });
});
