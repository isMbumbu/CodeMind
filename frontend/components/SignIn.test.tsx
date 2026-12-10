import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { canIndex, needsSignIn } from "../hooks/useSession";
import { LOGIN_URL, type Me } from "../lib/api";
import { AccountBox } from "./SignIn";
import { Thread } from "./Thread";

afterEach(cleanup);

const me = (
  over: Partial<Omit<Me, "usage">> & { usage?: Partial<Me["usage"]> },
): Me => ({
  auth_enabled: true,
  user: null,
  can_index: false,
  ...over,
  usage: {
    plan: "anonymous",
    used: 0,
    limit: 2,
    remaining: 2,
    resets_at: null,
    ...over.usage,
  },
});

describe("session helpers", () => {
  it("asks anonymous visitors to sign in only once their free questions are used", () => {
    expect(needsSignIn(me({ usage: { remaining: 1 } }))).toBe(false);
    expect(needsSignIn(me({ usage: { remaining: 0 } }))).toBe(true);
    expect(
      needsSignIn(
        me({
          user: { login: "ada", name: null, avatar_url: null },
          usage: { plan: "user", remaining: 0 },
        }),
      ),
    ).toBe(false);
    expect(needsSignIn(null)).toBe(false);
  });

  it("lets everyone but anonymous visitors index, and defers to the API while unknown", () => {
    expect(canIndex(me({}))).toBe(false);
    expect(canIndex(me({ can_index: true }))).toBe(true);
    expect(canIndex(null)).toBe(true);
  });
});

describe("AccountBox", () => {
  it("shows the free questions left and a GitHub sign-in link", () => {
    render(
      <AccountBox
        me={me({ usage: { remaining: 1 } })}
        onLogout={() => undefined}
      />,
    );
    expect(screen.getByText("1 free question")).toBeTruthy();
    expect(
      screen.getByRole("link", { name: /sign in/i }).getAttribute("href"),
    ).toBe(LOGIN_URL);
  });

  it("shows the signed-in user's daily allowance and signs out", async () => {
    const onLogout = vi.fn();
    const user = me({
      user: { login: "ada", name: "Ada", avatar_url: null },
      can_index: true,
      usage: { plan: "user", used: 3, limit: 30, remaining: 27 },
    });
    render(<AccountBox me={user} onLogout={onLogout} />);
    expect(screen.getByText("ada")).toBeTruthy();
    expect(screen.getByText("27 of 30 questions left today")).toBeTruthy();
    await userEvent.click(screen.getByRole("button", { name: "Sign out" }));
    expect(onLogout).toHaveBeenCalled();
  });

  it("shows the owner as unlimited", () => {
    const owner = me({
      user: { login: "isMbumbu", name: null, avatar_url: null },
      can_index: true,
      is_admin: true,
      usage: { plan: "user", used: 41, limit: null, remaining: null },
    });
    render(<AccountBox me={owner} onLogout={() => undefined} />);
    expect(screen.getByText(/Unlimited questions/)).toBeTruthy();
    expect(screen.getByText("admin")).toBeTruthy();
  });

  it("still offers sign-in in local mode, saying it is not set up", () => {
    render(
      <AccountBox
        me={me({
          auth_enabled: false,
          usage: { plan: "local", limit: null, remaining: null },
        })}
        onLogout={() => undefined}
      />,
    );
    expect(screen.getByText(/sign-in not set up/)).toBeTruthy();
    expect(
      screen.getByRole("link", { name: /Sign in/ }).getAttribute("href"),
    ).toContain("/api/auth/github/login");
  });
});

describe("Thread", () => {
  it("offers sign-in instead of a retry when the free questions are used", () => {
    render(
      <Thread
        messages={[
          {
            id: "e1",
            role: "error",
            text: "You've used your 2 free questions.",
            question: "q",
            at: new Date().toISOString(),
            code: "login_required",
          },
        ]}
        pending={false}
        activeMessageId={null}
        activeCitation={null}
        onCite={() => undefined}
        onShowSources={() => undefined}
        onRetry={() => undefined}
      />,
    );
    expect(
      screen.getByRole("region", { name: "Sign in to keep asking" }),
    ).toBeTruthy();
    expect(screen.queryByRole("button", { name: /retry/i })).toBeNull();
    expect(
      screen.getByRole("link", { name: /sign in with github/i }),
    ).toBeTruthy();
  });
});
