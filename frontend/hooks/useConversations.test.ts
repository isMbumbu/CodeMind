import { act, renderHook } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { api, type ChatResponse } from "../lib/api";
import { useConversations } from "./useConversations";

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((r) => (resolve = r));
  return { promise, resolve };
}

const answer = (text: string): ChatResponse => ({ answer: text, citations: [], commit_sha: "abc" });

describe("useConversations", () => {
  it("delivers a slow answer to the repository it was asked about", async () => {
    // Regression: switching repositories mid-request used to put the answer in the wrong thread.
    const slow = deferred<ChatResponse>();
    vi.spyOn(api, "ask").mockReturnValueOnce(slow.promise);
    const { result } = renderHook(() => useConversations());

    let pending!: Promise<boolean>;
    act(() => {
      pending = result.current.ask("repo-a", "How does login work?");
    });
    // The user switches to repo-b while repo-a's answer is still loading.
    expect(result.current.get("repo-b").messages).toEqual([]);

    await act(async () => {
      slow.resolve(answer("Login is handled by authenticate()."));
      await pending;
    });
    expect(result.current.get("repo-a").messages.map((m) => m.role)).toEqual(["user", "assistant"]);
    expect(result.current.get("repo-b").messages).toEqual([]);
  });

  it("ignores a second question while one is in flight for the same repository", async () => {
    const slow = deferred<ChatResponse>();
    const ask = vi.spyOn(api, "ask").mockReturnValue(slow.promise);
    const { result } = renderHook(() => useConversations());

    let first!: Promise<boolean>;
    let second!: Promise<boolean>;
    act(() => {
      first = result.current.ask("repo-a", "one");
      second = result.current.ask("repo-a", "two");
    });
    await act(async () => {
      slow.resolve(answer("ok"));
      await first;
    });
    expect(await second).toBe(false);
    expect(ask).toHaveBeenCalledTimes(1);
  });

  it("records API failures in the thread instead of losing them", async () => {
    vi.spyOn(api, "ask").mockRejectedValueOnce(new Error("The repository is not ready (status: indexing)."));
    const { result } = renderHook(() => useConversations());
    await act(async () => {
      await result.current.ask("repo-a", "anything?");
    });
    const [question, error] = result.current.get("repo-a").messages;
    expect(question.role).toBe("user");
    expect(error).toMatchObject({ role: "error", text: "The repository is not ready (status: indexing)." });
    expect(result.current.get("repo-a").pending).toBe(false);
  });
});
