# ADR 0010: A GitHub App for private repositories; private code never reaches a hosted model

- Status: accepted
- Date: 2026-12-10

## Context

Users want to index their private repositories and their organizations' repositories. That code is
often confidential. CodeMind's chat model is a hosted API (Groq), and embeddings can be hosted too.
An organization cannot accept its private code being sent to a third-party AI provider without an
agreement in place. Sign-in ([ADR 0006](0006-identity-and-quotas.md)) requests no scopes, so it
grants no access to code.

## Decision

**A GitHub App, not OAuth scopes.**

- The `repo` OAuth scope grants read and write access to every repository a user can see.
- A GitHub App is installed per account or organization, on the repositories the installer chooses.
  Its tokens expire after an hour.
- CodeMind's App may only read code, metadata and pull requests. Installation tokens are narrowed to
  the same read permissions, so a permission added later (writing PR comments, for example) is never
  used to read code.

**Created from a manifest.** An admin creates the App with one confirmation on GitHub. GitHub
returns its credentials once. The private key, client secret and webhook secret are stored encrypted
(Fernet) under `DATA_ENCRYPTION_KEY`. Nobody copies a private key by hand.

**Tokens are never stored.** Installation tokens are created only when needed and cached in memory
until 5 minutes before they expire. A clone receives the token as an HTTP header through git's
environment configuration (`GIT_CONFIG_COUNT`). It is never on the command line (visible to `ps`),
in the clone URL or in `.git/config`.

**Access is linked to the right person.**

- Installing the App sends the installer through an OAuth authorization as the App.
- CodeMind links installations only if that GitHub account is the one signed in to CodeMind, and
  only the installations GitHub says it can access.
- The user's token is used once and revoked.
- A forged or swapped callback therefore links nothing. **Connect** repeats the check, which links an
  installation an organization admin made and drops access GitHub no longer confirms.
- Private repositories always have an owner, so the existing rule applies: other users and anonymous
  visitors get 404.

**Private code never reaches a hosted model.**

- A model server counts as local by its host name (`LOCAL_MODEL_HOSTS`). The check uses the same
  fallbacks as the model clients, so a blank setting means OpenAI and counts as hosted.
- With a hosted chat model, questions about private repositories are refused (`403
  private_hosted_model`) before any quota is used.
- With a hosted embedding model, private snapshots are served with keyword search only. The question
  is not embedded either, because retrieval on a snapshot without vectors uses keywords.
- Change Risk, Change Impact and the graph never use a model.

## Consequences

- With Groq for chat, private repositories get every feature except AI answers. Pointing
  `CHAT_BASE_URL` at a local model (Ollama) turns answers on, with lower quality on laptop-sized
  models.
- The App is public: anyone can install it on their own account. Installing grants nothing in
  CodeMind by itself, and no webhooks are configured, so strangers' installations send CodeMind
  nothing.
- Changing `DATA_ENCRYPTION_KEY` makes the stored App unreadable, and it must be created again.
- No webhooks yet. Losing access is noticed on the next re-index or analysis, with a clear message.
  Analysing each pull request automatically and posting a comment are the next step. They need write
  permission on pull requests and a public webhook URL.
