import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { InvestigateBox } from "./InvestigateBox";

afterEach(cleanup);

const setup = (onSubmit = vi.fn(async () => null as string | null), ready = true) => {
  render(<InvestigateBox repoName="acme/shop" commitSha="abcdef1234" ready={ready} onSubmit={onSubmit} />);
  return { onSubmit, input: screen.getByLabelText("What are you trying to understand or change?") };
};

describe("InvestigateBox", () => {
  it("sends what the developer typed, with the repository context shown", async () => {
    const { onSubmit, input } = setup();
    expect(screen.getByText("acme/shop")).toBeTruthy();
    expect(screen.getByText("abcdef1")).toBeTruthy();
    await userEvent.type(input, "How does checkout work?{Enter}");
    expect(onSubmit).toHaveBeenCalledWith("How does checkout work?", "auto");
    expect((input as HTMLTextAreaElement).value).toBe("");
  });

  it("uses the chosen shortcut, and choosing it again returns to automatic", async () => {
    const { onSubmit, input } = setup();
    const review = screen.getByRole("button", { name: "Review a pull request" });
    await userEvent.click(review);
    expect(review.getAttribute("aria-pressed")).toBe("true");
    expect(input.getAttribute("placeholder")).toMatch(/pull request link/);
    await userEvent.type(input, "#42{Enter}");
    expect(onSubmit).toHaveBeenLastCalledWith("#42", "change");
    await userEvent.click(review);
    expect(review.getAttribute("aria-pressed")).toBe("false");
  });

  it("keeps the text and explains when nothing could be started", async () => {
    const { input } = setup(vi.fn(async () => "That link is to other/repo; this repository is acme/shop."));
    await userEvent.type(input, "https://github.com/other/repo/pull/1{Enter}");
    expect(screen.getByRole("alert").textContent).toContain("other/repo");
    expect((input as HTMLTextAreaElement).value).toContain("other/repo");
  });

  it("is disabled until the repository is indexed", () => {
    const { input } = setup(undefined, false);
    expect((input as HTMLTextAreaElement).disabled).toBe(true);
    expect(screen.getByText("Waiting for the index")).toBeTruthy();
  });
});
