import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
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
    expect(screen.queryByRole("button")).toBeNull();
    expect(container.querySelector("pre")?.textContent).toContain("[src/app/auth.py:8-12]");
  });
});
