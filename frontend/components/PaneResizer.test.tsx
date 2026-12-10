import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { clampWidth, PaneResizer } from "./PaneResizer";

const limits = { min: 200, max: 440, initial: 248 };

afterEach(cleanup);

describe("clampWidth", () => {
  it("keeps a pane between its limits", () => {
    expect(clampWidth(100, limits)).toBe(200);
    expect(clampWidth(900, limits)).toBe(440);
    expect(clampWidth(300.4, limits)).toBe(300);
  });

  it("never squeezes the centre column below its minimum", () => {
    // 1000px window, 480px centre and a 380px panel leave 140px: the pane stays at its minimum.
    expect(clampWidth(400, limits, 1000 - 380, 480)).toBe(200);
    expect(clampWidth(400, limits, 1440 - 380, 480)).toBe(400);
  });
});

describe("PaneResizer", () => {
  const setup = (side: "left" | "right") => {
    const onChange = vi.fn();
    render(
      <PaneResizer
        side={side}
        label="Resize"
        width={248}
        limits={limits}
        reserved={() => 0}
        onChange={onChange}
      />,
    );
    return {
      onChange,
      handle: screen.getByRole("separator", { name: "Resize" }),
    };
  };

  it("is an accessible vertical separator", () => {
    const { handle } = setup("left");
    expect(handle.getAttribute("aria-orientation")).toBe("vertical");
    expect(handle.getAttribute("aria-valuenow")).toBe("248");
  });

  it("resizes with the keyboard, growing towards the centre", () => {
    const left = setup("left");
    fireEvent.keyDown(left.handle, { key: "ArrowRight" });
    expect(left.onChange).toHaveBeenLastCalledWith(264);
    fireEvent.keyDown(left.handle, { key: "Home" });
    expect(left.onChange).toHaveBeenLastCalledWith(200);
  });

  it("grows a right-hand pane with the left arrow, and resets on double-click", () => {
    const right = setup("right");
    fireEvent.keyDown(right.handle, { key: "ArrowLeft", shiftKey: true });
    expect(right.onChange).toHaveBeenLastCalledWith(312);
    fireEvent.doubleClick(right.handle);
    expect(right.onChange).toHaveBeenLastCalledWith(248);
  });
});
