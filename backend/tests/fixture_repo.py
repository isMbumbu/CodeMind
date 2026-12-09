"""A small repository with known contents, including files that must NOT be indexed."""

from pathlib import Path

AUTH_PY = '''\
"""Authentication helpers."""
import hashlib

from src.app.db import find_user


def hash_password(password: str, salt: str) -> str:
    return hashlib.sha256((salt + password).encode()).hexdigest()


def authenticate(username: str, password: str) -> bool:
    """Check a username and password against the stored password hash."""
    user = find_user(username)
    if user is None:
        return False
    return user["password_hash"] == hash_password(password, user["salt"])
'''

DB_PY = '''\
"""In-memory user store."""
USERS = {"alice": {"salt": "s1", "password_hash": "..."}}


def find_user(username: str):
    return USERS.get(username)
'''

ROUTES_TS = """\
import { Router } from "express";
import { invoiceTotal } from "./billing";

export const router = Router();

router.get("/invoices/:id/total", (req, res) => {
  res.json({ total: invoiceTotal(req.params.id) });
});
"""

BILLING_TS = "\n".join(
    ["export function invoiceTotal(id: string): number {", "  let total = 0;"]
    + [f"  total += lineItem{i}(id); // accumulate line item {i}" for i in range(150)]
    + ["  return total;", "}"]
)

README = "# Fixture service\n\nA tiny service with password authentication and invoice billing.\n"

# Paths that the collector must skip, and why.
SKIPPED = {
    "node_modules/left-pad/index.js": "dependency directory",
    "package-lock.json": "lock file",
    "dist/bundle.js": "build output",
    "web/app.min.js": "minified suffix",
    "web/generated.js": "minified content",
    "assets/logo.png": "binary/unsupported",
    "data/blob.py": "binary content",
    "secrets_link.txt": "symlink outside the repository",
}


def build_fixture_repo(base: Path) -> Path:
    root = base / "repo"
    outside = base / "outside-secret.txt"
    outside.write_text("OPENAI_API_KEY=sk-should-never-be-indexed\n")

    files = {
        "src/app/auth.py": AUTH_PY,
        "src/app/db.py": DB_PY,
        "src/web/routes.ts": ROUTES_TS,
        "src/web/billing.ts": BILLING_TS,
        "README.md": README,
        "node_modules/left-pad/index.js": "module.exports = 1;\n",
        "package-lock.json": "{}\n",
        "dist/bundle.js": "console.log('built');\n",
        "web/app.min.js": "var a=1;\n",
        "web/generated.js": "var x=" + "1+" * 2000 + "1;\n",
    }
    for rel, content in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
    (root / "assets").mkdir()
    (root / "assets/logo.png").write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00")
    (root / "data").mkdir()
    (root / "data/blob.py").write_bytes(b"x = 1\x00\x00\x00")
    (root / "secrets_link.txt").symlink_to(outside)
    return root
