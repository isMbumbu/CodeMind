import { act, renderHook } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { api, type ChatResponse, type Me } from "../lib/api";
import { conversationOwner, STORAGE_KEY, storageKey, useConversations } from "./useConversations";

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((r) => (resolve = r));
  return { promise, resolve };
}

beforeEach(() => window.localStorage.clear());

const answer = (text: string): ChatResponse => ({
  answer: text,
  citations: [],
  commit_sha: "abc",
});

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
    expect(error).toMatchObject({
      role: "error",
      text: "The repository is not ready (status: indexing).",
    });
    expect(result.current.get("repo-a").pending).toBe(false);
  });
});

describe("useConversations retry and persistence", () => {
  it("retries a failed question in place", async () => {
    vi.spyOn(api, "ask")
      .mockRejectedValueOnce(new Error("Language model error"))
      .mockResolvedValueOnce(answer("Second time lucky."));
    const { result } = renderHook(() => useConversations());
    await act(async () => {
      await result.current.ask("repo-a", "Why?");
    });
    const failed = result.current.get("repo-a").messages[1];
    expect(failed.role).toBe("error");
    await act(async () => {
      await result.current.retry("repo-a", failed.id);
    });
    const messages = result.current.get("repo-a").messages;
    expect(messages.map((m) => m.role)).toEqual(["user", "assistant"]);
    expect(api.ask).toHaveBeenLastCalledWith("repo-a", "Why?", []);
  });

  it("restores conversations after a reload", async () => {
    window.localStorage.clear();
    vi.spyOn(api, "ask").mockResolvedValueOnce(answer("Persisted."));
    const first = renderHook(() => useConversations());
    await act(async () => {
      await first.result.current.ask("repo-a", "Remember me?");
    });
    first.unmount();
    const second = renderHook(() => useConversations());
    expect(second.result.current.get("repo-a").messages.map((m) => m.text)).toEqual(["Remember me?", "Persisted."]);
  });

  it("keeps the API's error code so the thread can offer sign-in", async () => {
    const { ApiError } = await import("../lib/api");
    vi.spyOn(api, "ask").mockRejectedValueOnce(
      new ApiError("You've used your 2 free questions.", 401, "login_required"),
    );
    const { result } = renderHook(() => useConversations());
    await act(async () => {
      await result.current.ask("repo-a", "Third question?");
    });
    const last = result.current.get("repo-a").messages.at(-1);
    expect(last).toMatchObject({
      role: "error",
      code: "login_required",
      text: "You've used your 2 free questions.",
    });
  });

  it("sends recent answered turns as history, leaving out declined ones", async () => {
    const ask = vi
      .spyOn(api, "ask")
      .mockResolvedValueOnce(answer("Login uses sessions."))
      .mockResolvedValueOnce({
        ...answer("I only answer questions about this repository."),
        scope: "off_topic",
      })
      .mockResolvedValueOnce(answer("Tested in test_auth.py."));
    const { result } = renderHook(() => useConversations());
    await act(async () => {
      await result.current.ask("repo-a", "How does login work?");
    });
    await act(async () => {
      await result.current.ask("repo-a", "Tell me a joke");
    });
    await act(async () => {
      await result.current.ask("repo-a", "and where is it tested?");
    });
    expect(ask.mock.calls[0][2]).toEqual([]);
    expect(ask.mock.calls[2][2]).toEqual([{ question: "How does login work?", answer: "Login uses sessions." }]);
    const declined = result.current.get("repo-a").messages[3];
    expect(declined).toMatchObject({ role: "assistant", offTopic: true });
  });
});

describe("conversations are kept per account", () => {
  it("shows each account only its own conversations in a shared browser", async () => {
    vi.spyOn(api, "ask").mockResolvedValueOnce(answer("Ada's answer."));
    const hook = renderHook(({ owner }) => useConversations(owner), {
      initialProps: { owner: "user:ada" as string | null },
    });
    await act(async () => {
      await hook.result.current.ask("demo", "Ada's private question");
    });
    expect(hook.result.current.get("demo").messages).toHaveLength(2);

    hook.rerender({ owner: "user:bob" }); // ada signs out, bob signs in
    expect(hook.result.current.get("demo").messages).toEqual([]);
    expect(JSON.stringify(window.localStorage.getItem(storageKey("user:bob")) ?? "")).not.toContain("Ada");

    hook.rerender({ owner: "visitor" }); // signed out
    expect(hook.result.current.get("demo").messages).toEqual([]);

    hook.rerender({ owner: "user:ada" }); // ada again: hers are back
    expect(hook.result.current.get("demo").messages.map((m) => m.text)).toEqual([
      "Ada's private question",
      "Ada's answer.",
    ]);
  });

  it("drops an answer that arrives after the account changed", async () => {
    const slow = deferred<ChatResponse>();
    vi.spyOn(api, "ask").mockReturnValueOnce(slow.promise);
    const hook = renderHook(({ owner }) => useConversations(owner), {
      initialProps: { owner: "user:ada" as string | null },
    });
    let pending!: Promise<boolean>;
    act(() => {
      pending = hook.result.current.ask("demo", "Slow question");
    });
    hook.rerender({ owner: "user:bob" });
    await act(async () => {
      slow.resolve(answer("Ada's late answer."));
      await pending;
    });
    expect(hook.result.current.get("demo").messages).toEqual([]);
    expect(window.localStorage.getItem(storageKey("user:bob")) ?? "").not.toContain("late answer");
  });

  it("removes the old store that every account could read, and waits for the session", () => {
    window.localStorage.setItem(STORAGE_KEY, JSON.stringify({ demo: [{ id: "1", role: "user", text: "old" }] }));
    const waiting = renderHook(() => useConversations(null));
    expect(waiting.result.current.get("demo").messages).toEqual([]);
    renderHook(() => useConversations("user:bob"));
    expect(window.localStorage.getItem(STORAGE_KEY)).toBeNull();
  });

  it("names the owner from the session", () => {
    const me = (over: Partial<Me>): Me =>
      ({ auth_enabled: true, user: null, can_index: false, usage: {} as Me["usage"], ...over }) as Me;
    expect(conversationOwner(null)).toBeNull();
    expect(conversationOwner(me({ auth_enabled: false }))).toBe("local");
    expect(conversationOwner(me({}))).toBe("visitor");
    expect(conversationOwner(me({ user: { login: "IamAmbuka", name: null, avatar_url: null } }))).toBe(
      "user:iamambuka",
    );
  });
});
