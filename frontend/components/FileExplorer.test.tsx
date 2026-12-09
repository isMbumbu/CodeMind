import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { SourceFile } from "../lib/api";
import { FileExplorer } from "./FileExplorer";

afterEach(cleanup);

const file = (path: string): SourceFile => ({ path, language: "python", size_bytes: 100, line_count: 10 });
const files = { status: "loaded" as const, files: [file("src/app/auth.py"), file("src/app/db.py"), file("README.md")] };

describe("FileExplorer", () => {
  it("expands directories and opens files", async () => {
    const onOpen = vi.fn();
    render(<FileExplorer files={files} activePath={null} onOpen={onOpen} />);
    expect(screen.queryByText("auth.py")).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: /src/ }));
    await userEvent.click(screen.getByRole("button", { name: /app/ }));
    await userEvent.click(screen.getByText("auth.py"));
    expect(onOpen).toHaveBeenCalledWith("src/app/auth.py");
  });

  it("filters by path and reveals matching files", async () => {
    render(<FileExplorer files={files} activePath={null} onOpen={() => undefined} />);
    await userEvent.type(screen.getByPlaceholderText("Filter files"), "db");
    expect(screen.getByText("db.py")).toBeTruthy();
    expect(screen.queryByText("auth.py")).toBeNull();
    expect(screen.queryByText("README.md")).toBeNull();
  });

  it("reveals the open file", () => {
    render(<FileExplorer files={files} activePath="src/app/db.py" onOpen={() => undefined} />);
    expect(screen.getByText("db.py").closest("button")?.className).toContain("active");
  });
});
