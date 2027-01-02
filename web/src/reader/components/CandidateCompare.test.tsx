import "../../shared/theme/jsdomPolyfills";
import { MantineProvider } from "@mantine/core";
import { QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterAll, afterEach, describe, expect, it, vi } from "vitest";
import { queryClient } from "../../shared/api/client";
import type { components } from "../../shared/api/schema";
import { reviewDetail } from "../../shared/mocks/hub/reviews";
import { server } from "../../shared/mocks/server";
import { CandidateCompare, INDEX_PREPARING, VERIFY_SENTENCE } from "./CandidateCompare";

await vi.hoisted(async () => {
  const { server } = await import("../../shared/mocks/server");
  server.listen();
});

afterEach(() => {
  server.resetHandlers();
  localStorage.clear();
  queryClient.clear();
});
afterAll(() => server.close());

type Review = components["schemas"]["ReviewDetail"];
type Candidate = components["schemas"]["ReviewCandidate"];

const REV = "11111111-1111-4111-8111-111111111111";
const CAND = "66666666-6666-4666-8666-666666666666";
const BUILD = "77777777-7777-4777-8777-777777777777";
const ASSESS = "88888888-8888-4888-8888-888888888888";
const DERIV = "99999999-9999-4999-8999-999999999999";

function candidate(over: Partial<Candidate> = {}): Candidate {
  return {
    rendition: CAND,
    origin: "enhanced",
    state: "passed",
    reasons: [],
    build: BUILD,
    index_ready: true,
    derivation: DERIV,
    assessment: {
      id: ASSESS,
      outcome: "uncertain",
      derivation_id: DERIV,
      open_findings: [
        { check: "table_header", reason: "no_header", page: 2, box: null },
        { check: "text_agreement", reason: "digits_differ", page: 5, box: [1, 2, 3, 4] },
      ],
    },
    hold_reasons: [],
    allowed_decisions: ["promote_candidate", "reject_candidate", "verify"],
    differences: {
      truncated: false,
      lines: [
        { kind: "hunk", text: "@@ -1,2 +1,2 @@" },
        { kind: "del", text: "| Item | Price |" },
        { kind: "add", text: "| Item | Price EUR |" },
        { kind: "context", text: "| Tea | 3 |" },
      ],
    },
    ...over,
  };
}

function review(over: Partial<Review> = {}, cand: Candidate | null = candidate()): Review {
  return {
    ...reviewDetail(REV)!,
    decisions: ["approve", "reject", "changes"],
    extraction: { rendition: "55555555-5555-4555-8555-555555555555", state: "passed", reasons: [], figures: null },
    candidate: cand,
    rollback_targets: [],
    ...over,
  };
}

function renderCompare(r: Review, originalView?: React.ReactNode) {
  localStorage.setItem("kh-mock-person", "approver");
  return render(
    <MantineProvider>
      <QueryClientProvider client={queryClient}>
        <MemoryRouter initialEntries={["/x"]}>
          <Routes>
            <Route path="/x" element={<CandidateCompare review={r} originalView={originalView} />} />
            <Route path="/reviews" element={<p>list</p>} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>
    </MantineProvider>,
  );
}

function capture(answer?: () => Response) {
  const seen = vi.fn();
  server.use(
    http.post("*/api/v1/reviews/:rev/decision", async ({ request }) => {
      seen(await request.json());
      return answer ? answer() : HttpResponse.json({ state: "published", revision: REV, number: 3 });
    }),
  );
  return seen;
}

const click = (name: string) => fireEvent.click(screen.getByRole("button", { name }));

describe("CandidateCompare", () => {
  it("Approver compares: a table row in the difference, the findings of both texts, no button before a choice", () => {
    renderCompare(review({ extraction: { rendition: "r", state: "degraded", reasons: ["table_errors"], figures: null } }));
    expect(screen.getByText("| Item | Price EUR |")).toBeTruthy();
    expect(screen.getByText("| Item | Price |")).toBeTruthy();
    const table = screen.getByRole("table", { name: "Findings of both texts" });
    expect(table.textContent).toContain("some tables could not be read");
    expect(table.textContent).toContain("page 2");
    expect(table.textContent).toContain("page 5");
    expect(table.textContent).toContain("Uncertain");
    expect(screen.queryByRole("button", { name: "Continue" })).toBeNull();
    expect(screen.getByText("Pages to compare with the original:")).toBeTruthy();
  });

  it("promotes only after a confirmation, with the ids the person saw", async () => {
    const seen = capture();
    renderCompare(review());
    click("Promote the other text");
    click("Continue");
    expect(seen).not.toHaveBeenCalled();
    click("Cancel");
    expect(seen).not.toHaveBeenCalled();
    click("Continue");
    click("Yes, do it");
    await screen.findByText("list");
    expect(seen).toHaveBeenCalledWith(
      expect.objectContaining({ decision: "promote_candidate", rendition: CAND, build: BUILD, assessment: ASSESS, digest: "digest-3", accept: false }),
    );
  });

  it("rejects with a confirmation", async () => {
    const seen = capture();
    renderCompare(review());
    click("Reject the other text");
    fireEvent.change(screen.getByLabelText("Reason"), { target: { value: "wrong headings" } });
    click("Continue");
    click("Yes, do it");
    await screen.findByText("list");
    expect(seen).toHaveBeenCalledWith(expect.objectContaining({ decision: "reject_candidate", rendition: CAND, note: "wrong headings" }));
  });

  it("rolls back to a chosen earlier text with a confirmation", async () => {
    const seen = capture();
    const targets = [
      { rendition: "a1111111-1111-4111-8111-111111111111", build: "b1111111-1111-4111-8111-111111111111", assessment: null, origin: "native" as const, first_active_at: "2030-01-01T00:00:00Z" },
      { rendition: "a2222222-2222-4222-8222-222222222222", build: "b2222222-2222-4222-8222-222222222222", assessment: ASSESS, origin: "enhanced" as const, first_active_at: "2030-02-01T00:00:00Z" },
    ];
    renderCompare(review({ decisions: ["approve", "rollback"], rollback_targets: targets }, candidate({ allowed_decisions: [] })));
    click("Roll back to the earlier text");
    fireEvent.change(screen.getByLabelText("Earlier text"), { target: { value: targets[1]!.rendition } });
    fireEvent.change(screen.getByLabelText("Reason"), { target: { value: "the new text lost a column" } });
    click("Continue");
    click("Yes, do it");
    await screen.findByText("list");
    expect(seen).toHaveBeenCalledWith(
      expect.objectContaining({ decision: "rollback", rendition: targets[1]!.rendition, build: targets[1]!.build, assessment: ASSESS }),
    );
  });

  it("offers no ordinary rollback to an earlier text that a rule holds", async () => {
    const seen = capture();
    const targets = [
      { rendition: "a3333333-3333-4333-8333-333333333333", build: "b3333333-3333-4333-8333-333333333333", assessment: null, origin: "native" as const, first_active_at: "2030-01-01T00:00:00Z", hold_reasons: ["verification_required" as const] },
      { rendition: "a4444444-4444-4444-8444-444444444444", build: "b4444444-4444-4444-8444-444444444444", assessment: null, origin: "native" as const, first_active_at: "2030-02-01T00:00:00Z", hold_reasons: [] },
    ];
    renderCompare(review({ decisions: ["approve", "rollback"], rollback_targets: targets }, candidate({ allowed_decisions: [] })));
    click("Roll back to the earlier text");
    expect(screen.queryByRole("option", { name: new RegExp(targets[0]!.first_active_at.slice(0, 10)) })).toBeNull();
    fireEvent.change(screen.getByLabelText("Reason"), { target: { value: "the new text lost a column" } });
    click("Continue");
    click("Yes, do it");
    await screen.findByText("list");
    expect(seen).toHaveBeenCalledWith(expect.objectContaining({ decision: "rollback", rendition: targets[1]!.rendition }));
  });

  it("verifies only with the original beside the text, the sentence and every finding accepted", async () => {
    const seen = capture();
    renderCompare(review(), <p>the original page</p>);
    expect(screen.getByText("the original page")).toBeTruthy();
    click("Verify against the original");
    const go = screen.getByRole("button", { name: "Continue" }) as HTMLButtonElement;
    expect(go.disabled).toBe(true);
    fireEvent.click(screen.getByLabelText(VERIFY_SENTENCE));
    fireEvent.click(screen.getByLabelText(/Accept this finding: .*page 2/));
    expect(go.disabled).toBe(true);
    fireEvent.click(screen.getByLabelText(/Accept this finding: .*page 5/));
    expect(go.disabled).toBe(false);
    click("Continue");
    click("Yes, do it");
    await screen.findByText("list");
    const body = seen.mock.calls[0]![0] as Record<string, unknown>;
    expect(body.decision).toBe("verify");
    expect(body.derivation).toBe(DERIV);
    expect(body.accepted_findings).toEqual([
      { check: "table_header", reason: "no_header", page: 2, box: null },
      { check: "text_agreement", reason: "digits_differ", page: 5, box: [1, 2, 3, 4] },
    ]);
  });

  it("a person who may override sets a rule aside with a reason and the name of the rule", async () => {
    const seen = capture();
    renderCompare(
      review({}, candidate({ allowed_decisions: ["override", "reject_candidate"], hold_reasons: ["verification_required"] })),
    );
    expect(screen.getByText("The policy needs a person to compare this text with the original first.")).toBeTruthy();
    click("Publish against the rule of the policy");
    expect(screen.getByText("Rule set aside: verification against the original")).toBeTruthy();
    const go = screen.getByRole("button", { name: "Continue" }) as HTMLButtonElement;
    fireEvent.change(screen.getByLabelText("Reason (at least 10 characters)"), { target: { value: "too short" } });
    expect(go.disabled).toBe(true);
    fireEvent.change(screen.getByLabelText("Reason (at least 10 characters)"), { target: { value: "the customer waits for it" } });
    expect(go.disabled).toBe(false);
    click("Continue");
    click("Yes, do it");
    await screen.findByText("list");
    expect(seen).toHaveBeenCalledWith(
      expect.objectContaining({ decision: "override", unmet: ["verification_required"], note: "the customer waits for it", rendition: CAND }),
    );
  });

  it("a refused override says so and nothing leaves the page", async () => {
    capture(() => HttpResponse.json({ error: "override_refused", message: "You may not set the rule of this policy aside." }, { status: 403 }));
    renderCompare(review({}, candidate({ allowed_decisions: ["override"], hold_reasons: ["awaiting_enhancement"] })));
    click("Publish against the rule of the policy");
    fireEvent.change(screen.getByLabelText("Reason (at least 10 characters)"), { target: { value: "the customer waits for it" } });
    click("Continue");
    click("Yes, do it");
    expect((await screen.findByRole("alert")).textContent).toBe("You may not set the rule of this policy aside.");
    expect(screen.queryByText("list")).toBeNull();
  });

  it("accepts a provisional text without the second reading, under the same conditions", async () => {
    const seen = capture();
    renderCompare(review({ decisions: ["approve", "accept_native"], hold_reason: "awaiting_enhancement" }, null));
    expect(screen.getByText("The policy waits for the enhanced text; this text is held until it is decided.")).toBeTruthy();
    click("Accept without the second reading");
    fireEvent.change(screen.getByLabelText("Reason (at least 10 characters)"), { target: { value: "the enhancement is not coming" } });
    click("Continue");
    click("Yes, do it");
    await screen.findByText("list");
    expect(seen).toHaveBeenCalledWith(
      expect.objectContaining({ decision: "accept_native", rendition: "55555555-5555-4555-8555-555555555555" }),
    );
  });

  it("a person without the right sees neither override nor accept-without-second-reading", () => {
    renderCompare(review({ decisions: ["approve", "reject"], hold_reason: "awaiting_enhancement" }, candidate({ allowed_decisions: ["reject_candidate"], hold_reasons: ["awaiting_enhancement"] })));
    expect(screen.queryByRole("button", { name: "Publish against the rule of the policy" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Accept without the second reading" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Promote the other text" })).toBeNull();
    expect(screen.getByRole("button", { name: "Reject the other text" })).toBeTruthy();
  });

  it("a person with no decision at all sees the comparison and no button", () => {
    renderCompare(review({ decisions: [] }, candidate({ allowed_decisions: [] })));
    expect(screen.getByText("| Item | Price EUR |")).toBeTruthy();
    expect(screen.queryAllByRole("button")).toHaveLength(0);
  });

  it("Index is being prepared: the words, and no way to promote", () => {
    renderCompare(review({}, candidate({ index_ready: false })));
    expect(screen.getByText(INDEX_PREPARING)).toBeTruthy();
    expect(INDEX_PREPARING).toBe("The index of this text is being prepared. Try again in a moment.");
    expect((screen.getByRole("button", { name: "Promote the other text" }) as HTMLButtonElement).disabled).toBe(true);
  });

  it("a refusal for the index says the same words", async () => {
    capture(() => HttpResponse.json({ error: "index_not_ready", message: "server words" }, { status: 409 }));
    renderCompare(review());
    click("Promote the other text");
    click("Continue");
    click("Yes, do it");
    expect(await screen.findByText(INDEX_PREPARING)).toBeTruthy();
    expect(screen.queryByText("list")).toBeNull();
  });

  it("a held decision shows the hold reason in words, not the code", async () => {
    capture(() =>
      HttpResponse.json(
        { error: "publication_held", message: "x", reason: "verification_required", reasons: ["verification_required", "enhancement_failed"] },
        { status: 409 },
      ),
    );
    renderCompare(review());
    click("Promote the other text");
    click("Continue");
    click("Yes, do it");
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("Nothing was published.");
    expect(alert.textContent).toContain("The policy needs a person to compare this text with the original first.");
    expect(alert.textContent).toContain("The enhancement failed; this text is held until it is decided.");
    expect(alert.textContent).not.toContain("verification_required");
  });

  it("a changed proposal asks for a reload", async () => {
    capture(() => HttpResponse.json({ error: "proposal_changed", message: "x" }, { status: 409 }));
    renderCompare(review());
    click("Promote the other text");
    click("Continue");
    click("Yes, do it");
    await waitFor(() => expect(screen.getByText("This proposal changed since you opened it. Reload to see the new version.")).toBeTruthy());
  });

  it("a degraded other text needs an explicit acceptance to be promoted", async () => {
    const seen = capture();
    renderCompare(review({}, candidate({ state: "degraded", reasons: ["table_errors"] })));
    expect(screen.getByText("some tables could not be read")).toBeTruthy();
    click("Promote the other text");
    const go = screen.getByRole("button", { name: "Continue" }) as HTMLButtonElement;
    expect(go.disabled).toBe(true);
    fireEvent.click(screen.getByLabelText("I accept that this text is degraded"));
    expect(go.disabled).toBe(false);
    click("Continue");
    click("Yes, do it");
    await screen.findByText("list");
    expect(seen).toHaveBeenCalledWith(expect.objectContaining({ accept: true }));
  });

  it("shows text from the server as text", () => {
    const c = candidate();
    c.differences.lines.push({ kind: "add", text: "<img src=x onerror=alert(1)>" });
    c.assessment.open_findings = [{ check: "<b>bold</b>", reason: null, page: null, box: null }];
    const { container } = renderCompare(review({}, c));
    expect(container.querySelector("img")).toBeNull();
    expect(container.querySelector("b")).toBeNull();
    expect(container.textContent).toContain("<img src=x onerror=alert(1)>");
  });
});
