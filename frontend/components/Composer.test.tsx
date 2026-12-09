import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { Composer } from "./Composer";

afterEach(cleanup);

function Harness({ onSubmit, pending = false, disabled = false }: { onSubmit: () => void; pending?: boolean; disabled?: boolean }) {
  const [value, setValue] = useState("");
  return (
    <Composer
      value={value}
      onChange={setValue}
      onSubmit={onSubmit}
      pending={pending}
      disabled={disabled}
      placeholder="Ask"
    />
  );
}

describe("Composer", () => {
  it("sends on Enter and inserts a newline on Shift+Enter", async () => {
    const onSubmit = vi.fn();
    render(<Harness onSubmit={onSubmit} />);
    const box = screen.getByLabelText("Question about the repository");
    await userEvent.type(box, "first line{Shift>}{Enter}{/Shift}second");
    expect(onSubmit).not.toHaveBeenCalled();
    expect(box).toHaveProperty("value", "first line\nsecond");
    await userEvent.type(box, "{Enter}");
    expect(onSubmit).toHaveBeenCalledTimes(1);
  });

  it("does not send while an answer is pending, even from the keyboard", async () => {
    // Regression: Enter used to bypass the disabled send button.
    const onSubmit = vi.fn();
    render(<Harness onSubmit={onSubmit} pending />);
    await userEvent.type(screen.getByLabelText("Question about the repository"), "hello{Enter}{Enter}");
    expect(onSubmit).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Send question" })).toHaveProperty("disabled", true);
  });

  it("does not send blank questions", async () => {
    const onSubmit = vi.fn();
    render(<Harness onSubmit={onSubmit} />);
    await userEvent.type(screen.getByLabelText("Question about the repository"), "   {Enter}");
    expect(onSubmit).not.toHaveBeenCalled();
  });
});
