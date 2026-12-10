import { describe, expect, it } from "vitest";
import type { Repository } from "./api";
import { canAsk, searchMode, shortAge } from "./format";

const repo = (over: Partial<Repository>): Repository => ({
  id: "r",
  full_name: "a/b",
  name: "b",
  source_url: "https://github.com/a/b",
  status: "indexing",
  commit_sha: null,
  file_count: 0,
  chunk_count: 0,
  created_at: "2026-12-10T00:00:00Z",
  indexed_at: null,
  latest_job: null,
  ...over,
});

describe("searchMode / canAsk", () => {
  it("allows questions while a first index is still embedding", () => {
    const r = repo({ status: "indexing", active_snapshot_id: "s", search_mode: "keyword" });
    expect(searchMode(r)).toBe("keyword");
    expect(canAsk(r)).toBe(true);
  });

  it("blocks questions until a snapshot is served", () => {
    expect(canAsk(repo({ search_mode: "none" }))).toBe(false);
    expect(canAsk(null)).toBe(false);
  });

  it("treats a served snapshot from an older API as semantic", () => {
    expect(searchMode(repo({ status: "ready", active_snapshot_id: "s" }))).toBe("semantic");
    expect(searchMode(repo({ status: "pending" }))).toBe("none");
  });
});

describe("shortAge", () => {
  it("abbreviates ages for dense lists", () => {
    const now = new Date("2026-12-10T12:00:00Z");
    expect(shortAge("2026-12-10T11:59:40Z", now)).toBe("now");
    expect(shortAge("2026-12-10T11:55:00Z", now)).toBe("5m");
    expect(shortAge("2026-12-10T09:00:00Z", now)).toBe("3h");
    expect(shortAge("2026-12-08T12:00:00Z", now)).toBe("2d");
  });
});

