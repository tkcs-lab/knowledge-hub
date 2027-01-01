import { http, HttpResponse } from "msw";
import type { components } from "../../api/schema";
import { currentPerson } from "./session";

type ReviewRow = components["schemas"]["ReviewRow"];
type ReviewDetail = components["schemas"]["ReviewDetail"];
type DecisionRequest = components["schemas"]["DecisionRequest"];

export const reviewRows: ReviewRow[] = [
  {
    revision: "11111111-1111-4111-8111-111111111111",
    document: "22222222-2222-4222-8222-222222222222",
    title: "Sales discount policy",
    group: "sales",
    approver_group: "sales",
    policy: "default",
    number: 3,
    submitted_at: "2030-01-01T09:00:00Z",
    submitter: "writer@example.com",
    content_type: "text/markdown",
    extraction: null,
    local_only: false,
  },
  {
    revision: "33333333-3333-4333-8333-333333333333",
    document: "44444444-4444-4444-8444-444444444444",
    title: "Partner price list (scanned)",
    group: "sales",
    approver_group: "sales",
    policy: "default",
    number: 1,
    submitted_at: "2030-01-02T10:30:00Z",
    submitter: "writer@example.com",
    content_type: "application/pdf",
    extraction: "degraded",
    local_only: false,
  },
];

export function reviewDetail(rev: string): ReviewDetail | undefined {
  const row = reviewRows.find((r) => r.revision === rev);
  if (!row) return undefined;
  const degraded = row.extraction === "degraded";
  return {
    ...row,
    authority: "guideline",
    sha256: "ab".repeat(32),
    source: "drive",
    source_ref: "sales/discounts.md",
    state: "pending",
    submitter_type: "person",
    summary: "Update the discount limits",
    decisions: degraded ? ["accept_degraded", "reject", "changes"] : ["approve", "reject", "changes"],
    authorities: ["note", "guideline", "policy"],
    digest: "digest-" + row.number,
    index_ready: degraded ? null : true,
    hold_reason: null,
    candidate: null,
    meta: [
      { field: "title", published: "Sales discounts", proposed: row.title, changed: true },
      { field: "authority", published: "guideline", proposed: "guideline", changed: false },
    ],
    diff: {
      truncated: false,
      lines: [
        { kind: "hunk", text: "@@ -1,3 +1,4 @@" },
        { kind: "context", text: "# Discounts" },
        { kind: "del", text: "Up to 10 percent." },
        { kind: "add", text: "Up to 15 percent.<script>alert(1)</script>" },
        { kind: "add", text: "Approved by⟨U+202E⟩ finance." },
      ],
    },
    extraction: degraded
      ? { rendition: "55555555-5555-4555-8555-555555555555", state: "degraded", reasons: ["table lost"], figures: null }
      : null,
  };
}

const forbidden = () => HttpResponse.json({ error: "forbidden", message: "You cannot open this page." }, { status: 403 });

function reauth(): boolean {
  try {
    return localStorage.getItem("kh-mock-reauth") !== null;
  } catch {
    return false;
  }
}

export const handlers = [
  http.get("*/api/v1/reviews", () => {
    if (currentPerson() === "reader") return forbidden();
    return HttpResponse.json({ items: reviewRows });
  }),
  http.get("*/api/v1/reviews/:rev", ({ params }) => {
    if (currentPerson() === "reader") return forbidden();
    const detail = reviewDetail(String(params.rev));
    if (!detail) return HttpResponse.json({ error: "not_found", message: "Not found." }, { status: 404 });
    return HttpResponse.json(detail);
  }),
  http.post("*/api/v1/reviews/:rev/decision", async ({ request, params }) => {
    if (currentPerson() === "reader") return forbidden();
    if (reauth()) return HttpResponse.json({ error: "reauth", message: "Sign in again." }, { status: 401 });
    const body = (await request.json()) as DecisionRequest;
    if (body.digest === "stale") {
      return HttpResponse.json(
        {
          error: "proposal_changed",
          message: "This proposal changed since you opened it. Reload to see the new version.",
        },
        { status: 409 },
      );
    }
    const row = reviewRows.find((r) => r.revision === params.rev);
    return HttpResponse.json({
      state: body.decision === "reject" ? "rejected" : body.decision === "changes" ? "changes_requested" : "published",
      revision: String(params.rev),
      number: row?.number ?? 1,
    });
  }),
];
