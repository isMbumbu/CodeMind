"""What static analysis extracts from one source file, before any cross-file resolution.

Facts are produced per file by a language analyzer (Python `ast`, Tree-sitter for JS/TS), stored
with the file, and reused when the file's content hash is unchanged. Everything that needs the
whole repository (resolving an import to a file, a call to a definition, a route prefix to its
mount point) happens later, in the linker (`graph.py`).

Every fact carries the line it was found on, so every relationship built from it can be cited.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from typing import Any

# Bump when an analyzer's output changes, so facts stored for unchanged files are re-extracted.
# v2: decorators on definitions; test-client requests. v3: super() calls; object-literal methods.
# v4: requests from any test-client name in test files.
ANALYZER_VERSION = "facts-v4"


@dataclass(frozen=True)
class Symbol:
    """A definition: function, class, method or data model."""

    name: str
    qualname: str  # unique within the file: "register", "Farmer", "RegisterForm.onSubmit"
    kind: str  # function | class | method | model | interface | variable
    start_line: int
    end_line: int
    signature: str
    exported: bool = True  # public API of the file (Python: no leading underscore; TS: `export`)
    parent: str | None = None  # qualname of the enclosing class or function
    doc: str | None = None  # first line of the docstring
    # Dotted names of decorators (Python). A decorated function may be registered with and called
    # by a framework (signal handlers, tasks, CLI commands), which static analysis cannot see.
    decorators: tuple[str, ...] = ()


@dataclass(frozen=True)
class Import:
    """`module` is a dotted Python module (relative imports keep `level`) or a JS specifier."""

    module: str
    line: int
    level: int = 0
    # (imported name, local alias). Empty for `import x` / `import x as y` (alias in `alias`).
    names: tuple[tuple[str, str], ...] = ()
    alias: str | None = None
    # JS/TS: `import * as ns` binds the whole module to `alias`; `import d from` binds "default".


@dataclass(frozen=True)
class Call:
    caller: str | None  # qualname of the enclosing definition; None at module level
    callee: str  # dotted text of the called expression: "repository.create_farmer", "self.save"
    line: int
    kind: str = "call"  # call | render (a JSX element) | reference (a non-call use of a name)


@dataclass(frozen=True)
class Route:
    method: str  # GET, POST, ... or ANY
    path: str  # as written; prefixes from routers and mounts are applied by the linker
    handler: str | None  # qualname of the handler in this file
    line: int
    router: str | None = None  # local variable the route is registered on ("router", "app")


@dataclass(frozen=True)
class RouterDecl:
    """`router = APIRouter(prefix="/api")`, `app = FastAPI()`, `bp = Blueprint(url_prefix=...)`."""

    name: str
    prefix: str
    line: int
    kind: str = "router"  # router | app


@dataclass(frozen=True)
class RouterMount:
    """`app.include_router(farmers.router, prefix="/api")`."""

    target: str  # dotted expression of the mounted router
    prefix: str
    line: int
    mounted_on: str | None = None  # the router/app variable it is mounted on


@dataclass(frozen=True)
class HttpCall:
    """An outgoing HTTP request: to the app's own API (frontend) or to an external service."""

    caller: str | None
    client: str  # fetch | axios | httpx | requests | aiohttp | wrapper
    method: str
    url: str  # literal text; template substitutions are written as {}
    line: int


@dataclass(frozen=True)
class EnvRead:
    caller: str | None
    name: str
    line: int
    via: str = "environ"  # environ | settings (a pydantic BaseSettings field)


@dataclass(frozen=True)
class ModelDecl:
    qualname: str
    table: str | None
    line: int
    orm: str  # sqlalchemy | django


@dataclass(frozen=True)
class ModelRelation:
    model: str  # qualname of the declaring model
    target: str  # a class name ("Cooperative") or, for foreign keys, a table ("cooperatives")
    line: int
    kind: str  # relationship | foreign_key


@dataclass(frozen=True)
class EntryPoint:
    kind: str  # main_guard | web_app | dom_render | next_page | script
    line: int
    detail: str


@dataclass
class FileFacts:
    path: str
    language: str
    symbols: list[Symbol] = field(default_factory=list)
    imports: list[Import] = field(default_factory=list)
    calls: list[Call] = field(default_factory=list)
    routes: list[Route] = field(default_factory=list)
    routers: list[RouterDecl] = field(default_factory=list)
    mounts: list[RouterMount] = field(default_factory=list)
    http_calls: list[HttpCall] = field(default_factory=list)
    env_reads: list[EnvRead] = field(default_factory=list)
    models: list[ModelDecl] = field(default_factory=list)
    relations: list[ModelRelation] = field(default_factory=list)
    entry_points: list[EntryPoint] = field(default_factory=list)
    exports_default: str | None = None  # JS/TS: qualname of the default export
    error: str | None = None  # the file could not be parsed; facts are empty

    def to_json(self) -> str:
        return json.dumps(asdict(self), separators=(",", ":"))

    @classmethod
    def from_json(cls, raw: str) -> FileFacts:
        data: dict[str, Any] = json.loads(raw)
        return cls(
            path=data["path"],
            language=data["language"],
            symbols=[Symbol(**{**s, "decorators": tuple(s.get("decorators", ()))}) for s in data["symbols"]],
            imports=[Import(**{**i, "names": tuple(tuple(n) for n in i["names"])}) for i in data["imports"]],
            calls=[Call(**c) for c in data["calls"]],
            routes=[Route(**r) for r in data["routes"]],
            routers=[RouterDecl(**r) for r in data["routers"]],
            mounts=[RouterMount(**m) for m in data["mounts"]],
            http_calls=[HttpCall(**h) for h in data["http_calls"]],
            env_reads=[EnvRead(**e) for e in data["env_reads"]],
            models=[ModelDecl(**m) for m in data["models"]],
            relations=[ModelRelation(**r) for r in data["relations"]],
            entry_points=[EntryPoint(**e) for e in data["entry_points"]],
            exports_default=data.get("exports_default"),
            error=data.get("error"),
        )


# HTTP verbs recognised on routers and clients.
HTTP_METHODS = ("get", "post", "put", "patch", "delete", "head", "options")
