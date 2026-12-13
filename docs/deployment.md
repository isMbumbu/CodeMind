# Deploying CodeMind

One Linux server runs the whole stack with Docker Compose. Caddy serves it over HTTPS:
`https://<DOMAIN>` for the site and `https://api.<DOMAIN>` for the API. The reasons are in
[ADR 0012](decisions/0012-single-server-deployment.md).

## What runs

| Service | Role | Published |
|---|---|---|
| caddy | HTTPS, certificates, reverse proxy | ports 80 and 443 only |
| frontend | Next.js site | internal |
| api | FastAPI; applies database migrations at start | internal |
| worker | Celery: cloning, analysis, embeddings | internal |
| postgres | source of truth | internal |
| redis | job queue, rate limits | internal |
| qdrant | vectors | internal |
| ollama | embeddings (`nomic-embed-text`) on the server itself | internal |
| ollama-pull | one-off: downloads the embedding model | — |

Chat for **public** repositories uses a hosted model (Groq by default). Chat for **private**
repositories is refused, because private code is never sent to a hosted model. Private
repositories still get search, Change Risk, Change Impact and Architecture.

## Server

- Linux with Docker Engine and the Compose plugin (v2.24 or later, for `!reset`).
- 4 vCPU, 8 GB RAM and 40 GB of disk are enough for a beta. Memory use measured locally:
  about 1 GB for the app containers, plus Ollama.
- Firewall: allow 22 (SSH), 80 and 443; nothing else.
- DNS: `A`/`AAAA` records for `<DOMAIN>` and `api.<DOMAIN>` pointing at the server, **before** the
  first start, so Caddy can obtain certificates.

## First start

```sh
git clone https://github.com/isMbumbu/CodeMind.git && cd CodeMind
cp deploy/env.production.example .env
chmod 600 .env && nano .env      # fill in every value; generate secrets here, on the server
docker compose up -d --build     # COMPOSE_FILE in .env selects the production files
docker compose logs -f caddy api worker
```

Compose refuses to start if a required value is missing, and names it. The API also refuses to
start in production mode without secure cookies and an HTTPS frontend address.

Then, signed in as the admin (`ADMIN_GITHUB_IDS`):
1. **Settings → Create the GitHub App**, so private repositories can be added. Its addresses
   come from the domain.
2. Add the demo repositories and mark them as demos.

## Rehearsal on a laptop

The same configuration can run locally under `codemind.localhost`, with certificates from Caddy's
private CA and the laptop's Ollama:

```sh
# deploy/rehearsal.env: DOMAIN=codemind.localhost, CADDY_GLOBAL_OPTIONS=local_certs, and
# placeholder values for the rest (sign-in and chat will not work with placeholders).
docker compose -p codemind-rehearsal --env-file deploy/rehearsal.env \
  -f docker-compose.yml -f docker-compose.prod.yml -f deploy/rehearsal.yml up -d --build
curl -k --resolve api.codemind.localhost:443:127.0.0.1 https://api.codemind.localhost/health
```

**Rehearsed on 2026-12-14** (macOS, Docker Compose v5.7). All of these passed:
- HTTPS on both names, and HTTP redirected to HTTPS;
- production mode (`/docs` returns 404);
- security headers (HSTS, CSP, no framing), with the server header removed;
- cross-site POST refused (403), and CORS allowed only for the site;
- the sign-in redirect pointing at `https://api.<DOMAIN>/api/auth/github/callback`;
- the frontend built against the API's public address;
- a public repository indexed end to end through the queue and the worker (41 files, 67 chunks
  embedded);
- graph search as an anonymous visitor;
- a chat request reaching the model and failing cleanly with a placeholder key (502).

Sign-in, the GitHub App and real chat need the real domain and keys, and are checked at launch.

## Still to do before launch

- Stage 2: nightly backups (Postgres dump, Qdrant snapshot), update and rollback scripts, an
  uptime check.
- Stage 3: privacy page and terms; data deleted when the GitHub App is uninstalled.
- Stage 4: the domain; a GitHub OAuth App and the GitHub App registered for it; new secrets.
- Stage 5: launch checks on the live site.
