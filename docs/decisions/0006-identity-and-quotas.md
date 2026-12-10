# ADR 0006: GitHub sign-in, per-user repositories and question quotas

Status: accepted (2026-12-10)

## Context

CodeMind is about to have users other than its author. Its model providers are free tiers with
shared limits:

- Groq allows about 1,000 chat requests a day across every user.
- Gemini allows 30,000 embedding tokens a minute.

The product decision, made by the owner:

- an anonymous visitor can ask **1 free question** on demo repositories, then must sign in (2 until 2026-12-11);
- signed-in users have a **daily cap** (4 questions by default; 30 until 2026-12-11);
- anonymous visitors **cannot index**, because indexing is the expensive operation;
- **each user has their own repositories**. Indexes are not shared between users, even for the
  same public repository. This was chosen over the alternative of sharing one index per public
  commit: isolation is simpler to reason about and to delete, at the cost of duplicate indexing.

## Decision

### Identity

- **GitHub OAuth, web flow, with no scopes.** The access token can read only the public profile.
  It is used once to identify the user and is never stored. Repository access for private code
  will come from the GitHub App (next stage), not from sign-in.
- **A `state` value guards against login CSRF.** It is a random value, kept in an HttpOnly cookie
  and compared in constant time on the callback.
- **Sessions are kept on the server.** The `cm_session` cookie holds a random token, and the
  database stores only its SHA-256. A database leak therefore exposes no live sessions, and
  logging out (deleting the row) revokes the session immediately.
- **Cookies** are HttpOnly and SameSite=Lax, and Secure when `COOKIE_SECURE=true`. The API's
  POST endpoints accept JSON only, and Lax cookies are not sent on cross-site sub-requests, so
  cross-site form posts cannot act as the user.

### Ownership

- **Owners.** `repositories.owner_id` names the owner. A repository with no owner is a **demo**:
  readable by everyone, and re-indexed or deleted only by `ADMIN_GITHUB_LOGINS`. Repositories
  that existed before this change became demos.
- **Access checks** run on every route that takes a repository or job id: details, files,
  snapshots, chat and jobs. Someone else's repository returns **404, not 403**, so its existence
  is not revealed.
- **Names are unique per owner** (`owner_id`, `full_name`). PostgreSQL does not treat NULL owners
  as equal, so the API keeps demo names unique.

### Quotas

- **Every count lives in `question_usage`.** Limits are enforced on the server only; the
  frontend only displays them.
  - **Anonymous:** counted per visitor (an HttpOnly `cm_visitor` cookie), 2 in total. A per-IP
    daily backstop (default 10) stops clearing cookies from giving unlimited questions. IP
    addresses are stored only as an HMAC keyed with `SESSION_SECRET`.
  - **Signed in:** a rolling 24-hour window. The user's row is locked (`SELECT … FOR UPDATE`)
    while checking, so concurrent requests at the limit cannot both pass.
- **The owner is unlimited.** Signed-in users listed in `ADMIN_GITHUB_LOGINS` have no daily
  cap. Their questions are still recorded, never refused.
- **Reserve, then refund.** A question is counted before the model is called, and the count is
  removed if answering fails. A provider outage therefore never uses up someone's free
  questions.
- **Responses:** 401 with `{"code": "login_required"}` and 429 with `{"code": "daily_limit"}`,
  so the UI can respond to each correctly.

### Local mode

Without `GITHUB_CLIENT_ID`, the API runs as before:

- one implicit user;
- no quotas;
- every repository can be managed.

A self-hosted instance and the test suite need no GitHub app. Setting `GITHUB_CLIENT_ID` without
`GITHUB_CLIENT_SECRET` and a 32-character `SESSION_SECRET` is rejected at start-up.

## Known limits

- **The per-IP backstop is coarse.** People behind one NAT share it, and a VPN gets around it.
  Its job is to make abuse cost effort, not to make it impossible.
- **Anonymous counting is best-effort under concurrency.** Two simultaneous first requests from
  one visitor could both pass the check. Locking an anonymous visitor would need a row per
  visitor; the possible over-use is one question.
- **Cookies only work same-site.** Sessions are cookies on the API's origin, so the frontend and
  API must be same-site, for example `app.example.com` and `api.example.com`, or behind one
  proxy. Deployment will follow this.
