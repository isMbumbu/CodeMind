import type { Connection } from "../hooks/useReadiness";

export function StatusPill({ connection }: { connection: Connection }) {
  const label = {
    checking: "Checking API…",
    ready: "All services up",
    degraded: "Degraded",
    offline: "API offline",
  }[connection.state];
  const detail =
    connection.state === "degraded"
      ? `Unavailable: ${connection.failing.join(", ")}`
      : connection.state === "offline"
        ? "The API did not respond. Is it running on the configured URL?"
        : undefined;
  return (
    <div className={`status status-${connection.state}`} title={detail} role="status">
      <i aria-hidden="true" />
      {label}
      {connection.state === "degraded" && <span className="status-detail">: {connection.failing.join(", ")}</span>}
    </div>
  );
}
