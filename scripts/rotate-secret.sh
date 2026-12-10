#!/usr/bin/env bash
# Replace one secret in .env without printing it, then restart the services that read it and check
# they are healthy. The new value is read with hidden input (or generated, for SESSION_SECRET) and
# reaches the file through stdin: it is never echoed, logged or passed as a command-line argument.
#
#   scripts/rotate-secret.sh CHAT_API_KEY        # Groq:   https://console.groq.com/keys
#   scripts/rotate-secret.sh EMBEDDING_API_KEY   # Gemini: https://aistudio.google.com/apikey
#   scripts/rotate-secret.sh GITHUB_CLIENT_SECRET
#   scripts/rotate-secret.sh GITHUB_TOKEN        # optional: https://github.com/settings/tokens (no scopes)
#   scripts/rotate-secret.sh SESSION_SECRET      # generated; signs everyone out
#   scripts/rotate-secret.sh DATA_ENCRYPTION_KEY # generated; the GitHub App must be registered again
#
# Rotate = create the new key at the provider, run this, check it reports ready, then delete the
# old key at the provider.
set -euo pipefail
cd "$(dirname "$0")/.."

name="${1:-}"
case "$name" in
  CHAT_API_KEY | EMBEDDING_API_KEY | OPENAI_API_KEY | GITHUB_CLIENT_SECRET | GITHUB_TOKEN | SESSION_SECRET | DATA_ENCRYPTION_KEY) ;;
  *)
    sed -n '2,13p' "$0" | sed 's/^# \{0,1\}//'
    exit 2
    ;;
esac
[ -f .env ] || { echo "No .env here; copy .env.example first." >&2; exit 1; }

if [ "$name" = SESSION_SECRET ] || [ "$name" = DATA_ENCRYPTION_KEY ]; then
  value="$(python3 -c 'import secrets; print(secrets.token_urlsafe(48))')"
else
  read -rsp "Paste the new $name (input hidden), then Enter: " value
  echo
fi
value="$(printf '%s' "$value" | tr -d '[:space:]')"
[ -n "$value" ] || { echo "Empty value: nothing changed." >&2; exit 1; }

# Atomic in-place replace that keeps the file's permissions; appends the line if it is missing.
printf '%s' "$value" | python3 -c '
import os, pathlib, stat, sys, tempfile
path, name = pathlib.Path(".env"), sys.argv[1]
value = sys.stdin.read()
lines = path.read_text().splitlines()
replaced = False
for i, line in enumerate(lines):
    if line.split("=", 1)[0].strip() == name:
        lines[i] = f"{name}={value}"
        replaced = True
if not replaced:
    lines.append(f"{name}={value}")
fd, tmp = tempfile.mkstemp(dir=".", prefix=".env.")
with os.fdopen(fd, "w") as f:
    f.write("\n".join(lines) + "\n")
os.chmod(tmp, stat.S_IMODE(path.stat().st_mode))
os.replace(tmp, path)
' "$name"
unset value
echo "$name updated in .env."

# Compose reads .env when containers are created, so recreate the ones that use it.
docker compose up -d api worker >/dev/null 2>&1
printf "Restarting"
for _ in $(seq 1 60); do
  if ready="$(curl -sf localhost:8000/health/ready 2>/dev/null)"; then break; fi
  printf "."
  sleep 2
done
echo
if [ -z "${ready:-}" ]; then
  echo "The API did not come back: check 'docker compose logs api'." >&2
  exit 1
fi
echo "$ready"
case "$ready" in
  *'"model_provider":false'*) echo "The model provider check failed: the new key may be wrong." >&2; exit 1 ;;
  *)
    case "$name" in
      SESSION_SECRET | DATA_ENCRYPTION_KEY) echo "Ready." ;;
      *) echo "Ready. Now delete the old key at the provider." ;;
    esac
    ;;
esac
