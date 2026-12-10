"use client";

import { useMemo, type RefObject } from "react";
import type { Conversation } from "../hooks/useConversations";
import type { FilesState } from "../hooks/useRepoFiles";
import { exampleQuestions, type QuestionGroup } from "../lib/analysis";
import { isActive, type Repository } from "../lib/api";
import { displayState, jobLabel, jobProgress, searchMode } from "../lib/format";
import { Composer } from "./Composer";
import { SignInCard } from "./SignIn";
import { needsSignIn, useMe } from "../hooks/useSession";
import { Icon } from "./Icon";
import { Thread } from "./Thread";
import { Kbd } from "./ui";

interface Props {
  repo: Repository;
  files: FilesState;
  conversation: Conversation;
  draft: string;
  onDraft: (value: string) => void;
  composerRef: RefObject<HTMLTextAreaElement | null>;
  onSend: (question: string) => void;
  onClear: () => void;
  onOpenOverview: () => void;
  activeMessageId: string | null;
  activeCitation: number | null;
  onCite: (messageId: string, index: number) => void;
  onShowSources: (messageId: string) => void;
  onRetry: (errorId: string) => void;
}

const GROUP_HINT: Record<QuestionGroup, string> = {
  Understand: "How it works",
  Assess: "Quality and risk",
  Change: "Before you edit",
};

/** The questions offered in the empty workspace, in display order (keys 1–6 ask them). */
export function useExampleQuestions(files: FilesState) {
  return useMemo(() => exampleQuestions(files.status === "loaded" ? files.files : []), [files]);
}

function SearchStatus({ repo }: { repo: Repository }) {
  const mode = searchMode(repo);
  const job = repo.latest_job;
  if (mode === "none") {
    const failed = displayState(repo) === "failed";
    return (
      <div className={`notice ${failed ? "notice-err" : ""}`} role="status">
        <Icon name={failed ? "alert" : "history"} size={15} />
        <div>
          <strong>{failed ? "Indexing failed before any file was read" : "Reading the repository"}</strong>
          <p>
            {failed
              ? (job?.error ?? "Open the overview to re-index.")
              : `${job ? jobLabel(job) : "Waiting to start"}. Questions open as soon as the files are read, usually within seconds.`}
          </p>
        </div>
      </div>
    );
  }
  if (mode === "keyword") {
    const embedding = isActive(job);
    return (
      <div className="notice notice-warn" role="status">
        <Icon name="search" size={15} />
        <div>
          <strong>
            {embedding && job ? `Semantic search is being built: ${jobProgress(job)}%` : "Semantic search is not available for this commit"}
          </strong>
          <p>
            Until it is, answers use keyword search, which can miss code that uses different words from the question.
            {!embedding && job?.error ? ` Embedding stopped: ${job.error} Re-index from the overview to finish it.` : ""}
          </p>
        </div>
      </div>
    );
  }
  return null;
}

/** The AI workspace: an orienting empty state, then the conversation and the composer. */
export function WorkspaceView(props: Props) {
  const { repo, files, conversation, draft, composerRef } = props;
  const me = useMe();
  const mode = searchMode(repo);
  const locked = needsSignIn(me);
  // Private code is never sent to a hosted model: the API refuses, so don't offer the box.
  const privateOff = repo.answers_available === false;
  const askable = mode !== "none" && !locked && !privateOff;
  const usage = me?.usage;
  const examples = useExampleQuestions(files);
  const groups = (["Understand", "Assess", "Change"] as const).map((g) => ({
    group: g,
    items: examples.map((q, i) => ({ ...q, key: i + 1 })).filter((q) => q.group === g),
  }));
  const lines = files.status === "loaded" ? files.files.reduce((sum, f) => sum + f.line_count, 0) : null;
  const empty = conversation.messages.length === 0 && !conversation.pending;
  const commit = repo.commit_sha?.slice(0, 7);

  return (
    <section className="view workspace" aria-label={`Conversation about ${repo.full_name}`}>
      <div className="workspace-scroll">
        {empty ? (
          <div className="ws-empty">
            <header className="ws-hero">
              <h2>Ask about {repo.name}</h2>
              <p>
                Answers cite the exact files and lines they rely on
                {commit && (
                  <>
                    {" "}
                    at commit <code className="mono">{commit}</code>
                  </>
                )}
                , and say plainly when the code retrieved does not answer the question.
              </p>
              {askable && (
                <p className="ws-facts">
                  {repo.file_count.toLocaleString()} files
                  {lines !== null && <> · {lines.toLocaleString()} lines</>} · {repo.chunk_count.toLocaleString()} searchable
                  excerpts
                </p>
              )}
            </header>

            <SearchStatus repo={repo} />

            {locked && (
              <SignInCard
                title="Sign in to keep asking"
                message={`You've used your ${usage?.limit === 1 ? "free question" : `${usage?.limit ?? ""} free questions`}. Sign in with GitHub to keep asking and to index your own repositories.`.replace("  ", " ")}
              />
            )}
            {!locked && usage?.plan === "anonymous" && usage.remaining !== null && (
              <p className="ws-allowance">
                {usage.remaining} free question{usage.remaining === 1 ? "" : "s"} left without signing in.
              </p>
            )}

            {askable && (
              <div className="ws-examples" aria-label="Example questions">
                {groups
                  .filter((g) => g.items.length)
                  .map(({ group, items }) => (
                    <div key={group} className="ws-group">
                      <h3>
                        {group} <span>{GROUP_HINT[group]}</span>
                      </h3>
                      {items.map((q) => (
                        <button type="button" key={q.text} className="ws-example" onClick={() => props.onSend(q.text)}>
                          <span>{q.text}</span>
                          <Kbd>{q.key}</Kbd>
                          <Icon name="arrowRight" size={13} className="ws-example-go" />
                        </button>
                      ))}
                    </div>
                  ))}
              </div>
            )}

            {mode === "none" && (
              <button type="button" className="btn" onClick={props.onOpenOverview}>
                <Icon name="overview" size={14} /> View indexing progress
              </button>
            )}

            <p className="session-hint">
              <Kbd>/</Kbd> ask · <Kbd>1</Kbd>–<Kbd>{examples.length}</Kbd> example · <Kbd>⌘K</Kbd> commands · <Kbd>⌘.</Kbd>{" "}
              sources panel
            </p>
          </div>
        ) : (
          <Thread
            messages={conversation.messages}
            pending={conversation.pending}
            activeMessageId={props.activeMessageId}
            activeCitation={props.activeCitation}
            onCite={props.onCite}
            onShowSources={props.onShowSources}
            onRetry={props.onRetry}
          />
        )}
      </div>
      <div className="composer-wrap">
        {!empty && mode === "keyword" && (
          <p className="composer-note">
            <Icon name="search" size={12} /> Keyword search until semantic search is ready
          </p>
        )}
        {privateOff && (
          <p className="composer-note">
            <Icon name="lock" size={12} /> Private code is never sent to a hosted AI model, so questions are off for
            this repository. Change Risk, Change Impact and Architecture work in full.
          </p>
        )}
        {!empty && locked && (
          <p className="composer-note">{"You've used your free questions. Sign in with GitHub to keep asking."}</p>
        )}
        <Composer
          inputRef={composerRef}
          value={draft}
          onChange={props.onDraft}
          onSubmit={() => props.onSend(draft)}
          disabled={!askable}
          pending={conversation.pending}
          placeholder={
            locked
              ? "Sign in with GitHub to keep asking"
              : privateOff
                ? "Questions are off for private code (hosted AI model)"
                : askable
                ? `Ask about ${repo.full_name}…`
                : "Available as soon as the files are read"
          }
          context={askable && commit ? `${repo.full_name} @ ${commit}` : undefined}
        />
        {conversation.messages.length > 0 && (
          <button type="button" className="link-btn" onClick={props.onClear}>
            Clear conversation
          </button>
        )}
      </div>
    </section>
  );
}
