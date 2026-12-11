import "../../shared/theme/jsdomPolyfills";
import { MantineProvider } from "@mantine/core";
import { render, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const destroy = vi.fn(() => Promise.reject(new Error("cancelled")));
const terminate = vi.fn();

vi.mock("pdfjs-dist", () => ({
  GlobalWorkerOptions: {},
  getDocument: () => ({ promise: new Promise(() => {}), destroy }),
}));

import { PdfPreview } from "./PdfPreview";

describe("PdfPreview", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    destroy.mockClear();
    terminate.mockClear();
  });

  it("unmounts while loading: destroys the loading task, ignores its rejection, stops the worker", async () => {
    vi.stubGlobal(
      "Worker",
      class {
        terminate = terminate;
      },
    );
    const unhandled = vi.fn();
    process.on("unhandledRejection", unhandled);
    const view = render(
      <MantineProvider>
        <PdfPreview data={new Uint8Array([1, 2, 3])} />
      </MantineProvider>,
    );
    await waitFor(() => expect(terminate).not.toHaveBeenCalled());
    await new Promise((r) => setTimeout(r, 20));
    expect(() => view.unmount()).not.toThrow();
    await new Promise((r) => setTimeout(r, 20));
    expect(destroy).toHaveBeenCalledTimes(1);
    expect(terminate).toHaveBeenCalledTimes(1);
    expect(unhandled).not.toHaveBeenCalled();
    process.off("unhandledRejection", unhandled);
  });
});
