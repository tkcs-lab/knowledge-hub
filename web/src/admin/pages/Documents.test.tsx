import "../../shared/theme/jsdomPolyfills";
import { MantineProvider } from "@mantine/core";
import { QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { afterAll, afterEach, describe, expect, it, vi } from "vitest";
import { queryClient } from "../../shared/api/client";
import { adminServer as server } from "../../shared/mocks/server";

// openapi-fetch keeps the fetch it finds when the client is created: patch it first.
await vi.hoisted(async () => {
  const { adminServer } = await import("../../shared/mocks/server");
  adminServer.listen();
});

afterEach(() => {
  server.resetHandlers();
  queryClient.clear();
  vi.restoreAllMocks();
});
afterAll(() => server.close());

function show(ui: React.ReactNode) {
  return render(
    <MantineProvider>
      <QueryClientProvider client={queryClient}>{ui}</QueryClientProvider>
    </MantineProvider>,
  );
}


import Documents from "./Documents";

const ID = "doc:11111111-1111-4111-8111-111111111111";
const OTHER = "doc:22222222-2222-4222-8222-222222222222";

function capturePosts() {
  const posts: Record<string, unknown>[] = [];
  server.use(
    http.post("*/api/ops", async ({ request }) => {
      const body = (await request.json()) as Record<string, unknown>;
      posts.push(body);
      return HttpResponse.json({ id: String(posts.length).padStart(32, "0"), state: "running" });
    }),
    http.get("*/api/ops/:id", ({ params }) =>
      HttpResponse.json({
        id: String(params.id), op: "documents.withdraw", dry_run: posts[Number(params.id) - 1]?.dry_run ?? false, state: "done",
        started_at: "2026-12-10T08:00:00Z", finished_at: "2026-12-10T08:00:02Z", exit_code: 0, ok: true, restart_expected: false,
        output: '{"digest":"' + "b".repeat(64) + '","count":1}',
        preview_digest: posts[Number(params.id) - 1]?.dry_run ? "b".repeat(64) : null,
      }),
    ),
  );
  return posts;
}

async function preview(form: HTMLElement) {
  const button = form.querySelector("button[type=button]") as HTMLButtonElement;
  await waitFor(() => expect(button.disabled).toBe(false));
  fireEvent.click(button);
  await screen.findByText("Preview succeeded");
}

describe("Documents", () => {
  it("lists documents", async () => {
    show(<Documents />);
    expect(await screen.findByText("Partner price list")).toBeTruthy();
    expect(screen.getByLabelText(`Select ${ID}`)).toBeTruthy();
  });

  it("shows the empty state", async () => {
    server.use(http.get("*/api/documents", () => HttpResponse.json({ items: [], next: null })));
    show(<Documents />);
    expect(await screen.findByText("No documents.")).toBeTruthy();
  });

  it("keeps the buttons disabled while nothing is selected", async () => {
    show(<Documents />);
    await screen.findByText("Partner price list");
    expect((screen.getByRole("button", { name: "Withdraw" }) as HTMLButtonElement).disabled).toBe(true);
    expect((screen.getByRole("button", { name: "Purge" }) as HTMLButtonElement).disabled).toBe(true);
  });

  it("previews, then applies with the digest after the dialog is accepted", async () => {
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(true);
    const posts = capturePosts();
    show(<Documents />);
    fireEvent.click(await screen.findByLabelText(`Select ${ID}`));
    const form = screen.getByRole("form", { name: /Withdraw documents\.withdraw/ });
    const apply = screen.getByRole("button", { name: "Withdraw" }) as HTMLButtonElement;
    expect(apply.disabled).toBe(true);
    await waitFor(() => expect(form.querySelector("button[type=button]")).toBeTruthy());
    await preview(form);
    expect(posts[0]).toMatchObject({ op: "documents.withdraw", dry_run: true, preview_digest: null, args: { docs: [ID] } });
    fireEvent.click(apply);
    await screen.findByText(/Applied \(exit code 0\)/);
    expect(confirm).toHaveBeenCalledOnce();
    expect(posts[1]).toMatchObject({ dry_run: false, preview_digest: "b".repeat(64) });
  });

  it("disables apply when the selection changes after the preview", async () => {
    capturePosts();
    show(<Documents />);
    fireEvent.click(await screen.findByLabelText(`Select ${ID}`));
    const form = screen.getByRole("form", { name: /Withdraw documents\.withdraw/ });
    await preview(form);
    const apply = screen.getByRole("button", { name: "Withdraw" }) as HTMLButtonElement;
    await waitFor(() => expect(apply.disabled).toBe(false));
    fireEvent.click(screen.getByLabelText(`Select ${OTHER}`));
    expect(apply.disabled).toBe(true);
  });

  it("sends nothing when the dialog is declined", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(false);
    const posts = capturePosts();
    show(<Documents />);
    fireEvent.click(await screen.findByLabelText(`Select ${ID}`));
    const form = screen.getByRole("form", { name: /Purge documents\.purge/ });
    await preview(form);
    expect(posts.length).toBe(1);
    const apply = screen.getByRole("button", { name: "Purge" }) as HTMLButtonElement;
    await waitFor(() => expect(apply.disabled).toBe(false));
    fireEvent.click(apply);
    expect(window.confirm).toHaveBeenCalledWith(
      "Permanently deletes the content of withdrawn documents. It cannot be undone. Older backups still hold it.",
    );
    expect(posts.length).toBe(1);
  });
});
