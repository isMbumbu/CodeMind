import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { SourceFile } from "../lib/api";
import { CommandPalette } from "./CommandPalette";

afterEach(cleanup);

const file = (path: string): SourceFile => ({ path, language: "python", size_bytes: 1, line_count: 1 });

function setup(canAsk = true) {
  const handlers = { onClose: vi.fn(), onAsk: vi.fn(), onSelectRepo: vi.fn(), onOpenFile: vi.fn(), overview: vi.fn() };
  render(
    <CommandPalette
      open
      onClose={handlers.onClose}
      actions={[{ id: "overview", label: "Go to overview", icon: "overview", run: handlers.overview }]}
      repos={[]}
      selectedRepoId={null}
      files={[file("src/click/core.py"), file("src/click/_compat.py")]}
      canAsk={canAsk}
      onAsk={handlers.onAsk}
      onSelectRepo={handlers.onSelectRepo}
      onOpenFile={handlers.onOpenFile}
    />,
  );
  return handlers;
}

describe("CommandPalette", () => {
  it("opens the best-matching file with the keyboard", async () => {
    const h = setup();
    await userEvent.keyboard("core.py");
    // The first option asks the question; the next is the best file match.
    await userEvent.keyboard("{ArrowDown}{Enter}");
    expect(h.onOpenFile).toHaveBeenCalledWith("src/click/core.py");
    expect(h.onClose).toHaveBeenCalled();
  });

  it("asks the typed question when chosen first", async () => {
    const h = setup();
    await userEvent.keyboard("how are options parsed{Enter}");
    expect(h.onAsk).toHaveBeenCalledWith("how are options parsed");
  });

  it("does not offer to ask when the repository is not ready", async () => {
    const h = setup(false);
    await userEvent.keyboard("overview{Enter}");
    expect(h.onAsk).not.toHaveBeenCalled();
    expect(h.overview).toHaveBeenCalled();
    expect(screen.queryByText("Ask CodeMind")).toBeNull();
  });
});
