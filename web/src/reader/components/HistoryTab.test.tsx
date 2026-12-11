import "../../shared/theme/jsdomPolyfills";
import { MantineProvider } from "@mantine/core";
import { QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterAll, afterEach, describe, expect, it, vi } from "vitest";
import { queryClient } from "../../shared/api/client";
import { markdownDoc } from "../../shared/mocks/hub/document";
import { server } from "../../shared/mocks/server";
import HistoryTab, { lineDiff } from "./HistoryTab";

await vi.hoisted(async () => {
  const { server } = await import("../../shared/mocks/server");
  server.listen();
});

afterEach(() => {
  server.resetHandlers();
  queryClient.clear();
});
afterAll(() => server.close());

describe("lineDiff", () => {
  it("marks added, removed and unchanged lines", () => {
    expect(lineDiff("a\nb\n", "a\nc\n")).toEqual([
      { kind: "context", text: "a" },
      { kind: "del", text: "b" },
      { kind: "add", text: "c" },
    ]);
  });
});

describe("HistoryTab", () => {
  it("lists the revisions and compare shows a diff", async () => {
    const { container } = render(
      <MantineProvider>
        <QueryClientProvider client={queryClient}>
          <MemoryRouter>
            <HistoryTab id={markdownDoc.uuid} />
          </MemoryRouter>
        </QueryClientProvider>
      </MantineProvider>,
    );
    expect(await screen.findByRole("link", { name: "Revision 3" })).toBeTruthy();
    expect(screen.getAllByText("Retired")).toHaveLength(2);
    fireEvent.click(screen.getByLabelText("Compare revision 1"));
    fireEvent.click(screen.getByLabelText("Compare revision 3"));
    fireEvent.click(screen.getByRole("button", { name: "Compare selected" }));
    expect(await screen.findByText("Travel is booked through the portal.")).toBeTruthy();
    expect(container.querySelector('tr[data-kind="add"]')).toBeTruthy();
    expect(container.querySelector('tr[data-kind="del"]')).toBeTruthy();
  });
});
