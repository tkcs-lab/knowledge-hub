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

import ProfileEditor, { parseProblems, toCompactJson } from "./ProfileEditor";

const SLOW = 20000;

describe("toCompactJson", () => {
  it("turns YAML into one compact JSON object", () => {
    expect(toCompactJson("extends: native-standard\nrecognition:\n  application/pdf: {pipeline: standard}\n")).toEqual({
      json: '{"extends":"native-standard","recognition":{"application/pdf":{"pipeline":"standard"}}}',
    });
  });
  it("refuses text that is not a profile", () => {
    expect("error" in toCompactJson("")).toBe(true);
    expect("error" in toCompactJson("- a\n- b\n")).toBe(true);
    expect("error" in toCompactJson("url: http://example.test\n")).toBe(true);
    expect("error" in toCompactJson("extends: [unclosed\n")).toBe(true);
    expect("error" in toCompactJson("extends: " + "x".repeat(16400))).toBe(true);
  });
  it("reads tags as plain text and never runs anything", () => {
    const r = toCompactJson("extends: !!js/function 'alert(1)'\n");
    expect("error" in r).toBe(true);
  });
});

describe("parseProblems", () => {
  it("splits lines of path, code and message", () => {
    const r = parseProblems("p.recognition: unknown_option: no such field\nprofile: not saved: the converter found problems\n");
    expect(r.problems).toEqual([{ path: "p.recognition", code: "unknown_option", message: "no such field" }]);
    expect(r.rest).toEqual(["profile: not saved: the converter found problems"]);
  });
});

describe("ProfileEditor", () => {
  it("lists profiles, shows an effective configuration and the catalogue", async () => {
    show(<ProfileEditor />);
    expect(await screen.findByText("native-quality")).toBeTruthy();
    expect(screen.getByText("1 problem")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Show effective configuration of native-quality" }));
    expect(await screen.findByText(/"images_scale": 2/)).toBeTruthy();
    expect(screen.getByText(/docling 2\.159\.2/)).toBeTruthy();
  });

  it("shows the loading state", () => {
    show(<ProfileEditor />);
    expect(screen.getByLabelText("Loading")).toBeTruthy();
  });

  it("shows the empty state", async () => {
    server.use(http.get("*/api/profiles", () => HttpResponse.json({ profiles: [], catalog: null, catalog_updated_at: null })));
    show(<ProfileEditor />);
    expect(await screen.findByText("No profile has been resolved yet.")).toBeTruthy();
    expect(screen.getByText(/catalogue has not been read yet/)).toBeTruthy();
  });

  it("shows the error", async () => {
    server.use(http.get("*/api/profiles", () => HttpResponse.json({ error: "internal", detail: "boom" }, { status: 500 })));
    show(<ProfileEditor />);
    expect(await screen.findByRole("alert")).toBeTruthy();
  });

  it("keeps Save off until the current text was validated, and off again after a change", async () => {
    show(<ProfileEditor />);
    const save = (await screen.findByRole("button", { name: "Save profile" })) as HTMLButtonElement;
    const validate = screen.getByRole("button", { name: "Validate" }) as HTMLButtonElement;
    expect(save.disabled).toBe(true);
    expect(validate.disabled).toBe(true); // no name yet
    fireEvent.change(screen.getByLabelText(/Profile name/), { target: { value: "my-profile" } });
    await waitFor(() => expect(validate.disabled).toBe(false));
    expect(save.disabled).toBe(true);
    fireEvent.click(validate);
    expect(await screen.findByText("Validated", undefined, { timeout: 5000 })).toBeTruthy();
    await waitFor(() => expect(save.disabled).toBe(false));
    fireEvent.change(screen.getByLabelText(/Profile \(YAML\)/), { target: { value: "extends: native-quality\n" } });
    await waitFor(() => expect(save.disabled).toBe(true));
    expect(screen.queryByText("Validated")).toBeNull();
  }, SLOW);

  it("sends the compact JSON of the text and the digest of the validation when it saves", async () => {
    const seen: { dry_run: boolean; args: Record<string, unknown>; preview_digest: string | null }[] = [];
    server.events.on("request:start", async ({ request }) => {
      if (request.method === "POST" && request.url.endsWith("/api/ops")) seen.push(await request.clone().json());
    });
    vi.spyOn(window, "confirm").mockReturnValue(true);
    show(<ProfileEditor />);
    fireEvent.change(await screen.findByLabelText(/Profile name/), { target: { value: "mine" } });
    fireEvent.change(screen.getByLabelText(/Profile \(YAML\)/), { target: { value: "extends: native-quality\nderivation:\n  chunker: {kind: hybrid}\n" } });
    const validate = screen.getByRole("button", { name: "Validate" }) as HTMLButtonElement;
    await waitFor(() => expect(validate.disabled).toBe(false));
    fireEvent.click(validate);
    const save = screen.getByRole("button", { name: "Save profile" }) as HTMLButtonElement;
    await waitFor(() => expect(save.disabled).toBe(false), { timeout: 5000 });
    fireEvent.click(save);
    expect(await screen.findByText(/Applied \(exit code 0\)/, undefined, { timeout: 5000 })).toBeTruthy();
    const text = '{"extends":"native-quality","derivation":{"chunker":{"kind":"hybrid"}}}';
    expect(seen[0]).toMatchObject({ dry_run: true, args: { name: "mine", text }, preview_digest: null });
    expect(seen[1]).toMatchObject({ dry_run: false, args: { name: "mine", text }, preview_digest: "a".repeat(64) });
    server.events.removeAllListeners();
  }, SLOW);

  it("lists the problems by path and keeps Save off", async () => {
    server.use(
      http.get("*/api/ops/:id", ({ params }) =>
        HttpResponse.json({
          id: String(params.id), op: "profile.save", dry_run: true, state: "done", started_at: "2026-12-10T08:00:00Z",
          finished_at: "2026-12-10T08:00:01Z", exit_code: 1, ok: false, restart_expected: false, preview_digest: null,
          output: "mine.recognition.application/pdf.options.bogus: unknown_option: not a field\nprofile: not saved: the converter found problems\n",
        }),
      ),
    );
    show(<ProfileEditor />);
    fireEvent.change(await screen.findByLabelText(/Profile name/), { target: { value: "mine" } });
    const validate = screen.getByRole("button", { name: "Validate" }) as HTMLButtonElement;
    await waitFor(() => expect(validate.disabled).toBe(false));
    fireEvent.click(validate);
    expect(await screen.findByText(/unknown_option: not a field/, undefined, { timeout: 5000 })).toBeTruthy();
    expect(screen.getByText("mine.recognition.application/pdf.options.bogus")).toBeTruthy();
    expect((screen.getByRole("button", { name: "Save profile" }) as HTMLButtonElement).disabled).toBe(true);
  }, SLOW);

  it("disables everything for a YAML error or a built-in name", async () => {
    show(<ProfileEditor />);
    fireEvent.change(await screen.findByLabelText(/Profile name/), { target: { value: "native-quality" } });
    expect(await screen.findByText("A built-in profile cannot be changed.")).toBeTruthy();
    fireEvent.change(screen.getByLabelText(/Profile name/), { target: { value: "ok-name" } });
    fireEvent.change(screen.getByLabelText(/Profile \(YAML\)/), { target: { value: "extends: [oops\n" } });
    const validate = screen.getByRole("button", { name: "Validate" }) as HTMLButtonElement;
    await waitFor(() => expect(validate.disabled).toBe(true));
  });
});
