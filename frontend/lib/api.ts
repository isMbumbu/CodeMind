export const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

export type JobStatus = "queued" | "cloning" | "parsing" | "embedding" | "succeeded" | "failed";
export type RepoStatus = "pending" | "indexing" | "ready" | "failed";
export type SearchMode = "none" | "keyword" | "semantic";
export type RetrievalMethod = "hybrid" | "semantic" | "keyword";

export interface Job {
  id: string;
  repository_id: string;
  status: JobStatus;
  files_indexed: number;
  chunks_total: number;
  chunks_embedded: number;
  /** Incremental indexing: files unchanged since the previous snapshot, and vectors reused. */
  files_reused?: number;
  chunks_reused?: number;
  snapshot_id?: string | null;
  error: string | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
}

export interface Repository {
  id: string;
  full_name: string;
  name: string;
  source_url: string;
  status: RepoStatus;
  commit_sha: string | null;
  file_count: number;
  chunk_count: number;
  created_at: string;
  indexed_at: string | null;
  /** The snapshot being served; null until a snapshot's files are saved. */
  active_snapshot_id?: string | null;
  /** How questions are answered now: keyword search while vectors are still being built. */
  search_mode?: SearchMode;
  /** Readable by everyone; only admins can re-index or delete it. */
  is_demo?: boolean;
  /** Whether the viewer may re-index and delete it. */
  can_manage?: boolean;
  /** Read through the GitHub App; its code is never sent to a hosted model. */
  private?: boolean;
  /** False for private code when the chat model is hosted: questions are refused. */
  answers_available?: boolean;
  latest_job: Job | null;
}

/** A GitHub account or organization the GitHub App is installed on, linked to the viewer. */
export interface AppInstallation {
  id: number;
  account_login: string;
  account_type: "User" | "Organization" | string;
  manage_url: string;
}

export interface GitHubAppStatus {
  enabled: boolean;
  configured: boolean;
  can_register: boolean;
  app_slug: string | null;
  install_url: string | null;
  installations: AppInstallation[];
  /** Questions about private code are answered (only by a local model). */
  private_chat: boolean;
  /** Private code is embedded for semantic search (only by a local model). */
  private_semantic: boolean;
}

export interface RepositoryChoice {
  installation_id: number;
  account_login: string;
  full_name: string;
  private: boolean;
  added: boolean;
}

/** One indexed commit of a repository. */
export interface Snapshot {
  id: string;
  commit_sha: string;
  status: "building" | "ready";
  file_count: number;
  chunk_count: number;
  created_at: string;
  indexed_at: string | null;
  /** When every chunk had a vector; null while the snapshot is keyword-only. */
  embedded_at?: string | null;
  active: boolean;
}

export interface Citation {
  path: string;
  start_line: number;
  end_line: number;
  /** Cosine similarity for semantic matches; null for keyword matches. */
  score: number | null;
  /** Question terms a keyword match contains. */
  matched_terms?: string[];
  snippet: string;
  url: string | null;
}

export interface ChatResponse {
  answer: string;
  citations: Citation[];
  commit_sha: string | null;
  retrieval?: RetrievalMethod;
  /** Why keyword search was used when semantic search was expected. */
  retrieval_note?: string | null;
  /** off_topic: declined because the message was not about this repository. */
  scope?: "repository" | "off_topic";
}

/** An earlier exchange, sent back so follow-up questions have context. */
export interface ChatTurn {
  question: string;
  answer: string;
}

/** An indexed file, without its content. */
export interface SourceFile {
  path: string;
  language: string;
  size_bytes: number;
  line_count: number;
}

export interface SourceFileContent extends SourceFile {
  content: string;
  url: string | null;
}

/** Non-secret runtime configuration reported by the API. */
export interface Meta {
  embedding_model: string;
  embedding_dimensions: number;
  chat_model: string;
  retrieval_top_k: number;
  min_relevance_score: number;
  chunk_lines: number;
  chunk_overlap: number;
  chunk_max_tokens: number;
}

export interface Readiness {
  status: "ready" | "degraded";
  checks: Record<string, boolean>;
}

export type Plan = "local" | "anonymous" | "user";

/** Who is using the app, and how many questions they have left. */
export interface Me {
  auth_enabled: boolean;
  user: {
    login: string;
    name: string | null;
    avatar_url: string | null;
  } | null;
  usage: {
    plan: Plan;
    used: number;
    limit: number | null;
    remaining: number | null;
    resets_at: string | null;
  };
  can_index: boolean;
  /** The owner (ADMIN_GITHUB_LOGINS): unlimited questions, manages demo repositories. */
  is_admin?: boolean;
}

/** Machine-readable reasons the API refuses a request, so the UI can respond to each. */
export type ErrorCode =
  "login_required" | "daily_limit" | "rate_limited" | "busy" | "repository_limit" | "private_hosted_model";

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
    readonly code?: ErrorCode,
  ) {
    super(message);
  }
}

// ─── Code intelligence (static analysis of the indexed snapshot) ───

export type Confidence = "confirmed" | "inferred";

/** A file, definition, route, external package or environment variable in the code graph. */
export interface CodeNode {
  key: string;
  type: "file" | "symbol" | "route" | "external" | "env";
  name: string;
  kind: string | null;
  path: string | null;
  line: number | null;
  end_line: number | null;
  signature: string | null;
  test: boolean;
}

/** Where a relationship was found: the file and line, and what kind of link it is. */
export interface Evidence {
  path: string;
  line: number;
  kind: string;
  detail: string | null;
}

export interface ImpactNode {
  node: CodeNode;
  depth: number;
  confidence: Confidence;
  via: string;
  evidence: Evidence;
}

export interface CoveringTest {
  test_file: string;
  covers: CodeNode;
  direct: boolean;
  evidence: Evidence;
  confidence: Confidence;
}

export interface Impact {
  target: CodeNode;
  contains: number;
  dependents: ImpactNode[];
  routes: ImpactNode[];
  frontend_callers: ImpactNode[];
  tests: CoveringTest[];
  untested_dependents: CodeNode[];
  side_effects: { node: CodeNode; evidence: Evidence }[];
  entry_points: string[];
  truncated: boolean;
  commit_sha: string | null;
}

export interface TraceNode {
  node: CodeNode;
  confidence: Confidence;
  evidence: Evidence | null;
  repeated: boolean;
  children: TraceNode[];
}

export interface Trace {
  root: TraceNode;
  truncated: boolean;
  commit_sha: string | null;
}

export type FindingKind = "cycle" | "unused" | "untested" | "unmatched_request" | "parse_error";

export interface Finding {
  kind: FindingKind;
  confidence: Confidence;
  message: string;
  nodes: CodeNode[];
  path: string | null;
  line: number | null;
}

export interface CodeRoute {
  key: string;
  method: string;
  path: string;
  file: string;
  line: number;
  handler: CodeNode | null;
  callers: number;
  tested: boolean;
}

export interface GraphSummary {
  analyzer_version: string;
  commit_sha: string | null;
  files_analyzed: number;
  files_total: number;
  symbols: number;
  edges: Record<string, number>;
  inferred_edges: number;
  routes: CodeRoute[];
  entry_points: CodeNode[];
  findings: Finding[];
  external_services: string[];
  env_vars: string[];
  imports: [string, string][];
  /** Definitions of each kind, largest first. */
  symbol_kinds?: Record<string, number>;
}

export type RiskLevel = "high" | "medium" | "low";

/** What to analyse: a pull request of the repository, or two commits, branches or tags. */
export type ChangeTarget = { pull_request: number } | { base: string; head: string };

export interface ChangedFile {
  path: string;
  status: "added" | "modified" | "removed" | "renamed";
  previous_path: string | null;
  additions: number;
  deletions: number;
  /** Definitions were extracted (a language CodeMind analyses). */
  analysed: boolean;
  test: boolean;
}

export interface ChangedSymbol {
  /** At head; at base for removed definitions. */
  node: CodeNode;
  change: "added" | "modified" | "removed";
  lines_changed: number;
  signature_before: string | null;
  signature_after: string | null;
  signature_changed: boolean;
  dependents: number;
  direct_dependents: ImpactNode[];
  routes: string[];
  tests: CoveringTest[];
  /** Some test reaches it: directly, or through callers, routes or imports. */
  covered: boolean;
  /** Direct dependents in files the change does not touch (removed or re-signed definitions). */
  stale_callers: ImpactNode[];
}

export interface RouteChange {
  key: string;
  method: string;
  path: string;
  file: string;
  line: number;
  change: "added" | "removed" | "handler_changed" | "reaches_changed";
  via: string | null;
  callers: ImpactNode[];
}

export interface Risk {
  level: RiskLevel;
  kind: string;
  message: string;
  nodes: CodeNode[];
  evidence: Evidence[];
}

/** A pull request or commit range analysed against the indexed snapshot. */
export interface ChangeReport {
  kind: "pull_request" | "compare";
  number: number | null;
  title: string | null;
  url: string;
  /** The merge base the diff is relative to. */
  base_sha: string;
  head_sha: string;
  /** The indexed commit that files outside the change are read at. */
  indexed_sha: string | null;
  /** The highest risk found; null when no rule matched. */
  level: RiskLevel | null;
  additions: number;
  deletions: number;
  files: ChangedFile[];
  symbols: ChangedSymbol[];
  module_changes: Record<string, number>;
  routes: RouteChange[];
  frontend_callers: ImpactNode[];
  dependents: ImpactNode[];
  tests_changed: string[];
  /** Keys of changed code no test reaches (not tests, types or migrations). */
  untested: string[];
  new_env: { name: string; evidence: Evidence }[];
  risks: Risk[];
  notes: string[];
  /** What a reviewer needs first; absent from servers before it existed. */
  review?: ChangeReview | null;
  markdown: string;
}

export interface ImportSite {
  path: string;
  line: number;
  specifier: string;
}

export interface FileMove {
  old_path: string;
  /** null: deleted. */
  new_path: string | null;
  /** Code CodeMind analyses; otherwise a stylesheet, image or data file. */
  analysed: boolean;
  still_importing: ImportSite[];
  updated: ImportSite[];
}

export interface ChangeReview {
  headline: string;
  reasons: string[];
  /** Checks that ran and found nothing wrong. */
  confirmed: string[];
  checklist: { text: string; evidence: Evidence | null }[];
  moves: FileMove[];
  freshness: {
    state: string | null;
    created_at: string | null;
    age_days: number | null;
    base_ref: string | null;
    commits_behind: number | null;
    stale: boolean;
  };
  /** Test files in the repository at the indexed commit. */
  test_files: number;
  /** Dependent keys that are the application's shell (entry files): hidden by default. */
  app_shell: string[];
}

export const LOGIN_URL = `${API_URL}/api/auth/github/login`;
/** Browser round trips to GitHub (full-page navigations, not fetches). */
export const GITHUB_APP_REGISTER_URL = `${API_URL}/api/github-app/register`;
export const GITHUB_APP_CONNECT_URL = `${API_URL}/api/github-app/connect`;

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API_URL}${path}`, {
    ...init,
    // The session and visitor cookies identify the user to the API (a different origin).
    credentials: "include",
    headers: { "Content-Type": "application/json", ...init?.headers },
  });
  const body: unknown = response.status === 204 ? null : await response.json().catch(() => null);
  if (!response.ok) {
    const detail = (body as { detail?: unknown } | null)?.detail;
    if (detail && typeof detail === "object" && "message" in detail) {
      const { message, code } = detail as { message: string; code?: ErrorCode };
      throw new ApiError(message, response.status, code);
    }
    throw new ApiError(typeof detail === "string" ? detail : `Request failed (${response.status})`, response.status);
  }
  return body as T;
}

export const api = {
  me: () => request<Me>("/api/auth/me"),
  logout: () => request<null>("/api/auth/logout", { method: "POST" }),
  listRepositories: () => request<Repository[]>("/api/repositories"),
  indexRepository: (url: string) =>
    request<{ repository: Repository; job: Job }>("/api/repositories", {
      method: "POST",
      body: JSON.stringify({ url }),
    }),
  githubAppStatus: () => request<GitHubAppStatus>("/api/github-app/status"),
  githubAppRepositories: () =>
    request<{ repositories: RepositoryChoice[]; problems: string[] }>("/api/github-app/repositories"),
  addPrivateRepository: (installationId: number, fullName: string) =>
    request<{ repository: Repository; job: Job }>("/api/github-app/repositories", {
      method: "POST",
      body: JSON.stringify({ installation_id: installationId, full_name: fullName }),
    }),
  reindex: (id: string) =>
    request<{ repository: Repository; job: Job }>(`/api/repositories/${id}/reindex`, { method: "POST" }),
  deleteRepository: (id: string) => request<null>(`/api/repositories/${id}`, { method: "DELETE" }),
  getJob: (id: string) => request<Job>(`/api/jobs/${id}`),
  meta: () => request<Meta>("/api/meta"),
  listSnapshots: (id: string) => request<Snapshot[]>(`/api/repositories/${id}/snapshots`),
  listFiles: (id: string) => request<SourceFile[]>(`/api/repositories/${id}/files`),
  getFile: (id: string, path: string) =>
    request<SourceFileContent>(`/api/repositories/${id}/file?path=${encodeURIComponent(path)}`),
  ask: (repositoryId: string, question: string, history: ChatTurn[] = []) =>
    request<ChatResponse>("/api/chat", {
      method: "POST",
      body: JSON.stringify({ repository_id: repositoryId, question, history }),
    }),
  graph: (id: string) => request<GraphSummary>(`/api/repositories/${id}/graph`),
  searchCode: (id: string, q: string) =>
    request<CodeNode[]>(`/api/repositories/${id}/graph/search?q=${encodeURIComponent(q)}`),
  impact: (id: string, target: string) =>
    request<Impact>(`/api/repositories/${id}/impact?target=${encodeURIComponent(target)}`),
  analyzeChange: (id: string, target: ChangeTarget) =>
    request<ChangeReport>(`/api/repositories/${id}/changes`, {
      method: "POST",
      body: JSON.stringify(target),
    }),
  trace: (id: string, start: string) =>
    request<Trace>(`/api/repositories/${id}/trace?start=${encodeURIComponent(start)}`),
  // Readiness answers 503 with a body when degraded, so read it directly.
  readiness: async (): Promise<Readiness> => (await fetch(`${API_URL}/health/ready`)).json() as Promise<Readiness>,
};

export function isActive(job: Job | null | undefined): boolean {
  return !!job && job.status !== "succeeded" && job.status !== "failed";
}
