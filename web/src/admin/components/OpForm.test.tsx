import "../../shared/theme/jsdomPolyfills";
import { MantineProvider } from "@mantine/core";
import { QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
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

import OpForm from "./OpForm";

/** The dropdown a MultiSelect input controls (the page may hold several). */
async function listOf(input: HTMLElement): Promise<HTMLElement> {
  await waitFor(() => expect(input.getAttribute("aria-controls")).toBeTruthy());
  const list = document.getElementById(input.getAttribute("aria-controls") ?? "");
  if (!list) throw new Error("no list");
  return list;
}

describe("OpForm", () => {
  const form = <OpForm op="documents.reprocess" fixed={{ all: true }} pollMs={5} />;

  it("keeps Apply disabled until a preview succeeded, then applies and shows exit code and output", async () => {
    show(form);
    const apply = screen.getByRole("button", { name: "Apply" }) as HTMLButtonElement;
    expect(apply.disabled).toBe(true);
    const preview = (await screen.findByRole("button", { name: "Preview" })) as HTMLButtonElement;
    await waitFor(() => expect(preview.disabled).toBe(false));
    fireEvent.click(preview);
    expect(await screen.findByText("Preview succeeded")).toBeTruthy();
    expect(screen.getByText(/\+documents\.reprocess/)).toBeTruthy();
    await waitFor(() => expect(apply.disabled).toBe(false));
    fireEvent.click(apply);
    expect(await screen.findByText(/Applied \(exit code 0\)/)).toBeTruthy();
    expect(apply.disabled).toBe(true);
  });

  it("disables Apply again when a field changes after the preview", async () => {
    show(<OpForm op="member.add" fields={[{ name: "id", label: "Item" }]} pollMs={5} />);
    fireEvent.change(screen.getByLabelText(/Item/), { target: { value: "rec:1" } });
    const preview = screen.getByRole("button", { name: "Preview" }) as HTMLButtonElement;
    await waitFor(() => expect(preview.disabled).toBe(false));
    fireEvent.click(preview);
    await screen.findByText("Preview succeeded");
    const apply = screen.getByRole("button", { name: "Apply" }) as HTMLButtonElement;
    await waitFor(() => expect(apply.disabled).toBe(false));
    fireEvent.change(screen.getByLabelText(/Item/), { target: { value: "rec:2" } });
    expect(apply.disabled).toBe(true);
  });

  it("asks for a confirm on an op without preview and does nothing when declined", async () => {
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(false);
    let posted = 0;
    server.use(http.post("*/api/ops", () => { posted += 1; return HttpResponse.json({ id: "a".repeat(32), state: "running" }); }));
    show(<OpForm op="key.revoke" fixed={{ id: "abcdefghij" }} confirmText="Sure?" submitLabel="Revoke" pollMs={5} />);
    const revoke = screen.getByRole("button", { name: "Revoke" }) as HTMLButtonElement;
    await waitFor(() => expect(revoke.disabled).toBe(false));
    expect(screen.queryByRole("button", { name: "Preview" })).toBeNull();
    fireEvent.click(revoke);
    expect(confirm).toHaveBeenCalledWith("Sure?");
    expect(posted).toBe(0);
  });

  it("uses a default confirm text that lists the arguments, then applies when accepted", async () => {
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(true);
    show(<OpForm op="jobs.retry" fixed={{ ids: ["a", "b"] }} submitLabel="Retry" pollMs={5} />);
    const retry = screen.getByRole("button", { name: "Retry" }) as HTMLButtonElement;
    await waitFor(() => expect(retry.disabled).toBe(false));
    fireEvent.click(retry);
    expect(confirm).toHaveBeenCalledWith("Retry? This applies at once; there is no preview.\nids: a, b");
    expect(await screen.findByText(/Applied \(exit code 0\)/)).toBeTruthy();
  });

  it("keeps both buttons disabled and says why when the capabilities cannot be read", async () => {
    server.use(http.get("*/api/me", () => HttpResponse.json({ error: "boom", detail: "down" }, { status: 500 })));
    show(form);
    expect((await screen.findByRole("alert")).textContent).toContain("Could not read the panel's capabilities");
    expect((screen.getByRole("button", { name: "Apply" }) as HTMLButtonElement).disabled).toBe(true);
    expect((screen.getByRole("button", { name: "Preview" }) as HTMLButtonElement).disabled).toBe(true);
  });

  it("shows the panel's detail text when the request fails", async () => {
    server.use(http.post("*/api/ops", () => HttpResponse.json({ error: "forbidden", detail: "not an admin" }, { status: 403 })));
    show(form);
    const preview = (await screen.findByRole("button", { name: "Preview" })) as HTMLButtonElement;
    await waitFor(() => expect(preview.disabled).toBe(false));
    fireEvent.click(preview);
    expect((await screen.findByRole("alert")).textContent).toContain("not an admin");
  });

  describe("field rules", () => {
    const NAME = "^[a-z](?:_?[a-z0-9])*$";
    const nameField = { name: "dataset", label: "Dataset name", pattern: NAME, maxLength: 40, errorText: "Use the characters and length described above.", hint: "A hint." };
    const descField = { name: "description", label: "Description", required: false, maxLength: 200, counter: true, errorText: "At most 200 characters." };
    const rules = (extra?: React.ReactNode) => (
      <>
        <OpForm op="dataset.create" fields={[nameField, descField]} submitLabel="Create" pollMs={5} />
        {extra}
      </>
    );
    const submitOf = async () => {
      const b = screen.getByRole("button", { name: "Create" }) as HTMLButtonElement;
      await waitFor(() => expect(screen.getByLabelText(/Dataset name/)).toBeTruthy());
      return b;
    };
    const typeName = (v: string) => fireEvent.change(screen.getByLabelText(/Dataset name/), { target: { value: v } });

    it.each([
      ["a", true],
      ["a_b", true],
      ["a1", true],
      ["a".repeat(40), true],
      ["a-b", false],
      ["a__b", false],
      ["a_", false],
      ["1a", false],
      ["a".repeat(41), false],
    ])("Invalid dataset name: %s is %s", async (value, ok) => {
      show(rules());
      const submit = await submitOf();
      await waitFor(() => expect(submit.disabled).toBe(false)); // capabilities loaded, nothing typed
      typeName(value);
      const input = screen.getByLabelText(/Dataset name/);
      if (ok) {
        expect(input.getAttribute("aria-invalid")).not.toBe("true");
        expect(screen.queryByText("Use the characters and length described above.")).toBeNull();
        expect(submit.disabled).toBe(false);
      } else {
        expect(input.getAttribute("aria-invalid")).toBe("true");
        expect(screen.getByText("Use the characters and length described above.")).toBeTruthy();
        expect(submit.disabled).toBe(true);
      }
    });

    it("links the field error to the input and shows no error while the field is empty", async () => {
      show(rules());
      await submitOf();
      const input = screen.getByLabelText(/Dataset name/);
      expect(input.getAttribute("aria-invalid")).not.toBe("true");
      typeName("a-b");
      const described = input.getAttribute("aria-describedby") ?? "";
      const error = screen.getByText("Use the characters and length described above.");
      expect(described.split(" ")).toContain(error.id);
      typeName("");
      expect(screen.queryByText("Use the characters and length described above.")).toBeNull();
    });

    it("Description too long: counts 199, 200 and 201 characters", async () => {
      show(rules());
      const submit = await submitOf();
      await waitFor(() => expect(submit.disabled).toBe(false));
      const desc = screen.getByLabelText(/Description/);
      fireEvent.change(desc, { target: { value: "x".repeat(199) } });
      expect(screen.getByText("199/200")).toBeTruthy();
      expect(submit.disabled).toBe(false);
      fireEvent.change(desc, { target: { value: "x".repeat(200) } });
      expect(screen.getByText("200/200")).toBeTruthy();
      expect(submit.disabled).toBe(false);
      expect(desc.getAttribute("aria-invalid")).not.toBe("true");
      fireEvent.change(desc, { target: { value: "x".repeat(201) } });
      expect(screen.getByText("201/200")).toBeTruthy();
      expect(screen.getByText("At most 200 characters.")).toBeTruthy();
      expect(desc.getAttribute("aria-invalid")).toBe("true");
      expect(submit.disabled).toBe(true);
      // Nothing is cut silently: the input has no maxlength attribute.
      expect(desc.getAttribute("maxlength")).toBeNull();
      expect((desc as HTMLInputElement).value).toHaveLength(201);
    });

    it("counts an emoji as one character", async () => {
      show(rules());
      const submit = await submitOf();
      await waitFor(() => expect(submit.disabled).toBe(false));
      fireEvent.change(screen.getByLabelText(/Description/), { target: { value: "😀".repeat(200) } });
      expect(screen.getByText("200/200")).toBeTruthy();
      expect(submit.disabled).toBe(false);
    });

    it("keeps the entered values after the server refuses", async () => {
      server.use(
        http.post("*/api/ops", () => HttpResponse.json({ error: "bad_args", detail: "dataset name is not valid: nope" }, { status: 400 })),
      );
      vi.spyOn(window, "confirm").mockReturnValue(true);
      show(rules());
      const submit = await submitOf();
      await waitFor(() => expect(submit.disabled).toBe(false));
      typeName("deals");
      fireEvent.change(screen.getByLabelText(/Description/), { target: { value: "kept" } });
      fireEvent.click(submit);
      expect(await screen.findByText("dataset name is not valid: nope")).toBeTruthy();
      expect((screen.getByLabelText(/Dataset name/) as HTMLInputElement).value).toBe("deals");
      expect((screen.getByLabelText(/Description/) as HTMLInputElement).value).toBe("kept");
    });
  });

  describe("options field", () => {
    const form = (options: string[]) => (
      <OpForm op="dataset.create" fields={[{ name: "audiences", label: "Audiences", options, hint: "Active groups." }]} submitLabel="Create" pollMs={5} />
    );

    it("offers only the given options and sends the choice as a list", async () => {
      vi.spyOn(window, "confirm").mockReturnValue(true);
      const bodies: Array<Record<string, unknown>> = [];
      server.events.on("request:start", async ({ request }) => {
        if (request.method === "POST" && request.url.endsWith("/api/ops")) bodies.push((await request.clone().json()) as Record<string, unknown>);
      });
      show(form(["sales", "mgmt"]));
      const submit = screen.getByRole("button", { name: "Create" }) as HTMLButtonElement;
      await waitFor(() => expect(screen.getByRole("button", { name: "Create" })).toBeTruthy());
      const input = screen.getByRole("combobox", { name: /Audiences/ });
      fireEvent.click(input);
      const list = within(await listOf(input));
      expect(list.getByRole("option", { name: "sales", hidden: true })).toBeTruthy();
      expect(list.getByRole("option", { name: "mgmt", hidden: true })).toBeTruthy();
      expect(list.queryByRole("option", { name: "old", hidden: true })).toBeNull();
      expect(submit.disabled).toBe(true); // a required list is empty
      fireEvent.click(list.getByRole("option", { name: "sales", hidden: true }));
      await waitFor(() => expect(submit.disabled).toBe(false));
      fireEvent.click(submit);
      await screen.findByText(/Applied/, undefined, { timeout: 4000 });
      expect(bodies[0]).toMatchObject({ op: "dataset.create", args: { audiences: ["sales"] } });
    });

    it("keeps Apply disabled while a required list has nothing chosen, even with no options", async () => {
      show(form([]));
      expect((screen.getByRole("button", { name: "Create" }) as HTMLButtonElement).disabled).toBe(true);
    });
  });
});
