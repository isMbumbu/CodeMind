import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { GraphSummary } from "../lib/api";
import { KnowledgeGraph, SymbolKinds } from "./KnowledgeGraph";

afterEach(cleanup);

const summary = {
  analyzer_version: "1",
  commit_sha: "abc",
  files_analyzed: 4,
  files_total: 9,
  symbols: 12,
  symbol_kinds: { method: 6, function: 4, class: 2 },
  edges: {},
  inferred_edges: 0,
  routes: [],
  entry_points: [],
  findings: [],
  external_services: [],
  env_vars: [],
  imports: [
    ["api/routes.py", "core/config.py"],
    ["api/routes.py", "api/schemas.py"],
  ],
} as GraphSummary;
const loaded = { status: "loaded", value: summary } as const;

describe("KnowledgeGraph", () => {
  it("shows the real counts and opens a file's change impact from its dot", async () => {
    const onOpenImpact = vi.fn();
    render(<KnowledgeGraph graph={loaded} onOpenImpact={onOpenImpact} onAction={vi.fn()} />);
    expect(screen.getByText("6").parentElement?.textContent).toBe("6 method");
    expect(screen.getByText(/3 files · 2 import links/)).toBeTruthy();
    await userEvent.click(screen.getByRole("button", { name: /^api\/routes\.py: 2 import links/ }));
    expect(onOpenImpact).toHaveBeenCalledWith("api/routes.py");
  });

  it("starts investigations from its actions", async () => {
    const onAction = vi.fn();
    render(<KnowledgeGraph graph={loaded} onOpenImpact={vi.fn()} onAction={onAction} />);
    await userEvent.click(screen.getByRole("button", { name: "Trace a flow" }));
    await userEvent.click(screen.getByRole("button", { name: "Review a pull request" }));
    expect(onAction.mock.calls).toEqual([["trace"], ["changes"]]);
  });

  it("says so when there is nothing to draw, instead of drawing something", () => {
    render(
      <KnowledgeGraph
        graph={{ status: "loaded", value: { ...summary, imports: [] } }}
        onOpenImpact={vi.fn()}
        onAction={vi.fn()}
      />,
    );
    expect(screen.getByText(/No imports between analysed files/)).toBeTruthy();
    expect(screen.queryByRole("img")).toBeNull();
  });
});

describe("SymbolKinds", () => {
  it("ranks definitions by kind with the total and the analysed share", () => {
    render(<SymbolKinds graph={loaded} />);
    expect(screen.getByText("12 total · 4 of 9 files analysed")).toBeTruthy();
    const rows = screen.getAllByRole("listitem").map((li) => li.textContent);
    expect(rows).toEqual(["method6", "function4", "class2"]);
  });
});
