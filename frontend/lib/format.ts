import type { Job, Repository } from "./api";
import { isActive } from "./api";

export function jobLabel(job: Job): string {
  switch (job.status) {
    case "queued":
      return "Queued";
    case "cloning":
      return "Cloning repository";
    case "parsing":
      return "Reading and chunking files";
    case "embedding":
      return `Embedding ${job.chunks_embedded.toLocaleString()} / ${job.chunks_total.toLocaleString()} chunks`;
    case "succeeded":
      return "Indexed";
    case "failed":
      return "Indexing failed";
  }
}

/** Progress 0–100. Before embedding starts the total is unknown, so show a small sliver. */
export function jobProgress(job: Job): number {
  if (job.status === "succeeded") return 100;
  if (!job.chunks_total) return 4;
  return Math.max(4, Math.round((100 * job.chunks_embedded) / job.chunks_total));
}

export type DisplayState = "ready" | "indexing" | "failed" | "pending";

export function displayState(repo: Repository): DisplayState {
  if (isActive(repo.latest_job)) return "indexing";
  return repo.status === "indexing" ? "indexing" : repo.status;
}

export function relativeTime(iso: string | null, now: Date = new Date()): string {
  if (!iso) return "never";
  const seconds = Math.round((now.getTime() - new Date(iso).getTime()) / 1000);
  if (seconds < 60) return "just now";
  const units: [number, Intl.RelativeTimeFormatUnit][] = [
    [60, "minute"],
    [3600, "hour"],
    [86400, "day"],
  ];
  const rtf = new Intl.RelativeTimeFormat("en", { numeric: "auto" });
  let chosen: [number, Intl.RelativeTimeFormatUnit] = units[0];
  for (const unit of units) if (seconds >= unit[0]) chosen = unit;
  return rtf.format(-Math.floor(seconds / chosen[0]), chosen[1]);
}
