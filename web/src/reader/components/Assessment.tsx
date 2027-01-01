import { Anchor, Badge, Group, List, Stack, Text } from "@mantine/core";
import { Link } from "react-router";
import type { components } from "../../shared/api/schema";

export type AssessmentState = NonNullable<components["schemas"]["DocumentDetail"]["assessment"]>;
type Finding = { page?: number | null };

/** The four words of an assessment (plan 163, 3.9 and 3.11). "Clear" means only that the checks found nothing. */
export const ASSESSMENT_WORDS: Record<AssessmentState, string> = {
  not_assessed: "Not assessed",
  clear: "No problem found by the checks",
  uncertain: "Uncertain",
  failed: "Failed",
};

const COLORS: Record<AssessmentState, string> = {
  not_assessed: "gray",
  clear: "green",
  uncertain: "yellow",
  failed: "red",
};

export const CLEAR_NOTE = "The checks found nothing. No person has verified this text.";
export const PROVISIONAL_WORDS = "Provisional: the second reading that the policy asks for is not accepted yet";

/** Reason and check codes in plain words; a code that is not listed is shown with its underscores as spaces. */
const REASON_WORDS: Record<string, string> = {
  incomplete_checks: "some checks could not run",
  header_unknown: "the table has no recognized column headings",
  no_header: "the table has no recognized column headings",
  check_failed: "a check failed to run",
  check_error: "a check failed to run",
  unknown_check: "a check is not known to this version",
  unknown_version: "a check has a version that is not known",
  no_second_reading: "there is no second reading to compare with",
  recovery_unavailable: "the repair of damaged text could not be measured",
  table_text_coverage: "words of a table are in no cell",
  table_header: "the header of a table is missing or doubtful",
  table_groups: "a group row of a table is doubtful",
  table_boundary: "the edge of a table is doubtful",
  table_alignment: "a cell does not sit where the page shows it",
  control_state: "a check box or field may be read wrongly",
  label_value: "a value has no label",
  text_agreement: "digits or words differ from an independent reading",
  heading_scope: "a heading may belong to a table",
  cross_recognition: "the two readings differ",
  derived_tables: "a table cell is missing in the stored text",
  derived_headings: "a heading of a passage is doubtful",
  derived_unknown_header: "a table without headings is not marked as such",
  derived_coverage: "some text is missing in the stored text",
  derived_doubt: "a doubt lies on no passage",
};

export function assessmentReason(code: string): string {
  return REASON_WORDS[code] ?? code.replaceAll("_", " ");
}

/** The pages of the findings, each once, in order. */
export function findingPages(findings: readonly Finding[] | null | undefined): number[] {
  const pages = (findings ?? []).map((f) => f.page).filter((p): p is number => typeof p === "number");
  return [...new Set(pages)].sort((a, b) => a - b);
}

interface Props {
  assessment: AssessmentState | null | undefined;
  reasons?: readonly string[] | null;
  provisional?: boolean | null;
  findings?: readonly (Finding & { check?: string | null; reason?: string | null })[] | null;
  /** The document whose original the page links point to. */
  documentId?: string;
  /** The mark alone, for a hit in a list. */
  compact?: boolean;
}

/** What the checks say about a text, and whether it still waits for the second reading. Text is shown as text. */
export function Assessment({ assessment, reasons, provisional, findings, documentId, compact = false }: Props) {
  if (assessment === null || assessment === undefined) return null;
  const list = (reasons ?? []).slice(0, 5);
  const pages = findingPages(findings);
  if (compact) {
    return (
      <Group gap={6} aria-label="Assessment">
        <Badge color={COLORS[assessment]} variant="light" tt="none">
          {ASSESSMENT_WORDS[assessment]}
        </Badge>
        {list.length > 0 ? (
          <Text size="xs" component="span">
            {list.map(assessmentReason).join("; ")}
          </Text>
        ) : null}
        {provisional === true ? (
          <Badge color="orange" variant="outline" tt="none">
            Provisional
          </Badge>
        ) : null}
      </Group>
    );
  }
  return (
    <Stack gap={4} aria-label="Assessment">
      <Group gap="xs">
        <Text fw={600} size="sm">
          Assessment
        </Text>
        <Badge color={COLORS[assessment]} variant="light" tt="none">
          {ASSESSMENT_WORDS[assessment]}
        </Badge>
      </Group>
      {assessment === "clear" ? (
        <Text size="sm" c="dimmed">
          {CLEAR_NOTE}
        </Text>
      ) : null}
      {list.length > 0 ? (
        <List size="sm" aria-label="Assessment reasons">
          {list.map((c) => (
            <List.Item key={c}>{assessmentReason(c)}</List.Item>
          ))}
        </List>
      ) : null}
      {pages.length > 0 ? (
        <Group gap="xs" aria-label="Pages with a doubt">
          <Text size="sm">Pages to compare with the original:</Text>
          {pages.map((p) =>
            documentId ? (
              <Anchor key={p} component={Link} to={`/doc/${documentId}#page=${p}`} size="sm">
                page {p}
              </Anchor>
            ) : (
              <Text key={p} size="sm" component="span">
                page {p}
              </Text>
            ),
          )}
        </Group>
      ) : null}
      {provisional === true ? (
        <Text size="sm" fw={600}>
          {PROVISIONAL_WORDS}
        </Text>
      ) : null}
    </Stack>
  );
}

export default Assessment;
