import { Alert, Anchor, Button, Checkbox, Group, NativeSelect, SimpleGrid, Stack, Table, Text, Textarea, Title } from "@mantine/core";
import { notifications } from "@mantine/notifications";
import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router";
import { hubApi } from "../../shared/api/client";
import { queryKeys } from "../../shared/api/queries";
import type { components } from "../../shared/api/schema";
import { ASSESSMENT_WORDS, Assessment, assessmentReason } from "./Assessment";
import { DiffView } from "./DiffView";
import { reasonText } from "./reasons";

type ReviewDetail = components["schemas"]["ReviewDetail"];
type Candidate = components["schemas"]["ReviewCandidate"];
type Decision = ReviewDetail["decisions"][number];
type Hold = NonNullable<ReviewDetail["hold_reason"]>;
type Finding = components["schemas"]["CandidateFinding"];

export const INDEX_PREPARING = "The index of this text is being prepared. Try again in a moment.";
export const MIN_REASON = 10;
export const CHANGED_TEXT = "This proposal changed since you opened it. Reload to see the new version.";
export const VERIFY_SENTENCE = "I compared this text with the original";

/** The strict rules of a policy in words: what a held text waits for, and what an override sets aside. */
export const HOLD_WORDS: Record<Hold, string> = {
  awaiting_enhancement: "The policy waits for the enhanced text; this text is held until it is decided.",
  enhancement_failed: "The enhancement failed; this text is held until it is decided.",
  enhancement_unresolved: "The enhancement was cancelled or rejected; this text is held.",
  enhancement_not_available: "The enhancement does not take this kind of file; this text is held.",
  verification_required: "The policy needs a person to compare this text with the original first.",
};

/** The rules an override names, as the name of each rule. */
const RULE_NAMES: Record<Hold, string> = {
  awaiting_enhancement: "wait for the enhanced text",
  enhancement_failed: "hold the text after a failed enhancement",
  enhancement_unresolved: "hold the text after a cancelled or rejected enhancement",
  enhancement_not_available: "hold the text that the enhancement does not take",
  verification_required: "verification against the original",
};

const ORIGIN: Record<Candidate["origin"], string> = {
  native: "the native reading",
  enhanced: "the enhanced reading",
  legacy: "the reading of an earlier release",
};

export const CANDIDATE_DECISIONS: readonly Decision[] = [
  "promote_candidate",
  "reject_candidate",
  "rollback",
  "verify",
  "override",
  "accept_native",
];

function isHold(x: unknown): x is Hold {
  return typeof x === "string" && x in HOLD_WORDS;
}

function holdWords(codes: readonly unknown[]): string[] {
  return codes.filter(isHold).map((c) => HOLD_WORDS[c]);
}

function findingLine(f: Finding): string {
  const parts = [f.check ? assessmentReason(f.check) : "a check", f.reason ? assessmentReason(f.reason) : null];
  return `${parts.filter(Boolean).join(": ")}${f.page != null ? ` (page ${f.page})` : ""}`;
}

function FindingList({ findings, label }: { findings: Finding[]; label: string }) {
  if (findings.length === 0) return <Text size="sm">No open findings.</Text>;
  return (
    <ul aria-label={label} style={{ margin: 0, paddingLeft: 18 }}>
      {findings.map((f, i) => (
        <li key={i}>
          <Text size="sm" component="span">
            {findingLine(f)}
          </Text>
        </li>
      ))}
    </ul>
  );
}

type Action = Decision;

interface Target {
  rendition: string | null;
  build: string | null;
  assessment: string | null;
  derivation: string | null;
  degraded: boolean;
  indexReady: boolean | null;
  findings: Finding[];
  holds: Hold[];
}

interface Props {
  review: ReviewDetail;
  /** Reload the review after a 409. */
  onReload?: () => void;
  /** Where the original can be shown beside the text: a fetcher of its bytes, or nothing. */
  originalView?: React.ReactNode;
}

function Confirm({ text, onYes, onNo, busy }: { text: string; onYes: () => void; onNo: () => void; busy: boolean }) {
  return (
    <Alert color="blue" role="alertdialog" aria-label="Confirm">
      <Stack gap="xs">
        <Text size="sm">{text}</Text>
        <Group>
          <Button size="xs" onClick={onYes} loading={busy}>
            Yes, do it
          </Button>
          <Button size="xs" variant="default" onClick={onNo} disabled={busy}>
            Cancel
          </Button>
        </Group>
      </Stack>
    </Alert>
  );
}

/** The other text of the same original beside the shown one, and what a person may decide about it (plan 163, 3.9). */
export function CandidateCompare({ review, onReload, originalView }: Props) {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const candidate = review.candidate;
  // The server lists only what this person may do, with the candidate and without it.
  const offered = new Set<Decision>([...(candidate ? candidate.allowed_decisions : []), ...review.decisions]);
  const has = (d: Decision) => offered.has(d);

  const shownRendition = review.extraction?.rendition ?? null;
  const heldCodes: Hold[] = candidate && candidate.hold_reasons.length ? candidate.hold_reasons : review.hold_reason ? [review.hold_reason] : [];
  const target: Target = candidate
    ? {
        rendition: candidate.rendition,
        build: candidate.build,
        assessment: candidate.assessment.id,
        derivation: candidate.derivation,
        degraded: candidate.state === "degraded",
        indexReady: candidate.index_ready,
        findings: candidate.assessment.open_findings,
        holds: heldCodes,
      }
    : {
        rendition: shownRendition,
        build: null,
        assessment: null,
        derivation: null,
        degraded: false,
        indexReady: review.index_ready,
        findings: [],
        holds: heldCodes,
      };

  const [action, setAction] = useState<Action | null>(null);
  const [reason, setReason] = useState("");
  const [compared, setCompared] = useState(false);
  const [accepted, setAccepted] = useState<boolean[]>(() => target.findings.map(() => false));
  const [acceptDegraded, setAcceptDegraded] = useState(false);
  const [rollbackTo, setRollbackTo] = useState("");
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [changed, setChanged] = useState(false);
  const [preparing, setPreparing] = useState(false);

  // A reloaded review is a new set of findings: nothing accepted yet.
  const findingKey = target.findings.map(findingLine).join("|");
  useEffect(() => {
    setAccepted(target.findings.map(() => false));
    setCompared(false);
  }, [findingKey, review.digest]);

  // a held earlier text is rolled back to only by an override that names its rules; not from this list
  const targets = (review.rollback_targets ?? []).filter((t) => (t.hold_reasons ?? []).length === 0);
  const rollback = targets.find((t) => t.rendition === rollbackTo) ?? targets[0];
  const indexBlocked = target.indexReady === false;

  const actions = CANDIDATE_DECISIONS.filter((d) => has(d));
  const reasonOk = reason.trim().length >= MIN_REASON;

  const ready = (): boolean => {
    switch (action) {
      case "verify":
        return compared && accepted.every(Boolean) && target.derivation !== null;
      case "promote_candidate":
        return !indexBlocked && (!target.degraded || acceptDegraded);
      case "reject_candidate":
        return true;
      case "rollback":
        return rollback !== undefined && reason.trim() !== "";
      case "override":
        return reasonOk && target.holds.length > 0 && (!target.degraded || acceptDegraded) && !indexBlocked;
      case "accept_native":
        return reasonOk;
      default:
        return false;
    }
  };

  const send = async () => {
    if (action === null) return;
    setBusy(true);
    setError(null);
    setPreparing(false);
    const base = { decision: action, digest: review.digest, authority: null, note: reason.trim() };
    const body: components["schemas"]["DecisionRequest"] =
      action === "rollback" && rollback
        ? { ...base, rendition: rollback.rendition, build: rollback.build, assessment: rollback.assessment }
        : {
            ...base,
            rendition: target.rendition,
            build: target.build,
            assessment: target.assessment,
            ...(action === "verify" ? { derivation: target.derivation, accepted_findings: target.findings.map((f) => ({ ...f })) } : {}),
            ...(action === "override" ? { unmet: target.holds, accept: acceptDegraded } : {}),
            ...(action === "promote_candidate" ? { accept: acceptDegraded } : {}),
          };
    try {
      const result = await hubApi.POST("/api/v1/reviews/{rev}/decision", { params: { path: { rev: review.revision } }, body });
      if (result.data === undefined) {
        const e = (typeof result.error === "object" && result.error !== null ? result.error : {}) as Record<string, unknown>;
        const status = result.response.status;
        const code = typeof e.error === "string" ? e.error : "";
        if (code === "proposal_changed") {
          setChanged(true);
        } else if (code === "index_not_ready") {
          setPreparing(true);
        } else if (status === 409 && (isHold(e.reason) || (Array.isArray(e.reasons) && e.reasons.some(isHold)))) {
          const codes = Array.isArray(e.reasons) && e.reasons.length ? e.reasons : [e.reason];
          setError(`Nothing was published. ${holdWords(codes).join(" ")}`);
        } else if (status === 403 && code === "override_refused") {
          setError("You may not set the rule of this policy aside.");
        } else {
          setError(typeof e.message === "string" ? e.message : "The decision could not be saved.");
        }
        setConfirming(false);
        return;
      }
      await queryClient.invalidateQueries({ queryKey: queryKeys.reviews });
      notifications.show({ message: "Decision saved" });
      navigate("/reviews");
    } catch {
      setError("The decision could not be saved.");
      setConfirming(false);
    } finally {
      setBusy(false);
    }
  };

  const CONFIRM: Partial<Record<Decision, string>> = {
    promote_candidate: "Promote the other text? It becomes the text that readers find.",
    reject_candidate: "Reject the other text? It will not be offered again for this original.",
    rollback: "Roll back to the earlier text? Readers will find that text again.",
    override: "Publish against the rule of the policy? The rule is set aside for this text and your reason is recorded.",
    accept_native: "Accept this text without the second reading? Your reason is recorded.",
    verify: "Record that you compared this text with the original?",
  };

  const button: Partial<Record<Decision, string>> = {
    promote_candidate: "Promote the other text",
    reject_candidate: "Reject the other text",
    rollback: "Roll back to the earlier text",
    verify: "Verify against the original",
    override: "Publish against the rule of the policy",
    accept_native: "Accept without the second reading",
  };

  const shownReasons = review.extraction?.reasons ?? [];

  return (
    <Stack aria-label="Other text" component="section">
      {candidate ? (
        <>
          <Title order={2} size="h3">
            Other text of the same original
          </Title>
          <Text size="sm">This is {ORIGIN[candidate.origin]}. Compare it with the text above, then decide.</Text>
          {candidate.reasons.length > 0 ? (
            <ul aria-label="Extraction of the other text" style={{ margin: 0, paddingLeft: 18 }}>
              {candidate.reasons.map((c) => (
                <li key={c}>
                  <Text size="sm" component="span">
                    {reasonText(c)}
                  </Text>
                </li>
              ))}
            </ul>
          ) : null}
          <Title order={3} size="h4">
            Difference between the two texts
          </Title>
          <SimpleGrid cols={{ base: 1, md: originalView ? 2 : 1 }}>
            <DiffView lines={candidate.differences.lines} truncated={candidate.differences.truncated} />
            {originalView ? <Stack aria-label="Original">{originalView}</Stack> : null}
          </SimpleGrid>
          <Table aria-label="Findings of both texts" withTableBorder>
            <Table.Thead>
              <Table.Tr>
                <Table.Th>Text</Table.Th>
                <Table.Th>Assessment</Table.Th>
                <Table.Th>Findings</Table.Th>
              </Table.Tr>
            </Table.Thead>
            <Table.Tbody>
              <Table.Tr>
                <Table.Td>This text</Table.Td>
                <Table.Td>{review.extraction ? (review.extraction.state === "degraded" ? "Degraded extraction" : "Passed extraction") : "Not converted"}</Table.Td>
                <Table.Td>
                  {shownReasons.length > 0 ? shownReasons.map(reasonText).join("; ") : "The review shows no findings for this text."}
                </Table.Td>
              </Table.Tr>
              <Table.Tr>
                <Table.Td>Other text</Table.Td>
                <Table.Td>
                  {candidate.assessment.outcome in ASSESSMENT_WORDS
                    ? ASSESSMENT_WORDS[candidate.assessment.outcome as keyof typeof ASSESSMENT_WORDS]
                    : candidate.assessment.outcome}
                </Table.Td>
                <Table.Td>
                  <FindingList findings={candidate.assessment.open_findings} label="Findings of the other text" />
                </Table.Td>
              </Table.Tr>
            </Table.Tbody>
          </Table>
          <Assessment
            assessment={(candidate.assessment.outcome in ASSESSMENT_WORDS ? candidate.assessment.outcome : "uncertain") as keyof typeof ASSESSMENT_WORDS}
            findings={candidate.assessment.open_findings}
            documentId={review.document}
          />
        </>
      ) : null}

      {candidate && indexBlocked ? (
        <Alert color="blue" role="status">
          {INDEX_PREPARING}
        </Alert>
      ) : null}
      {target.holds.length > 0 ? (
        <Alert color="yellow" title="Held by the policy" role="status">
          {target.holds.map((h) => (
            <Text size="sm" key={h}>
              {HOLD_WORDS[h]}
            </Text>
          ))}
        </Alert>
      ) : null}

      {actions.length > 0 ? (
        <Stack gap="xs" aria-label="Decision on the other text" component="section">
          <Group gap="xs">
            {actions.map((d) => (
              <Button
                key={d}
                variant={action === d ? "filled" : "default"}
                size="xs"
                disabled={(d === "promote_candidate" || d === "override") && indexBlocked}
                onClick={() => {
                  setAction(d);
                  setConfirming(false);
                  setError(null);
                  setPreparing(false);
                }}
              >
                {button[d]}
              </Button>
            ))}
          </Group>

          {action === "verify" ? (
            <Stack gap={4}>
              <Text size="sm">Look at the original beside the text and accept each finding one by one.</Text>
              {target.findings.map((f, i) => (
                <Checkbox
                  key={i}
                  label={`Accept this finding: ${findingLine(f)}`}
                  checked={accepted[i] ?? false}
                  onChange={(e) => {
                    const on = e.currentTarget.checked;
                    setAccepted((a) => a.map((v, j) => (j === i ? on : v)));
                  }}
                />
              ))}
              <Checkbox label={VERIFY_SENTENCE} checked={compared} onChange={(e) => setCompared(e.currentTarget.checked)} />
              <Textarea label="Note" value={reason} onChange={(e) => setReason(e.currentTarget.value)} maxLength={2000} rows={2} />
            </Stack>
          ) : null}

          {(action === "promote_candidate" || action === "override") && target.degraded ? (
            <Checkbox
              label="I accept that this text is degraded"
              checked={acceptDegraded}
              onChange={(e) => setAcceptDegraded(e.currentTarget.checked)}
            />
          ) : null}

          {action === "override" ? (
            <Text size="sm">
              Rule set aside: {target.holds.map((h) => RULE_NAMES[h]).join("; ") || "none is named"}
            </Text>
          ) : null}

          {action === "rollback" ? (
            targets.length > 0 ? (
              <NativeSelect
                label="Earlier text"
                value={rollback?.rendition ?? ""}
                onChange={(e) => setRollbackTo(e.currentTarget.value)}
                data={targets.map((t) => ({
                  value: t.rendition,
                  label: `${ORIGIN[t.origin]}, active since ${t.first_active_at}`,
                }))}
              />
            ) : (
              <Text size="sm">There is no earlier text to go back to.</Text>
            )
          ) : null}

          {action === "override" || action === "accept_native" || action === "rollback" || action === "reject_candidate" ? (
            <Textarea
              label={action === "override" || action === "accept_native" ? "Reason (at least 10 characters)" : "Reason"}
              value={reason}
              onChange={(e) => setReason(e.currentTarget.value)}
              maxLength={2000}
              rows={3}
            />
          ) : null}

          {changed ? (
            <Alert color="yellow" role="alert">
              <Group justify="space-between">
                <span>{CHANGED_TEXT}</span>
                <Button variant="default" size="xs" onClick={onReload}>
                  Reload
                </Button>
              </Group>
            </Alert>
          ) : null}
          {preparing ? (
            <Alert color="blue" role="status">
              {INDEX_PREPARING}
            </Alert>
          ) : null}
          {error ? (
            <Alert color="red" role="alert">
              {error}
            </Alert>
          ) : null}

          {action !== null ? (
            confirming ? (
              <Confirm text={CONFIRM[action] ?? "Save this decision?"} onYes={() => void send()} onNo={() => setConfirming(false)} busy={busy} />
            ) : (
              <Group>
                <Button size="xs" disabled={!ready() || changed} onClick={() => setConfirming(true)}>
                  Continue
                </Button>
              </Group>
            )
          ) : null}
        </Stack>
      ) : null}
      {candidate ? (
        <Anchor component={Link} to={`/doc/${review.document}`} target="_blank" size="sm">
          Open the published text of this document
        </Anchor>
      ) : null}
    </Stack>
  );
}

export default CandidateCompare;
