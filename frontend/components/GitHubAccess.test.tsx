import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import {
  api,
  GITHUB_APP_CONNECT_URL,
  GITHUB_APP_REGISTER_URL,
  type GitHubAppStatus,
  type Repository,
} from "../lib/api";
import { GitHubAccess } from "./GitHubAccess";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const status = (over: Partial<GitHubAppStatus> = {}): GitHubAppStatus => ({
  enabled: true,
  configured: true,
  can_register: false,
  app_slug: "codemind-me",
  install_url: "https://github.com/apps/codemind-me/installations/new",
  installations: [],
  private_chat: false,
  private_semantic: false,
  ...over,
});

describe("GitHubAccess", () => {
  it("asks visitors to sign in and calls nothing", () => {
    const spy = vi.spyOn(api, "githubAppStatus");
    render(<GitHubAccess signedIn={false} onAdded={() => {}} />);
    expect(screen.getByText(/Sign in with GitHub to add private repositories/)).toBeTruthy();
    expect(spy).not.toHaveBeenCalled();
  });

  it("lets an admin create the App when none is registered", async () => {
    vi.spyOn(api, "githubAppStatus").mockResolvedValue(status({ configured: false, can_register: true }));
    render(<GitHubAccess signedIn onAdded={() => {}} />);
    const link = await screen.findByRole("link", { name: /Create the GitHub App/ });
    expect(link.getAttribute("href")).toBe(GITHUB_APP_REGISTER_URL);
  });

  it("offers to install or connect, and states the privacy rule", async () => {
    vi.spyOn(api, "githubAppStatus").mockResolvedValue(status());
    render(<GitHubAccess signedIn onAdded={() => {}} />);
    expect((await screen.findByRole("link", { name: /Install on GitHub/ })).getAttribute("href")).toContain(
      "/installations/new",
    );
    expect(screen.getByRole("link", { name: /Already installed/ }).getAttribute("href")).toBe(GITHUB_APP_CONNECT_URL);
    expect(screen.getByText(/never sent to a hosted AI model/)).toBeTruthy();
    expect(screen.getByText(/AI questions are off for private repositories/)).toBeTruthy();
  });

  it("lists repositories, filters them and adds one", async () => {
    vi.spyOn(api, "githubAppStatus").mockResolvedValue(
      status({
        installations: [{ id: 101, account_login: "me", account_type: "User", manage_url: "https://github.com/x" }],
      }),
    );
    vi.spyOn(api, "githubAppRepositories").mockResolvedValue({
      repositories: [
        { installation_id: 101, account_login: "me", full_name: "me/photos", private: true, added: false },
        { installation_id: 101, account_login: "me", full_name: "me/site", private: false, added: true },
      ],
      problems: [],
    });
    const added = vi
      .spyOn(api, "addPrivateRepository")
      .mockResolvedValue({ repository: { id: "r1" } as Repository, job: {} as never });
    const onAdded = vi.fn();
    render(<GitHubAccess signedIn onAdded={onAdded} />);

    expect(await screen.findByText("me/photos")).toBeTruthy();
    expect(screen.getAllByText("private")).toHaveLength(1);
    expect(screen.getByRole("button", { name: "Re-index" })).toBeTruthy(); // already added

    await userEvent.type(screen.getByLabelText("Filter repositories"), "photo");
    expect(screen.queryByText("me/site")).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Add" }));

    await waitFor(() => expect(onAdded).toHaveBeenCalledWith({ id: "r1" }));
    expect(added).toHaveBeenCalledWith(101, "me/photos");
  });
});
