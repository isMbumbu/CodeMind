import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { ChangeReport, ChangeReview, Repository } from "../lib/api";
import { freshnessText } from "../lib/changes";
import { ReviewSummary } from "./ChangeRiskView";

afterEach(cleanup);

const FRESHNESS: ChangeReview["freshness"] = {
  state: "open",
  created_at: "2025-03-07T00:00:00+00:00",
  age_days: 645,
  base_ref: "main",
  commits_behind: 47,
  stale: true,
};

const REVIEW: ChangeReview = {
  headline: "Needs a careful review",
  reasons: ["Changes 3 definition(s) in 4 file(s).", "This change was opened 645 days ago."],
  confirmed: ["`src/pages/Vendors.css` moved to `src/styles/Vendors.css`, and its importer was updated."],
  checklist: [
    {
      text: "Open the Vendors screen (`src/pages/Vendors.jsx`) and use what changed: `ViewVendor`.",
      evidence: { path: "src/components/ViewVendor.jsx", line: 1, kind: "definition", detail: null },
    },
  ],
  moves: [],
  freshness: FRESHNESS,
  test_files: 0,
  app_shell: [],
};

describe("freshnessText", () => {
  it("states the state, age and distance from the base branch", () => {
    expect(freshnessText(FRESHNESS)).toBe("open · opened 645 days ago · 47 commits behind main");
    expect(freshnessText({ ...FRESHNESS, state: "merged", commits_behind: 0, age_days: 0 })).toBe(
      "already merged · opened today · up to date with main",
    );
    expect(
      freshnessText({
        state: null,
        created_at: null,
        age_days: null,
        base_ref: null,
        commits_behind: null,
        stale: false,
      }),
    ).toBeNull();
  });
});

describe("ReviewSummary", () => {
  it("shows the verdict, flags a stale change, and lets the reviewer tick off checks", async () => {
    const onOpenFile = vi.fn();
    const cite = {
      report: { head_sha: "h", base_sha: "b", url: "" } as ChangeReport,
      repo: { source_url: "https://github.com/a/b" } as Repository,
      changed: new Set<string>(),
      onOpenFile,
    };
    render(<ReviewSummary review={REVIEW} cite={cite} />);
    expect(screen.getByRole("heading", { name: "Needs a careful review" })).toBeTruthy();
    expect(screen.getByText(/47 commits behind main/).className).toContain("stale");
    expect(screen.getByText("Checked and fine")).toBeTruthy();

    const check = screen.getByRole("checkbox");
    await userEvent.click(check);
    expect((check as HTMLInputElement).checked).toBe(true);
    await userEvent.click(screen.getByRole("button", { name: /ViewVendor\.jsx:1/ }));
    expect(onOpenFile).toHaveBeenCalledWith("src/components/ViewVendor.jsx", 1);
  });
});
