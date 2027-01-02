import { Alert, Button, Group, NativeSelect, Radio, Stack, Textarea } from "@mantine/core";
import { notifications } from "@mantine/notifications";
import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useNavigate } from "react-router";
import { hubApi } from "../../shared/api/client";
import { ApiError, toApiError } from "../../shared/api/errors";
import { queryKeys } from "../../shared/api/queries";
import type { components } from "../../shared/api/schema";

type ReviewDetail = components["schemas"]["ReviewDetail"];
type Decision = ReviewDetail["decisions"][number];

export const NOTE_MAX = 2000;
export const CHANGED = "This proposal changed since you opened it. Reload to see the new version.";

const LABELS: Record<Decision, string> = {
  approve: "Approve",
  accept_degraded: "Accept the degraded extraction and approve",
  reject: "Reject",
  changes: "Request changes",
  // decisions on a candidate text and on a strict rule: the review page of plan 163 (p36) offers them
  promote_candidate: "Promote the other text",
  reject_candidate: "Reject the other text",
  rollback: "Roll back to the earlier text",
  verify: "I compared this text with the original",
  override: "Publish against the rule of the policy",
  accept_native: "Accept this text without the enhancement",
};

interface Props {
  review: ReviewDetail;
  /** Reload the review after a 409. */
  onReload?: () => void;
}

export function DecisionForm({ review, onReload }: Props) {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [decision, setDecision] = useState<Decision | "">("");
  const [authority, setAuthority] = useState(review.authorities.includes(review.authority) ? review.authority : "");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [changed, setChanged] = useState(false);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (decision === "") return;
    setBusy(true);
    setError(null);
    try {
      const result = await hubApi.POST("/api/v1/reviews/{rev}/decision", {
        params: { path: { rev: review.revision } },
        body: {
          decision,
          digest: review.digest,
          rendition: review.extraction?.rendition ?? null,
          authority: authority === "" ? null : authority,
          note,
        },
      });
      if (result.data === undefined) throw toApiError(result.error, result.response.status);
      await queryClient.invalidateQueries({ queryKey: queryKeys.reviews });
      notifications.show({ message: "Decision saved" });
      navigate("/reviews");
    } catch (err) {
      if (err instanceof ApiError && err.code === "proposal_changed") setChanged(true);
      else setError(err instanceof ApiError ? err.message : "The decision could not be saved.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <form onSubmit={submit} aria-label="Decision">
      <Stack>
        <Radio.Group label="Decision" value={decision} onChange={(v) => setDecision(v as Decision)}>
          <Stack gap="xs" mt="xs">
            {review.decisions.map((d) => (
              <Radio key={d} value={d} label={LABELS[d]} />
            ))}
          </Stack>
        </Radio.Group>
        <NativeSelect
          label="Authority"
          value={authority}
          onChange={(e) => setAuthority(e.currentTarget.value)}
          data={[{ value: "", label: "Keep the proposed authority" }, ...review.authorities]}
        />
        <Textarea
          label="Note"
          value={note}
          maxLength={NOTE_MAX}
          onChange={(e) => setNote(e.currentTarget.value)}
          description={`${note.length} / ${NOTE_MAX}`}
          rows={4}
        />
        {changed ? (
          <Alert color="yellow" role="alert">
            <Group justify="space-between">
              <span>{CHANGED}</span>
              <Button variant="default" size="xs" onClick={onReload}>
                Reload
              </Button>
            </Group>
          </Alert>
        ) : null}
        {error ? (
          <Alert color="red" role="alert">
            {error}
          </Alert>
        ) : null}
        <Group>
          <Button type="submit" loading={busy} disabled={decision === "" || changed}>
            Save decision
          </Button>
        </Group>
      </Stack>
    </form>
  );
}

export default DecisionForm;
