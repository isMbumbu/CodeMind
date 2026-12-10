# ADR 0011: API protection for a hosted, open-to-anyone CodeMind

- Status: accepted
- Date: 2026-12-11

## Context

CodeMind is going to be hosted, and anyone with a GitHub account will be able to sign in. Every
signed-in user can index repositories (clone, analyse, embed), ask questions (a paid model), run
change reports (up to a minute each, spending GitHub's rate limit), and connect private code through
the GitHub App.

Before this change, the protection was:
- per-user isolation and question quotas;
- the API published on every network interface;
- no limit on indexing or change reports;
- no security headers;
- no check of where state-changing requests come from;
- no request size limit;
- admins matched by login name, which can be renamed and then claimed by someone else.

## Decision

**One pure-ASGI middleware** (`app/core/security.py`) runs first on every request, errors and CORS
preflights included:

- **Origin check.** POST, PUT, PATCH and DELETE requests are refused when their `Origin` isn't the
  frontend or the API itself, or, with no `Origin`, when `Sec-Fetch-Site` is `cross-site`. Clients
  that aren't browsers send neither header and are unaffected. They can't act without a session
  cookie anyway. With `SameSite` cookies this gives two independent defences against CSRF. It also
  keeps `COOKIE_SAMESITE=none` (frontend and API on different sites) safe.
- **Size.** Bodies over `MAX_REQUEST_BYTES` get `413`, whether or not they declare a length.
- **Headers:**
  - `nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`;
  - `Cache-Control: no-store`, because API responses can contain private code;
  - a deny-all CSP on API responses;
  - HSTS in production.

  The GitHub App's setup page has its own CSP: one script allowed by nonce, and a form that may only
  post to GitHub.

**Rate limits in Redis** (`app/core/ratelimit.py`):
- Fixed windows using `INCR` and `EXPIRE`. Simple and shared across API processes. At a window
  boundary up to twice the limit can pass, which is acceptable for protecting cost and capacity.
- Counted per user, or per hashed IP address for visitors.
- **Every API request** counts toward a per-minute ceiling, keyed by the session cookie's hash or the
  IP address. That check runs before any database work.
- **Named limits** cover the expensive operations: sign-ins per IP, questions per minute, indexing
  per hour, change reports per hour with at most one at a time (a Redis lock), and repositories per
  user.
- **Admins are exempt. Local mode has no limits.**
- **If Redis is down, limits are not enforced** and a warning is logged. Access control and quotas
  live in Postgres and never depend on Redis. Failing closed would let a Redis outage take down
  sign-in.

**Admins by GitHub ID.** `ADMIN_GITHUB_IDS` uses GitHub's permanent numeric ID. Once it's set,
`ADMIN_GITHUB_LOGINS` is ignored.

**Production mode** is detected when `PUBLIC_API_URL` is `https`:
- the API refuses to start without `COOKIE_SECURE` and an HTTPS `FRONTEND_URL`;
- `/docs` is hidden;
- HSTS is sent.

The client address comes from `X-Forwarded-For` only when the request arrives from
`TRUSTED_PROXIES`, using the rightmost address that isn't a proxy. Otherwise a client could choose
its own IP address and get around per-IP limits.

**The API port is bound to `127.0.0.1`.** Publicly it's reached only through a reverse proxy that
terminates TLS.

## Consequences

- **Open to anyone, within limits.** Anyone can sign in and use every feature, including private
  repositories through their own installation of the App. Abuse is bounded per account and per IP
  address. The defaults are generous for one person, and all of them are configurable.
- **Several accounts multiply the limits.** Someone can create several GitHub accounts. Per-IP
  limits and the per-request ceiling still apply. Billing (credits) will add a cost to the
  expensive operations.
- **Brief bursts at window boundaries are accepted.** A sliding window or token bucket can replace
  the fixed windows if this matters.
- **Header changes need care.** The frontend is a separate Next.js server and sets its own headers.
  This ADR covers the API only.
