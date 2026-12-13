# 0012. Deploy on one server with Docker Compose and Caddy

Date: 2026-12-14. Status: accepted.

## Context

CodeMind is moving from a laptop to a hosted site, for an invite-only beta. It runs as seven
services: frontend, API, Celery worker, Postgres, Redis, Qdrant, and an embedding model. Private
code must never be sent to a hosted model (ADR 0010), so the embeddings for private
repositories have to be computed on infrastructure we control. The owner chose:
- one rented server;
- no domain yet;
- Groq's free tier for public chat during the beta, to be revisited with billing;
- chat for private repositories off at launch, rather than renting a GPU.

## Decision

- **One Linux server running the existing Compose stack**, layered with
  `docker-compose.prod.yml`. Development and production stay one configuration, with small,
  readable overrides.
- **Caddy terminates HTTPS** and obtains and renews certificates automatically. It is the only
  service with published ports (80/443). The API, database, Redis and Qdrant are reachable only on
  the internal network, which has a fixed subnet so the API can trust exactly Caddy's
  `X-Forwarded-For` (`TRUSTED_PROXIES`).
- **Two names on one site:** `<DOMAIN>` and `api.<DOMAIN>`. Cookies stay `SameSite=Lax`, and the
  CORS and Origin checks have a single allowed origin.
- **Embeddings run on the server** (an `ollama` service with `nomic-embed-text`). Private code
  therefore never leaves it, and there is no embedding quota.
- **Secrets are generated on the server** and live only in its `.env`, which is never copied from
  a development machine. Compose refuses to start when a required value is missing.
- **Images are pinned** to versions that exist (`caddy:2.10-alpine`, `ollama/ollama:0.40.22`,
  `qdrant/qdrant:v1.20.1`, `postgres:16-alpine`). Containers restart unless stopped, and logs
  rotate (5 × 20 MB per service).

## Alternatives considered

- **A managed platform** (Render, Railway, Fly.io): less server administration, but it means
  6–7 separately billed services plus persistent volumes for Postgres, Qdrant and the model.
  It also needs more changes, and its private networking differs per platform. Reconsider
  if operations become the bottleneck.
- **Hosted embeddings:** they would send private code to a third party, which ADR 0010 rules out.
- **A GPU server for private chat:** much higher monthly cost before demand is shown. Deferred.

## Consequences

- A single server is a single point of failure, so backups (stage 2) are required before launch.
  Vectors can be rebuilt from Postgres by re-indexing, but that is slow.
- Public chat capacity is Groq's free tier, about 33 answers a day site-wide, which fits an
  invite-only beta. The quota system already limits each user.
- The configuration was rehearsed locally under `codemind.localhost`
  ([deployment.md](../deployment.md#rehearsal-on-a-laptop)). Sign-in and the GitHub App can only
  be checked on the real domain.
