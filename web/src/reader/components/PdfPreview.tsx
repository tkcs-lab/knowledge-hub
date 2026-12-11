import { Alert, Button, Group, NumberInput, Stack, Text } from "@mantine/core";
import type { DocumentInitParameters } from "pdfjs-dist/types/src/display/api";
import { useEffect, useRef, useState } from "react";
import { pdfjsScriptUrl } from "../../shared/security/trustedTypes";

interface Props {
  /** The bytes of the original (`/original`). */
  data: ArrayBuffer | Uint8Array;
  /** The page to start at (1-based), from `#page=<n>`. */
  page?: number;
}

interface Page {
  getViewport(o: { scale: number }): { width: number; height: number };
  render(o: { canvas: HTMLCanvasElement; canvasContext: CanvasRenderingContext2D; viewport: unknown }): {
    promise: Promise<void>;
  };
}
interface Doc {
  numPages: number;
  getPage(n: number): Promise<Page>;
}

export function PdfPreview({ data, page = 1 }: Props) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const [doc, setDoc] = useState<Doc | null>(null);
  const [current, setCurrent] = useState(Math.max(1, page));
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    let task: { destroy(): Promise<void> } | null = null;
    let worker: Worker | null = null;
    (async () => {
      try {
        const pdfjs = await import("pdfjs-dist");
        const workerUrl = new URL("pdfjs-dist/build/pdf.worker.min.mjs", import.meta.url).toString();
        pdfjs.GlobalWorkerOptions.workerSrc = workerUrl;
        // The worker is a script-URL sink: create it through the `pdfjs` policy, which accepts only this URL.
        worker = new Worker(pdfjsScriptUrl(workerUrl), { type: "module" });
        pdfjs.GlobalWorkerOptions.workerPort = worker;
        // getDocument transfers the buffer to the worker: give it a copy.
        const bytes = new Uint8Array(data instanceof Uint8Array ? data : new Uint8Array(data)).slice();
        // pdfjs-dist 6 has no eval code path left and dropped the option from its types; it is
        // still passed so that no build of the library can switch eval on.
        const params: DocumentInitParameters & { isEvalSupported: false } = {
          data: bytes,
          isEvalSupported: false,
          enableXfa: false,
        };
        const t = pdfjs.getDocument(params);
        task = t;
        const d = (await t.promise) as unknown as Doc;
        if (cancelled) return;
        setDoc(d);
        setCurrent((n) => Math.min(Math.max(1, n), d.numPages));
      } catch {
        if (!cancelled) setError("The original could not be shown.");
      }
    })();
    return () => {
      cancelled = true;
      // The loading task owns the document and the worker connection; a cancelled load rejects, which is fine.
      void task?.destroy().catch(() => {});
      worker?.terminate();
    };
  }, [data]);

  useEffect(() => {
    if (!doc || !canvas.current) return;
    let cancelled = false;
    (async () => {
      try {
        const p = await doc.getPage(current);
        const el = canvas.current;
        const ctx = el?.getContext("2d");
        if (cancelled || !el || !ctx) return;
        const viewport = p.getViewport({ scale: 1.3 });
        el.width = viewport.width;
        el.height = viewport.height;
        await p.render({ canvas: el, canvasContext: ctx, viewport }).promise;
      } catch {
        if (!cancelled) setError("The page could not be drawn.");
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [doc, current]);

  const total = doc?.numPages ?? 0;
  return (
    <Stack gap="xs">
      <Text fw={600} size="sm">
        Original
      </Text>
      {error ? <Alert color="red">{error}</Alert> : null}
      <Group gap="xs">
        <Button variant="default" size="xs" disabled={current <= 1} onClick={() => setCurrent(current - 1)}>
          Previous
        </Button>
        <NumberInput
          aria-label="Page"
          size="xs"
          w={80}
          min={1}
          max={total || undefined}
          value={current}
          onChange={(v) => {
            const n = typeof v === "number" ? v : Number.parseInt(v, 10);
            if (Number.isFinite(n) && n >= 1 && (total === 0 || n <= total)) setCurrent(n);
          }}
        />
        <Text size="sm">of {total || "…"}</Text>
        <Button variant="default" size="xs" disabled={!total || current >= total} onClick={() => setCurrent(current + 1)}>
          Next
        </Button>
      </Group>
      <canvas ref={canvas} aria-label={`Original, page ${current}`} style={{ maxWidth: "100%" }} />
    </Stack>
  );
}

export default PdfPreview;
