import { Alert, Button, Code, Group, Stack, Text, TextInput } from "@mantine/core";
import { useQuery } from "@tanstack/react-query";
import { type FormEvent, useRef, useState } from "react";
import { adminApi } from "../../shared/api/client";
import { unwrap } from "../../shared/api/errors";
import { queryKeys } from "../../shared/api/queries";
import type { components } from "../../shared/api/admin-schema";

type OpJob = components["schemas"]["OpJob"];

export interface OpField {
  name: string;
  label: string;
  value?: string;
  /** A comma list sent as an array. */
  list?: boolean;
  /** Sent as an integer. */
  number?: boolean;
  /** Left out when empty. */
  required?: boolean;
}

interface Props {
  op: string;
  fields?: OpField[];
  /** Arguments sent as given, without an input. */
  fixed?: Record<string, unknown>;
  summary?: string;
  /** Asked before an operation without a preview applies; a default lists the arguments. */
  confirmText?: string;
  submitLabel?: string;
  pollMs?: number;
  onApplied?: (job: OpJob) => void;
}

type Phase =
  | { kind: "idle" }
  | { kind: "busy"; text: string }
  | { kind: "preview"; ok: boolean; output: string }
  | { kind: "applied"; ok: boolean; output: string; exitCode: number | null; restart: boolean }
  | { kind: "error"; message: string };

// The panel answers `{error, detail}`; the generated type says `message`: read both.
function errorText(error: unknown, status: number): string {
  const b = (typeof error === "object" && error !== null ? error : {}) as Record<string, unknown>;
  const text = typeof b.detail === "string" && b.detail ? b.detail : typeof b.message === "string" ? b.message : "";
  return text || (typeof b.error === "string" ? b.error : `Request failed (${status})`);
}

function defaultConfirm(label: string, args: Record<string, unknown>): string {
  const lines = Object.entries(args).map(([k, v]) => `${k}: ${Array.isArray(v) ? v.join(", ") : String(v)}`);
  return [`${label}? This applies at once; there is no preview.`, ...lines].join("\n");
}

const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

export function OpForm({
  op,
  fields = [],
  fixed,
  summary,
  confirmText,
  submitLabel = "Apply",
  pollMs = 1000,
  onApplied,
}: Props) {
  const [values, setValues] = useState<Record<string, string>>(() =>
    Object.fromEntries(fields.map((f) => [f.name, f.value ?? ""])),
  );
  const me = useQuery({ queryKey: queryKeys.admin.me, queryFn: async () => unwrap(await adminApi.GET("/api/me")) });
  const previewable = me.data?.previewable_ops.includes(op) ?? false;
  const ready = me.data !== undefined;
  const [phase, setPhase] = useState<Phase>({ kind: "idle" });
  const [previewed, setPreviewed] = useState<string | null>(null);
  const busyRef = useRef(false);

  const args = (): Record<string, unknown> => {
    const out: Record<string, unknown> = {};
    for (const f of fields) {
      const raw = (values[f.name] ?? "").trim();
      if (raw === "" && f.required === false) continue;
      if (f.list) out[f.name] = raw.split(",").map((s) => s.trim()).filter(Boolean);
      else if (f.number) out[f.name] = Number(raw);
      else out[f.name] = raw;
    }
    return { ...out, ...(fixed ?? {}) };
  };
  const key = JSON.stringify(args());
  const busy = phase.kind === "busy";
  const canApply = !busy && ready && (!previewable || previewed === key);

  async function run(dryRun: boolean) {
    if (busyRef.current) return;
    const body = args();
    if (!dryRun && !previewable && !window.confirm(confirmText ?? defaultConfirm(submitLabel, body))) return;
    busyRef.current = true;
    setPhase({ kind: "busy", text: dryRun ? "Previewing…" : "Applying…" });
    try {
      const started = await adminApi.POST("/api/ops", { body: { op, args: body, dry_run: dryRun, config_sha256: null } });
      if (started.data === undefined) throw new Error(errorText(started.error, started.response.status));
      let job: OpJob;
      for (;;) {
        const r = await adminApi.GET("/api/ops/{id}", { params: { path: { id: started.data.id } } });
        if (r.data === undefined) throw new Error(errorText(r.error, r.response.status));
        job = r.data;
        if (job.state === "done") break;
        await sleep(pollMs);
      }
      const ok = job.exit_code === 0 && job.ok !== false;
      if (dryRun) {
        setPreviewed(ok ? JSON.stringify(body) : null);
        setPhase({ kind: "preview", ok, output: job.output });
        return;
      }
      setPreviewed(null);
      setPhase({ kind: "applied", ok, output: job.output, exitCode: job.exit_code, restart: job.restart_expected });
      if (ok) onApplied?.(job);
    } catch (err) {
      setPreviewed(null);
      setPhase({ kind: "error", message: err instanceof Error ? err.message : "Request failed" });
    } finally {
      busyRef.current = false;
    }
  }

  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (canApply) void run(false);
  };

  return (
    <form onSubmit={submit} aria-label={`${submitLabel} ${op}`}>
      <Stack gap="xs">
        {summary ? <Text size="sm" c="dimmed">{summary}</Text> : null}
        {fields.map((f) => (
          <TextInput
            key={f.name}
            label={f.label}
            required={f.required !== false}
            value={values[f.name] ?? ""}
            onChange={(e) => {
              const value = e.currentTarget.value;
              setValues((v) => ({ ...v, [f.name]: value }));
            }}
          />
        ))}
        <Group gap="xs">
          {previewable || !ready ? (
            <Button type="button" variant="default" disabled={busy || !ready} onClick={() => void run(true)}>
              Preview
            </Button>
          ) : null}
          <Button type="submit" disabled={!canApply}>
            {submitLabel}
          </Button>
        </Group>
        <div aria-live="polite">
          {me.isError ? (
            <Alert color="red" role="alert">
              Could not read the panel's capabilities: {me.error instanceof Error ? me.error.message : "request failed"}
            </Alert>
          ) : null}
          {phase.kind === "busy" ? <Text c="dimmed">{phase.text}</Text> : null}
          {phase.kind === "error" ? <Alert color="red" role="alert">{phase.message}</Alert> : null}
          {phase.kind === "preview" ? (
            <Stack gap={4}>
              <Text c={phase.ok ? "green" : "red"}>{phase.ok ? "Preview succeeded" : "Preview failed"}</Text>
              <Code block>{phase.output}</Code>
            </Stack>
          ) : null}
          {phase.kind === "applied" ? (
            <Stack gap={4}>
              <Text c={phase.ok ? "green" : "red"}>
                {phase.ok ? "Applied" : "Apply failed"} (exit code {phase.exitCode ?? "?"})
              </Text>
              {phase.restart ? <Text c="orange">kh serve restarts within about 20 seconds.</Text> : null}
              <Code block>{phase.output}</Code>
            </Stack>
          ) : null}
        </div>
      </Stack>
    </form>
  );
}

export default OpForm;
