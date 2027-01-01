import { Alert, Badge, Button, Code, Group, List, Loader, SimpleGrid, Stack, Table, Text, Textarea, TextInput, Title } from "@mantine/core";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { parseDocument } from "yaml";
import { adminApi } from "../../shared/api/client";
import { unwrap } from "../../shared/api/errors";
import { queryKeys } from "../../shared/api/queries";
import OpForm from "./OpForm";

/** The limits of `profile.save`; the server checks them again. */
export const MAX_TEXT = 16384;
const NAME_RE = /^[a-z0-9-]{1,40}$/;
const BUILT_IN = ["legacy-v1", "native-standard", "native-quality", "granite-full", "reference-kh16-native", "reference-kh16-granite"];
const TOP_KEYS = ["extends", "recognition", "derivation"];

export interface ProblemLine {
  path: string;
  code: string;
  message: string;
}

/** The lines "path: code: message" of an operation's output; other lines come back as `rest`. */
export function parseProblems(output: string): { problems: ProblemLine[]; rest: string[] } {
  const problems: ProblemLine[] = [];
  const rest: string[] = [];
  for (const line of output.split("\n")) {
    if (line.trim() === "") continue;
    const m = /^(\S+?): ([a-z][a-z0-9_]*): (.*)$/.exec(line);
    if (m) problems.push({ path: m[1], code: m[2], message: m[3] });
    else rest.push(line);
  }
  return { problems, rest };
}

/** YAML text to the compact JSON that `profile.save` takes, or the reason it cannot be sent. Data only: no tags are run. */
export function toCompactJson(yamlText: string): { json: string } | { error: string } {
  if (yamlText.trim() === "") return { error: "The profile is empty." };
  let value: unknown;
  try {
    const doc = parseDocument(yamlText, { schema: "core", uniqueKeys: true, logLevel: "silent" });
    if (doc.errors.length > 0) return { error: doc.errors[0].message.split("\n")[0] };
    if (doc.warnings.length > 0) return { error: `Not plain YAML data: ${doc.warnings[0].message.split("\n")[0]}` };
    value = doc.toJS({ maxAliasCount: 50 });
  } catch (err) {
    return { error: err instanceof Error ? err.message.split("\n")[0] : "The text is not valid YAML." };
  }
  if (typeof value !== "object" || value === null || Array.isArray(value) || Object.keys(value).length === 0) {
    return { error: "The profile must be a mapping with extends, recognition or derivation." };
  }
  const extra = Object.keys(value).filter((k) => !TOP_KEYS.includes(k));
  if (extra.length > 0) return { error: `A profile holds only extends, recognition and derivation, not "${extra[0].slice(0, 40)}".` };
  const json = JSON.stringify(value);
  if ([...json].length > MAX_TEXT) return { error: `The profile is longer than ${MAX_TEXT} characters as compact JSON.` };
  if ([...json].some((c) => c.charCodeAt(0) < 32 || c.charCodeAt(0) === 127)) return { error: "The text has a control character." };
  return { json };
}

const EXAMPLE = `extends: native-standard
recognition:
  application/pdf:
    pipeline: standard
    options:
      images_scale: 2.0
`;

type Obj = Record<string, unknown>;
const obj = (v: unknown): Obj => (typeof v === "object" && v !== null && !Array.isArray(v) ? (v as Obj) : {});

function asProblems(list: unknown[]): ProblemLine[] {
  return list.map((p) => {
    const o = obj(p);
    return { path: String(o.path ?? ""), code: String(o.code ?? ""), message: String(o.message ?? "") };
  });
}

function Catalogue({ catalog, updatedAt }: { catalog: unknown; updatedAt: string | null }) {
  if (catalog === null || catalog === undefined) {
    return <Text c="dimmed">The converter's catalogue has not been read yet.</Text>;
  }
  const c = obj(catalog);
  const versions = Object.entries(obj(c.versions));
  const types = Object.entries(obj(c.content_types));
  const closed = Object.entries(obj(c.closed));
  return (
    <Stack gap="xs">
      <Text size="sm" c="dimmed">Read {updatedAt ?? "at an unknown time"}.</Text>
      {versions.length > 0 ? <Text size="sm">{versions.map(([k, v]) => `${k} ${String(v)}`).join(", ")}</Text> : null}
      <Table aria-label="Content types and pipelines" withRowBorders>
        <Table.Thead><Table.Tr><Table.Th>Content type</Table.Th><Table.Th>Pipelines</Table.Th></Table.Tr></Table.Thead>
        <Table.Tbody>
          {types.map(([mime, v]) => (
            <Table.Tr key={mime}>
              <Table.Td><Code>{mime}</Code></Table.Td>
              <Table.Td>
                {Object.entries(obj(obj(v).pipelines)).map(([name, p]) => (
                  <Text key={name} size="sm">{name}: {obj(p).available === false ? "not available" : "available"}</Text>
                ))}
              </Table.Td>
            </Table.Tr>
          ))}
        </Table.Tbody>
      </Table>
      {closed.length > 0 ? (
        <>
          <Text fw={600} size="sm">Options the administrator's policy closes ({closed.length})</Text>
          <List size="sm" aria-label="Closed options">
            {closed.slice(0, 40).map(([k, why]) => <List.Item key={k}><Code>{k}</Code>: {String(why)}</List.Item>)}
          </List>
        </>
      ) : null}
    </Stack>
  );
}

export default function ProfileEditor() {
  const qc = useQueryClient();
  const list = useQuery({ queryKey: queryKeys.admin.profiles, queryFn: async () => unwrap(await adminApi.GET("/api/profiles")) });
  const [shown, setShown] = useState<string | null>(null);
  const [name, setName] = useState("");
  const [text, setText] = useState(EXAMPLE);
  const [result, setResult] = useState<{ key: string; ok: boolean; problems: ProblemLine[]; rest: string[] } | null>(null);

  const converted = useMemo(() => toCompactJson(text), [text]);
  const nameError = name === "" ? "" : BUILT_IN.includes(name) ? "A built-in profile cannot be changed." : NAME_RE.test(name) ? "" : "1 to 40 of a-z, 0-9 and -.";
  const yamlError = "error" in converted ? converted.error : "";
  const canSend = name !== "" && nameError === "" && !("error" in converted);
  const args = "json" in converted ? { name, text: converted.json } : null;
  const key = args ? JSON.stringify(args) : "";
  const current = result !== null && result.key === key ? result : null;

  const rows = list.data?.profiles ?? [];
  const names = [...new Set(rows.map((r) => r.profile))];
  const effective = shown === null ? [] : rows.filter((r) => r.profile === shown);

  return (
    <Stack>
      <Title order={2} size="h3">Profiles</Title>
      {list.isPending ? <Loader aria-label="Loading" size="sm" /> : null}
      {list.isError ? <Alert color="red" role="alert">{list.error.message}</Alert> : null}
      {list.data ? (
        <SimpleGrid cols={{ base: 1, md: 2 }} spacing="lg">
          <Stack>
            <Title order={3} size="h4">Profiles and presets</Title>
            {names.length === 0 ? (
              <Text>No profile has been resolved yet.</Text>
            ) : (
              <Table aria-label="Profiles" withRowBorders>
                <Table.Thead><Table.Tr><Table.Th>Profile</Table.Th><Table.Th>Content types</Table.Th><Table.Th>Status</Table.Th><Table.Th /></Table.Tr></Table.Thead>
                <Table.Tbody>
                  {names.map((n) => {
                    const mine = rows.filter((r) => r.profile === n);
                    const bad = mine.reduce((sum, r) => sum + r.problems.length, 0);
                    return (
                      <Table.Tr key={n}>
                        <Table.Td>{n}</Table.Td>
                        <Table.Td>{mine.map((r) => r.content_type).join(", ")}</Table.Td>
                        <Table.Td>
                          <Badge color={bad > 0 ? "red" : "green"}>{bad > 0 ? `${bad} problem${bad === 1 ? "" : "s"}` : "no problems"}</Badge>
                        </Table.Td>
                        <Table.Td>
                          <Button size="xs" variant="default" aria-label={`Show effective configuration of ${n}`} onClick={() => setShown(shown === n ? null : n)}>
                            {shown === n ? "Hide" : "Effective"}
                          </Button>
                        </Table.Td>
                      </Table.Tr>
                    );
                  })}
                </Table.Tbody>
              </Table>
            )}
            {effective.map((r) => (
              <Stack key={`${r.profile}/${r.content_type}`} gap={4}>
                <Text fw={600}>{r.profile}, {r.content_type} ({r.converter ?? "no converter"})</Text>
                {asProblems(r.problems).length > 0 ? (
                  <List aria-label={`Problems of ${r.profile}`} size="sm">
                    {asProblems(r.problems).map((p, i) => <List.Item key={i}><Code>{p.path}</Code> {p.code}: {p.message}</List.Item>)}
                  </List>
                ) : null}
                {Object.keys(r.effective).length === 0 ? (
                  <Text size="sm" c="dimmed">No effective configuration: the profile did not resolve.</Text>
                ) : (
                  <Code block>{JSON.stringify(r.effective, null, 2)}</Code>
                )}
                <Text size="xs" c="dimmed">Recognition {r.recognition_fingerprint?.slice(0, 12) ?? "none"}, derivation {r.derived_fingerprint?.slice(0, 12) ?? "none"}.</Text>
              </Stack>
            ))}
            <Title order={3} size="h4">Catalogue</Title>
            <Catalogue catalog={list.data.catalog} updatedAt={list.data.catalog_updated_at} />
          </Stack>

          <Stack>
            <Title order={3} size="h4">Advanced editor</Title>
            <Text size="sm" c="dimmed">
              One profile as YAML: extends, recognition and derivation. Validate checks exactly this text in the processing worker; Save stays off until that check passed, and turns off again when the text or the name changes.
            </Text>
            <TextInput label="Profile name" description="1 to 40 of a-z, 0-9 and -; a new name or one of your own" value={name} error={nameError || undefined} onChange={(e) => setName(e.currentTarget.value)} />
            <Textarea
              label="Profile (YAML)"
              rows={16}
              resize="vertical"
              spellCheck={false}
              value={text}
              error={yamlError || undefined}
              onChange={(e) => setText(e.currentTarget.value)}
              styles={{ input: { fontFamily: "monospace" } }}
            />
            <OpForm
              op="profile.save"
              fixed={args ?? { name, text: "" }}
              disabled={!canSend}
              requirePreview
              previewLabel="Validate"
              submitLabel="Save profile"
              hidePreviewOutput
              confirmText="Save this profile into kh.yaml?"
              alwaysConfirm
              onPreview={(ok, output) => {
                const parsed = parseProblems(output);
                setResult({ key, ok, ...parsed });
              }}
              onApplied={() => void qc.invalidateQueries({ queryKey: queryKeys.admin.profiles })}
            />
            {current !== null && !current.ok ? (
              <Alert color="red" role="alert" title="The profile has problems; nothing was saved">
                {current.problems.length > 0 ? (
                  <List aria-label="Problems">
                    {current.problems.map((p, i) => (
                      <List.Item key={i}><Code>{p.path}</Code> {p.code}: {p.message}</List.Item>
                    ))}
                  </List>
                ) : null}
                {current.rest.map((l, i) => <Text key={i} size="sm">{l}</Text>)}
              </Alert>
            ) : null}
            {current !== null && current.ok ? <Group><Badge color="green">Validated</Badge><Text size="sm">This exact text passed; Save is on.</Text></Group> : null}
          </Stack>
        </SimpleGrid>
      ) : null}
    </Stack>
  );
}
