import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { Citation } from "../lib/api";
import { AnswerBody } from "./AnswerBody";

afterEach(cleanup);

const citations: Citation[] = [
  { path: "src/app/auth.py", start_line: 1, end_line: 40, score: 0.61, snippet: "def authenticate(): ...", url: null },
];

describe("AnswerBody", () => {
  it("links a supported reference to its retrieved excerpt", () => {
    render(<AnswerBody messageId="m1" citations={citations} text="Passwords are hashed in [src/app/auth.py:8-12]." />);
    const chip = screen.getByRole("button", { name: /auth\.py:8-12/ });
    expect(chip.textContent).toContain("1");
  });

  it("flags a reference that no retrieved excerpt supports", () => {
    render(<AnswerBody messageId="m1" citations={citations} text="See [src/app/auth.py:90-95] and [src/other.py:1]." />);
    expect(screen.queryByRole("button")).toBeNull();
    const flagged = screen.getAllByTitle(/not among the retrieved excerpts/);
    expect(flagged).toHaveLength(2);
  });

  it("renders Markdown but never raw HTML from the model", () => {
    const { container } = render(
      <AnswerBody
        messageId="m1"
        citations={[]}
        text={"**bold** and `code`\n\n<img src=x onerror=alert(1)><script>alert(1)</script>"}
      />,
    );
    expect(container.querySelector("strong")?.textContent).toBe("bold");
    expect(container.querySelector("code")?.textContent).toBe("code");
    expect(container.querySelector("img")).toBeNull();
    expect(container.querySelector("script")).toBeNull();
  });

  it("does not turn references inside code blocks into chips", () => {
    const { container } = render(
      <AnswerBody messageId="m1" citations={citations} text={"```\nlookup[src/app/auth.py:8-12]\n```"} />,
    );
    expect(container.querySelector(".cite-chip")).toBeNull();
    expect(container.querySelector("pre")?.textContent).toContain("[src/app/auth.py:8-12]");
  });

  it("selects the supporting source when a chip is clicked", async () => {
    const onCite = vi.fn();
    render(<AnswerBody messageId="m1" citations={citations} onCite={onCite} text="Hashing: [src/app/auth.py:8-12]." />);
    await userEvent.click(screen.getByRole("button", { name: /auth\.py:8-12/ }));
    expect(onCite).toHaveBeenCalledWith(0);
  });

  it("highlights fenced code and offers a copy button", () => {
    const { container } = render(
      <AnswerBody messageId="m1" citations={[]} text={"```python\ndef login(user):\n    return True\n```"} />,
    );
    expect(container.querySelector(".md-code-bar")?.textContent).toContain("python");
    expect(container.querySelector(".hljs-keyword")?.textContent).toBe("def");
    expect(screen.getByRole("button", { name: "Copy code" })).toBeTruthy();
  });

  it("renders a structured answer as labelled sections with working citation chips", async () => {
    const onCite = vi.fn();
    const text = [
      "## Findings",
      "- Passwords are hashed [src/app/auth.py:8-12].",
      "## Recommendations",
      "- Compare in constant time.",
      "## Not shown in the excerpts",
      "Session expiry.",
    ].join("\n");
    render(<AnswerBody messageId="m1" citations={citations} onCite={onCite} text={text} />);
    for (const label of ["Findings", "Recommendations", "Not verified from the excerpts"]) {
      expect(screen.getByRole("region", { name: label })).toBeTruthy();
    }
    expect(screen.queryByRole("heading", { level: 2 })).toBeNull(); // headings became section labels
    await userEvent.click(screen.getByRole("button", { name: /auth\.py:8-12/ }));
    expect(onCite).toHaveBeenCalledWith(0);
  });

  it("turns <br> written by the model into line breaks without rendering HTML", () => {
    const { container } = render(
      <AnswerBody messageId="m1" citations={[]} text={"| Layer | Role |\n|---|---|\n| Frontend | React<br>• Vite<br/>• Tailwind |"} />,
    );
    const cell = container.querySelectorAll("td")[1];
    expect(cell.querySelectorAll("br")).toHaveLength(2);
    expect(cell.textContent).toBe("React• Vite• Tailwind");
    expect(container.textContent).not.toContain("<br");
    expect(container.querySelector(".md-table table")).not.toBeNull();
  });
});

